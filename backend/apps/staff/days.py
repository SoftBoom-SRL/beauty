"""L'orario di un giorno, cambiato dall'agenda: solo quel giorno, riposo, ripristino.

Il turno si cambiava solo riscrivendo il pattern settimanale dalla scheda
Staff, che vale per tutte le settimane: per «oggi Anna fa 10–16» bisognava
cambiare il pattern e ricordarsi di rimetterlo, oppure inventare un'assenza a
ore. Qui si scrive un `ShiftOverride` per quella data e basta: `shift_windows`
(la fonte unica di agenda, disponibilità e statistiche) lo legge al posto del
pattern.

Le visite già prenotate fuori dal nuovo orario non si toccano mai: chi salva
riceve un 409 che le elenca, e decide se confermare comunque (`force`) e
spostarle a mano. Cancellarle o spostarle da sola sarebbe un danno alle clienti.
Lo stesso avviso vale per i gesti della scheda Staff, che toccano più giorni:
un periodo di assenza (`confirm_absence`) e il pattern dei turni
(`visits_off_shift`).

Sedi: l'orario del giorno può valere in una sede sola (`ShiftOverride.location`),
come le righe del pattern. Ogni visita si controlla sulle finestre della SUA
sede: una visita al Centro non sta nell'orario di Mare.
"""

from datetime import date as date_cls

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from ninja.errors import HttpError

from apps.agenda.models import Appointment, AppointmentService
from common.days import day_bounds, in_days
from common.permissions import can_see_location, location_q, open_location, require_location

from .hr import forget_past_day
from .models import Absence, Operator, ShiftOverride
from .services import (
    _current_absence,
    _time_to_min,
    _week_index,
    _working_windows,
    location_key,
    min_to_hm,
    opening_windows,
    out_of_team,
    override_out,
    partial_absences,
    shift_override_on,
)

# `set_day_override` senza sede detta: quella che l'orario del giorno ha già,
# o quella che gli dà `default_day_location`.
KEEP_LOCATION = object()

# Gli stati che occupano ancora l'operatrice: una visita chiusa è già fatta, e
# annullate e no-show non occupano niente.
_PENDING_STATUSES = (
    Appointment.Status.CONFIRMED,
    Appointment.Status.CHECKED_IN,
    Appointment.Status.IN_PROGRESS,
)
MAX_DAY_WINDOWS = 6


def clean_windows(rows) -> list[list[int]]:
    """Le finestre del giorno ordinate e controllate: [[inizio, fine], …] in minuti.

    400 se una finestra è rovesciata o fuori dalle 24 ore, o se due si
    sovrappongono (quale delle due varrebbe?). Due finestre contigue si
    fondono: 9–13 e 13–19 sono lo stesso turno. Lista vuota = riposo.
    """
    windows = []
    for row in rows or []:
        start, end = int(row.start_min), int(row.end_min)
        if not (0 <= start < end <= 1440):
            raise HttpError(400, "Orario non valido: l'inizio deve venire prima della fine, dentro le 24 ore")
        windows.append([start, end])
    if len(windows) > MAX_DAY_WINDOWS:
        raise HttpError(400, f"Troppe fasce nello stesso giorno (al massimo {MAX_DAY_WINDOWS})")
    windows.sort()
    merged: list[list[int]] = []
    for start, end in windows:
        if merged and start < merged[-1][1]:
            raise HttpError(400, "Due fasce dell'orario si sovrappongono")
        if merged and start == merged[-1][1]:
            merged[-1][1] = end
            continue
        merged.append([start, end])
    return merged


def _hm_pairs(windows) -> list[tuple[str, str]]:
    return [(min_to_hm(int(start)), min_to_hm(int(end))) for start, end in windows]


