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
"""

from datetime import date as date_cls

from django.db import transaction
from ninja.errors import HttpError

from apps.agenda.models import Appointment

from .models import Absence, Operator, ShiftOverride
from .services import (
    _current_absence,
    _working_windows,
    min_to_hm,
    opening_windows,
    out_of_team,
    override_out,
    partial_absences,
    shift_override_on,
)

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


def visits_of_day(operator: Operator, day: date_cls) -> list[dict]:
    """I servizi dell'operatrice in quel giorno ancora da fare, con i loro minuti.

    Ogni voce è un servizio che esegue LEI (anche dentro la visita di una
    collega), con l'inizio concatenato dall'orario della visita come in agenda.
    Le voci senza tempo (gli aggiuntivi) non occupano niente e non contano.
    """
    from apps.agenda.services.timegrid import day_and_minute  # lazy: l'agenda dipende dallo staff

    appointments = (
        Appointment.objects.filter(
            salon_id=operator.salon_id,
            start__date=day,
            status__in=_PENDING_STATUSES,
            removed_from_agenda_at__isnull=True,
        )
        .select_related("client")
        .prefetch_related("items")
        .order_by("start", "id")
    )
    out = []
    for appointment in appointments:
        _day, offset = day_and_minute(appointment.start)
        for item in appointment.items.all():
            start, end = offset, offset + item.duration_min
            offset = end + item.soak_min
            if item.operator_id != operator.id or not item.duration_min:
                continue
            out.append(
                {
                    "appointment_id": appointment.id,
                    "start_min": start,
                    "end_min": end,
                    "client_name": appointment.client.full_name if appointment.client_id else "",
                }
            )
    return out


def visits_outside(visits: list[dict], windows) -> list[dict]:
    """Le voci che non stanno per intero dentro una finestra (una per visita)."""
    seen, out = set(), []
    for visit in visits:
        inside = any(start <= visit["start_min"] and visit["end_min"] <= end for start, end in windows)
        if inside or visit["appointment_id"] in seen:
            continue
        seen.add(visit["appointment_id"])
        out.append(visit)
    return out


def conflict_message(outside: list[dict]) -> str:
    """Il testo del 409: quante visite restano fuori e le prime, con l'ora."""
    names = ", ".join(
        f"{min_to_hm(v['start_min'])} {v['client_name']}".strip() for v in outside[:3]
    )
    more = f" e altre {len(outside) - 3}" if len(outside) > 3 else ""
    count = "1 visita resta" if len(outside) == 1 else f"{len(outside)} visite restano"
    return (
        f"{count} fuori dal nuovo orario ({names}{more}): non vengono spostate né "
        "cancellate. Conferma per salvare comunque e spostale tu."
    )


def day_schedule(operator: Operator, day: date_cls) -> dict:
    """Che cosa vale per l'operatrice in quel giorno, per il pannello dell'agenda.

    `pattern_windows`: cosa direbbe il pattern settimanale (con gli orari del
    centro, senza assenze); `override`: l'orario del giorno se c'è;
    `windows`: le finestre che valgono davvero (`shift_windows`); l'assenza di
    giornata intera e quelle a ore; le visite fuori dalle finestre.
    """
    windows = _working_windows(operator, day, absences=True)
    pattern = _working_windows(operator, day, absences=False, use_override=False)
    opening = opening_windows(operator.salon, day)
    visits = visits_of_day(operator, day)
    return {
        "operator_id": operator.id,
        "date": day,
        "pattern_windows": _hm_pairs(pattern),
        "override": override_out(shift_override_on(operator, day)),
        "windows": _hm_pairs(windows),
        "absence": _current_absence(operator, day),
        "partial_absences": partial_absences(operator, day),
        "out_of_team": out_of_team(operator, day),
        "opening": None if opening is None else _hm_pairs(opening),
        "outside_visits": visits_outside(visits, windows),
    }


def _reloaded(operator: Operator) -> Operator:
    """L'operatrice riletta con turni, assenze e orari del giorno: dopo una
    scrittura il riepilogo deve vedere lo stato nuovo, non la cache del prefetch."""
    return (
        Operator.objects.select_related("salon", "salon__settings")
        .prefetch_related("shifts", "absences", "shift_overrides")
        .get(pk=operator.pk)
    )


def set_day_override(operator: Operator, day: date_cls, windows, note: str = "", *, force: bool = False):
    """Scrive (o sostituisce) l'orario del giorno. Ritorna (override, visite fuori).

    Senza `force`, se restano visite da fare fuori dal nuovo orario risponde
    409 e non scrive niente. Il controllo guarda le finestre che varranno
    davvero (assenze e orari del centro compresi), le stesse dell'agenda.
    """
    windows = clean_windows(windows)
    with transaction.atomic():
        # Lock sulla riga dell'operatrice, come per i turni: due postazioni che
        # salvano lo stesso giorno non creano due righe (il vincolo lo vieta, e
        # sarebbe un 500).
        Operator.objects.select_for_update().filter(pk=operator.pk).first()
        override, _created = ShiftOverride.objects.get_or_create(
            operator=operator, date=day, defaults={"windows": windows, "note": note or ""}
        )
        if not _created:
            override.windows = windows
            override.note = note or ""
            override.save(update_fields=["windows", "note", "updated_at"])
        fresh = _reloaded(operator)
        outside = visits_outside(visits_of_day(fresh, day), _working_windows(fresh, day, absences=True))
        if outside and not force:
            # L'eccezione dentro `atomic` annulla anche la riga appena scritta.
            raise HttpError(409, conflict_message(outside))
    return override, outside


def clear_day_override(operator: Operator, day: date_cls) -> bool:
    """Toglie l'orario del giorno: torna a valere il pattern. True se c'era."""
    deleted, _ = ShiftOverride.objects.filter(operator=operator, date=day).delete()
    return bool(deleted)


def mark_day_absent(operator: Operator, day: date_cls, absence_type: str, note: str = "", *, force: bool = False):
    """Un'assenza di giornata intera per quel giorno, dall'agenda.

    È una `Absence` come quelle della scheda Staff (stesso registro, stessi
    riepiloghi). Senza `force`, con visite ancora da fare quel giorno risponde
    409: restano in agenda e vanno spostate a mano.
    """
    if absence_type not in Absence.Type.values:
        raise HttpError(400, "Tipo di assenza non valido")
    outside = visits_outside(visits_of_day(operator, day), [])
    if outside and not force:
        raise HttpError(409, conflict_message(outside))
    absence = Absence.objects.create(
        operator=operator, date_from=day, date_to=day, type=absence_type, note=note or ""
    )
    return absence, outside