def visits_from(operator: Operator, first: date_cls, last: date_cls | None = None, location_ids=None) -> list[dict]:
    """I servizi dell'operatrice ancora da fare dal giorno `first` a `last` compreso
    (None = senza fine), con il giorno e i minuti.

    Ogni voce è un servizio che esegue LEI (anche dentro la visita di una
    collega), con l'inizio concatenato dall'orario della visita come in agenda.
    Le voci senza tempo (gli aggiuntivi) non occupano niente e non contano.
    `location_ids` (None = tutte): solo le visite di quelle sedi e quelle senza
    sede (`common.permissions.location_q`), per chi le guarda da un profilo sede.
    """
    from apps.agenda.services.timegrid import day_and_minute  # lazy: l'agenda dipende dallo staff

    appointments = (
        Appointment.objects.filter(
            in_days("start", first, last) if last else Q(start__gte=day_bounds(first)[0]),
            Exists(AppointmentService.objects.filter(appointment=OuterRef("pk"), operator_id=operator.id)),
            salon_id=operator.salon_id,
            status__in=_PENDING_STATUSES,
            removed_from_agenda_at__isnull=True,
        )
        .filter(location_q(location_ids))
        .select_related("client")
        .prefetch_related("items")
        .order_by("start", "id")
    )
    out = []
    for appointment in appointments:
        day, offset = day_and_minute(appointment.start)
        for item in appointment.items.all():
            start, end = offset, offset + item.duration_min
            offset = end + item.soak_min
            if item.operator_id != operator.id or not item.duration_min:
                continue
            out.append(
                {
                    "appointment_id": appointment.id,
                    "date": day,
                    "start_min": start,
                    "end_min": end,
                    "client_name": appointment.client.full_name if appointment.client_id else "",
                    "location_id": appointment.location_id,
                }
            )
    return out


def visits_of_day(operator: Operator, day: date_cls, location_ids=None) -> list[dict]:
    """`visits_from` per quel giorno solo."""
    return visits_from(operator, day, day, location_ids)


def visits_outside(visits: list[dict], windows, windows_at=None) -> list[dict]:
    """Le voci che non stanno per intero dentro una finestra (una per visita).

    `windows_at(sede)`, se c'è, dà le finestre della sede di ciascuna visita
    (`location_id`, None = senza sede) al posto di `windows`.
    """
    seen, out = set(), []
    for visit in visits:
        spans = windows if windows_at is None else windows_at(visit.get("location_id"))
        inside = any(start <= visit["start_min"] and visit["end_min"] <= end for start, end in spans)
        if inside or visit["appointment_id"] in seen:
            continue
        seen.add(visit["appointment_id"])
        out.append(visit)
    return out


def conflict_message(outside: list[dict], location_ids=None, *, absence: bool = False, dates: bool = False) -> str:
    """Il testo del 409: quante visite restano fuori e le prime, con l'ora.

    `location_ids` (le sedi di chi salva, None = tutte): di una visita di
    un'altra sede si dice l'ora e non il nome della cliente. Il conflitto c'è
    lo stesso (salvando, quella visita resta fuori), ma la responsabile del
    Centro leggeva nel 409 il nome della cliente di Nord. `absence`: è
    un'assenza, non un orario nuovo. `dates`: il gesto tocca più giorni, e di
    ogni visita si dice anche quale.
    """
    def label(visit):
        place = visit.get("location_id")
        hidden = location_ids is not None and place is not None and place not in location_ids
        day = f"{visit['date'].day}/{visit['date'].month} " if dates else ""
        return f"{day}{min_to_hm(visit['start_min'])} {'(altra sede)' if hidden else visit['client_name']}".strip()

    names = ", ".join(label(v) for v in outside[:3])
    rest = len(outside) - 3
    more = "" if rest <= 0 else " e un'altra" if rest == 1 else f" e altre {rest}"
    if len(outside) == 1:
        what = "1 visita " + ("cade nell'assenza" if absence else "resta fuori dal nuovo orario")
        fate = "non viene spostata né cancellata. Conferma per salvare comunque e spostala tu."
    else:
        what = f"{len(outside)} visite " + ("cadono nell'assenza" if absence else "restano fuori dal nuovo orario")
        fate = "non vengono spostate né cancellate. Conferma per salvare comunque e spostale tu."
    return f"{what} ({names}{more}): {fate}"


def _windows_by_location(operator: Operator, day: date_cls):
    """`windows_at(sede)`: le finestre vere dell'operatrice in quella sede, lette una volta."""
    cache: dict = {}

    def windows_at(location_id):
        if location_id not in cache:
            cache[location_id] = _working_windows(operator, day, absences=True, location=location_id)
        return cache[location_id]

    return windows_at


def _covers(absence: Absence, visit: dict) -> bool:
    """Vero se il servizio cade nell'assenza: per intero quei giorni, a ore se tocca la fascia."""
    if not absence.date_from <= visit["date"] <= absence.date_to:
        return False
    if not absence.is_partial:
        return True
    return visit["start_min"] < _time_to_min(absence.end_time) and _time_to_min(absence.start_time) < visit["end_min"]


def confirm_absence(
    operator: Operator, absence: Absence, *, before: Absence | None = None, force: bool = False, location_ids=None,
) -> list[dict]:
    """Le visite ancora da fare, da oggi in poi, che l'assenza lascia scoperte; senza
    `force`, se ce ne sono risponde 409 e chi salva non deve scrivere niente.

    Segnando dalla scheda Staff due settimane di ferie che comprendevano il
    martedì di una cliente già prenotata si leggeva «Assenza aggiunta» e basta:
    lo stesso gesto fatto dall'agenda invece chiedeva conferma (07-06 della
    revisione del 22/12/2026). `before`: in una modifica, l'assenza com'era. Le
    visite che copriva già sono state dette allora, e chi cambia la nota o
    accorcia il periodo non le deve confermare un'altra volta.
    """
    first = max(absence.date_from, timezone.localdate())
    if first > absence.date_to:
        return []
    left = visits_outside(
        [
            visit
            for visit in visits_from(operator, first, absence.date_to)
            if _covers(absence, visit) and not (before is not None and _covers(before, visit))
        ],
        [],
    )
    if left and not force:
        raise HttpError(409, conflict_message(left, location_ids, absence=True, dates=True))
    return left


def visits_off_shift(before: Operator, after: Operator) -> list[dict]:
    """Le visite ancora da fare, da oggi in poi, che stavano nel turno di `before` e
    restano fuori da quello di `after` (la stessa operatrice, riletta con `reloaded`
    prima e dopo la scrittura). Quelle già fuori turno, messe lì apposta, non contano."""
    by_day: dict[date_cls, list[dict]] = {}
    for visit in visits_from(after, timezone.localdate()):
        by_day.setdefault(visit["date"], []).append(visit)
    left = []
    for day, visits in by_day.items():
        outside = visits_outside(visits, [], _windows_by_location(after, day))
        if not outside:
            continue
        already = {v["appointment_id"] for v in visits_outside(visits, [], _windows_by_location(before, day))}
        left += [visit for visit in outside if visit["appointment_id"] not in already]
    return left


def uses_locations(operator: Operator) -> bool:
    """Vero se l'operatrice ha turni (o orari del giorno) legati a una sede."""
    return any(shift.location_id for shift in operator.shifts.all()) or any(
        override.location_id for override in operator.shift_overrides.all()
    )


def default_day_location(operator: Operator, day: date_cls, location=None) -> int | None:
    """La sede che prende l'orario di un giorno salvato senza dirla.

    Senza turni legati a una sede nessuna: vale in tutte, come sempre. Con
    turni legati a una sede, la sede in cui si guarda (`location`, quella
    dell'agenda) o, senza, quella dei turni di quel giorno se sono di una sede
    sola: cambiare dall'agenda di Mare l'orario di Anna (che il giovedì è a
    Mare) non deve farla comparire anche al Centro.
    """
    if not uses_locations(operator):
        return None
    here = location_key(location)
    if here is not None:
        return here
    week_index = _week_index(day, operator.cycle_weeks or 1)
    places = {
        shift.location_id
        for shift in operator.shifts.all()
        if shift.week_index == week_index and shift.weekday == day.weekday()
    }
    return places.pop() if len(places) == 1 else None


def day_schedule(operator: Operator, day: date_cls, location=None, location_ids=None) -> dict:
    """Che cosa vale per l'operatrice in quel giorno, per il pannello dell'agenda.

    `pattern_windows`: cosa direbbe il pattern settimanale (con gli orari del
    centro, senza assenze); `override`: l'orario del giorno se c'è;
    `windows`: le finestre che valgono davvero (`shift_windows`); l'assenza di
    giornata intera e quelle a ore; le visite fuori dalle finestre.

    `location`: la sede della vista dell'agenda. Pattern, finestre e orari del
    centro sono quelli di lì; `location_id` è la sede dell'orario del giorno (o
    quella che prenderebbe salvandolo, `default_day_location`). Le visite fuori
    orario si controllano ciascuna nella sua sede.

    `location_ids`: le sedi di chi guarda (None = tutte). Le visite fuori orario
    sono solo quelle di quelle sedi e quelle senza sede: alla responsabile del
    Centro arrivavano anche le visite di Nord di chi gira fra le sedi, col nome
    della cliente. Non è la sede della vista: chi vede tutte le sedi le vede
    tutte anche dall'agenda di una sede, come prima.
    """
    windows = _working_windows(operator, day, absences=True, location=location)
    pattern = _working_windows(operator, day, absences=False, use_override=False, location=location)
    # gli orari del centro: della sede della vista, o della sua sede se ne ha una
    opening = opening_windows(operator.salon, day, location if location is not None else operator.location_id)
    visits = visits_of_day(operator, day, location_ids)
    override = shift_override_on(operator, day)
    return {
        "operator_id": operator.id,
        "date": day,
        "pattern_windows": _hm_pairs(pattern),
        "override": override_out(override),
        "windows": _hm_pairs(windows),
        "absence": _current_absence(operator, day),
        "partial_absences": partial_absences(operator, day),
        "out_of_team": out_of_team(operator, day),
        "opening": None if opening is None else _hm_pairs(opening),
        "outside_visits": visits_outside(visits, windows, _windows_by_location(operator, day)),
        "location_id": (
            override.location_id if override is not None else default_day_location(operator, day, location)
        ),
    }


def reloaded(operator: Operator) -> Operator:
    """L'operatrice riletta con turni, assenze e orari del giorno: dopo una
    scrittura il riepilogo deve vedere lo stato nuovo, non la cache del prefetch."""
    return (
        Operator.objects.select_related("salon", "salon__settings")
        .prefetch_related("shifts", "absences", "shift_overrides")
        .get(pk=operator.pk)
    )


def override_location(ctx, operator: Operator, location_id):
    """La sede scelta per l'orario del giorno: del salone (404), fra quelle di
    chi salva (403) e, per un'operatrice di una sede sola, la sua (400)."""
    if location_id is None:
        return None
    require_location(ctx, location_id)
    location = open_location(ctx, location_id)
    if operator.location_id is not None and location.id != operator.location_id:
        raise HttpError(400, f"{operator.first_name} lavora solo nella sua sede")
    return location


OTHER_LOCATION_DAY = (
    "Quel giorno lavora anche in una sede a cui non hai accesso: "
    "il suo orario lo cambia chi vede quella sede"
)


def require_day_within(ctx, operator: Operator, day: date_cls) -> None:
    """403 se chi vede solo alcune sedi tocca un giorno legato a un'altra sede.

    L'orario del giorno prende il posto dei turni di quel giorno in ogni sede
    in cui valgono: scritto (o tolto) dall'agenda del Centro sul giovedì che
    Anna passa a Mare, la toglieva da Mare o le cambiava l'orario lì. Conta la
    sede dell'orario del giorno che c'è e quella delle righe del pattern di
    quel giorno; i giorni senza sede restano di chi ha il permesso «team»,
    come prima. La sede scelta per l'orario nuovo la controlla
    `override_location`.
    """
    week_index = _week_index(day, operator.cycle_weeks or 1)
    places = {
        shift.location_id
        for shift in operator.shifts.all()
        if shift.week_index == week_index and shift.weekday == day.weekday()
    }
    current = ShiftOverride.objects.filter(operator=operator, date=day).first()
    if current is not None:
        places.add(current.location_id)
    if not all(can_see_location(ctx, place) for place in places):
        raise HttpError(403, OTHER_LOCATION_DAY)


def set_day_override(
    operator: Operator, day: date_cls, windows, note: str = "", *, force: bool = False, location=KEEP_LOCATION,
    location_ids=None,
):
    """Scrive (o sostituisce) l'orario del giorno. Ritorna (override, visite fuori).

    Senza `force`, se restano visite da fare fuori dal nuovo orario risponde
    409 e non scrive niente. Il controllo guarda le finestre che varranno
    davvero (assenze e orari del centro compresi), le stesse dell'agenda,
    ciascuna visita nella sua sede.

    `location`: la sede in cui vale l'orario (una `Location`, o None = in tutte
    le sue sedi). Non detta (la dashboard di prima), resta quella che l'orario
    del giorno ha già, o per uno nuovo quella di `default_day_location`.
    `location_ids`: le sedi di chi salva, per il testo del 409 (`conflict_message`).
    """
    windows = clean_windows(windows)
    with transaction.atomic():
        # Lock sulla riga dell'operatrice, come per i turni: due postazioni che
        # salvano lo stesso giorno non creano due righe (il vincolo lo vieta, e
        # sarebbe un 500).
        Operator.objects.select_for_update().filter(pk=operator.pk).first()
        override = ShiftOverride.objects.filter(operator=operator, date=day).first()
        if location is KEEP_LOCATION:
            location_id = override.location_id if override is not None else default_day_location(operator, day)
        else:
            location_id = location_key(location)
        if override is None:
            override = ShiftOverride.objects.create(
                operator=operator, date=day, windows=windows, note=note or "", location_id=location_id
            )
        else:
            override.windows = windows
            override.note = note or ""
            override.location_id = location_id
            override.save(update_fields=["windows", "note", "location", "updated_at"])
        forget_past_day(operator, day)
        fresh = reloaded(operator)
        outside = visits_outside(visits_of_day(fresh, day), [], _windows_by_location(fresh, day))
        if outside and not force:
            # L'eccezione dentro `atomic` annulla anche la riga appena scritta.
            raise HttpError(409, conflict_message(outside, location_ids))
    return override, outside


def clear_day_override(operator: Operator, day: date_cls) -> bool:
    """Toglie l'orario del giorno: torna a valere il pattern. True se c'era."""
    deleted, _ = ShiftOverride.objects.filter(operator=operator, date=day).delete()
    if deleted:
        forget_past_day(operator, day)
    return bool(deleted)


def mark_day_absent(
    operator: Operator, day: date_cls, absence_type: str, note: str = "", *, force: bool = False, location_ids=None,
):
    """Un'assenza di giornata intera per quel giorno, dall'agenda.

    È una `Absence` come quelle della scheda Staff (stesso registro, stessi
    riepiloghi). Senza `force`, con visite ancora da fare quel giorno risponde
    409: restano in agenda e vanno spostate a mano. `location_ids`: le sedi di
    chi la segna, per il testo del 409 (`conflict_message`).
    """
    if absence_type not in Absence.Type.values:
        raise HttpError(400, "Tipo di assenza non valido")
    outside = visits_outside(visits_of_day(operator, day), [])
    if outside and not force:
        raise HttpError(409, conflict_message(outside, location_ids, absence=True))
    absence = Absence.objects.create(
        operator=operator, date_from=day, date_to=day, type=absence_type, note=note or ""
    )
    return absence, outside
