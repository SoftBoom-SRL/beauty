"""Area HR dell'operatrice: monte ferie e permessi, riepilogo dell'anno, contratti.

Tutto facoltativo: un salone che non imposta niente non vede residui né
contratti, e agenda e turni non cambiano. Le assenze restano quelle di sempre
(`Absence`): il riepilogo le conta, non ne crea di nuove.

Come si contano:
- ferie in GIORNI: i giorni di assenza intera in cui il turno prevedeva lavoro
  (`planned_windows`: pattern, orario del giorno, orari del centro, rapporto di
  lavoro). Una settimana di ferie sopra un riposo fisso del lunedì vale cinque
  giorni, non sei. Senza nessun turno impostato non si sa quando avrebbe
  lavorato: contano i giorni in cui il centro è aperto (o tutti, se gli orari
  del centro non sono impostati);
- permessi in ORE: per un'assenza a ore la fascia che toglie davvero al turno,
  per una giornata intera le ore di turno di quel giorno;
- malattia in giorni di calendario, come il certificato (e, a parte, quelli
  lavorativi persi).
Un giorno coperto da due assenze di giornata intera conta una volta sola, per
quella iniziata più di recente: la malattia segnata durante le ferie le
interrompe, come vuole il contratto. Lo stesso per le ore: due assenze a ore che si
accavallano (o lo stesso permesso salvato due volte) le tolgono una volta sola.

I giorni già passati si contano col turno di allora: chi cambia i turni o gli
orari del centro chiama prima `keep_past_shifts`, che lo scrive sull'assenza.
Se il turno era sbagliato e non cambiato, dallo storico si riconta con quello di
adesso (`recount`).
"""

from datetime import date as date_cls, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone
from ninja.errors import HttpError

from common.media import signed_media_url, stored_upload_name
from common.money import MAX_MONEY
from common.permissions import has_scope

from .models import Absence, LeaveAllowance, Operator, OperatorContract
from .services import _subtract, _time_to_min, opening_windows, out_of_team, planned_windows

HOURS = Decimal("0.01")
MIN_YEAR, MAX_YEAR = 2000, 2100
MAX_WEEKLY_HOURS = Decimal("168")
MAX_VACATION_DAYS = Decimal("366")
MAX_PERMIT_HOURS = Decimal("2000")

# Il tipo che chi non gestisce il personale vede al posto della malattia: il
# motivo di un'assenza per salute è un dato sanitario (GDPR art. 9), e le
# colleghe devono sapere solo che quel giorno lei non c'è.
_MASKED_TYPES = {Absence.Type.SICK: Absence.Type.OTHER}


def sees_hr(ctx) -> bool:
    """Contratti, retribuzione e riepilogo HR: la stessa regola del costo orario
    (`api._sees_hourly_cost`), cioè il titolare o chi ha il permesso «team»."""
    return has_scope(ctx, "team")


def absence_type_seen_by(ctx, absence_type):
    """Il tipo di assenza come lo vede chi guarda: «sick» diventa «other» per
    chi non gestisce il personale. Gli altri tipi passano com'erano."""
    if absence_type is None or sees_hr(ctx):
        return absence_type
    return _MASKED_TYPES.get(absence_type, absence_type)


def absence_seen_by(ctx, absence: Absence) -> dict:
    """L'assenza (schema AbsenceOut) come la vede chi guarda: per una malattia
    mascherata si toglie anche la nota, che spesso dice il perché."""
    shown = absence_type_seen_by(ctx, absence.type)
    return {
        "id": absence.id,
        "date_from": absence.date_from,
        "date_to": absence.date_to,
        "type": shown,
        "note": absence.note if shown == absence.type else "",
        "start_time": absence.start_time,
        "end_time": absence.end_time,
    }


# ---- Monte annuo ---------------------------------------------------------------


def check_year(year: int) -> int:
    if not MIN_YEAR <= int(year) <= MAX_YEAR:
        raise HttpError(400, "Anno non valido")
    return int(year)


def allowance_for(operator: Operator, year: int):
    """La riga del monte che vale per `year`: quella dell'anno o, se manca, la
    più recente degli anni prima (si imposta una volta e vale finché non
    cambia). None se non è mai stato impostato."""
    return operator.leave_allowances.filter(year__lte=year).order_by("-year").first()


def _managed(value) -> bool:
    return value is not None and Decimal(value) > 0


def save_allowance(operator: Operator, year: int, vacation_days, permit_hours) -> LeaveAllowance:
    """Scrive il monte dell'anno: null o 0 = non gestito."""
    year = check_year(year)
    if vacation_days is not None and not (0 <= Decimal(vacation_days) <= MAX_VACATION_DAYS):
        raise HttpError(400, "Giorni di ferie non validi")
    if permit_hours is not None and not (0 <= Decimal(permit_hours) <= MAX_PERMIT_HOURS):
        raise HttpError(400, "Ore di permesso non valide")
    row, _ = LeaveAllowance.objects.update_or_create(
        operator=operator,
        year=year,
        defaults={"vacation_days": vacation_days, "permit_hours": permit_hours},
    )
    return row


# ---- Riepilogo dell'anno ------------------------------------------------------


def _hours(minutes: int) -> Decimal:
    return (Decimal(minutes) / Decimal(60)).quantize(HOURS, rounding=ROUND_HALF_UP)


def _overlap(windows, start: int, end: int) -> int:
    return sum(max(0, min(end, w_end) - max(start, w_start)) for w_start, w_end in windows)


def with_calendar(operators):
    """Le operatrici della queryset con turni, assenze, orari del giorno e impostazioni
    del salone già letti: riepiloghi e occupazione guardano centinaia di giorni, e
    senza prefetch sarebbero tre query per giorno."""
    return operators.select_related("salon", "salon__settings").prefetch_related(
        "shifts", "absences", "shift_overrides"
    )


def _days(first: date_cls, last: date_cls):
    while first <= last:
        yield first
        first += timedelta(days=1)


def keep_past_shifts(operators) -> None:
    """Scrive sulle assenze il turno dei giorni già passati, com'è adesso.

    Da chiamare PRIMA di cambiare i turni di `operators` (una queryset) o gli
    orari del centro, nella stessa transazione. I giorni già scritti restano com'erano.
    Chi non ha ancora nessun turno si salta: i suoi giorni si contano sugli
    orari del centro solo finché il turno non c'è, non perché allora fosse così.
    """
    yesterday = timezone.localdate() - timedelta(days=1)
    for operator in with_calendar(operators):
        if not operator.shifts.all():
            continue
        for absence in operator.absences.all():
            kept = dict(absence.past_shifts or {})
            for day in _days(max(absence.date_from, date_cls(MIN_YEAR, 1, 1)), min(absence.date_to, yesterday)):
                # Fuori dal rapporto di lavoro non c'è turno da ricordare: se la
                # data di arrivo si corregge, quel giorno torna a contare.
                if day.isoformat() not in kept and out_of_team(operator, day) is None:
                    kept[day.isoformat()] = planned_windows(operator, day)
            if len(kept) > len(absence.past_shifts or {}):
                Absence.objects.filter(pk=absence.pk).update(past_shifts=kept)


def forget_past_day(operator: Operator, day: date_cls) -> None:
    """L'orario di quel giorno è stato cambiato a mano: vale quello, non il turno ricordato."""
    for absence in operator.absences.filter(date_from__lte=day, date_to__gte=day, past_shifts__isnull=False):
        if absence.past_shifts.pop(day.isoformat(), None) is not None:
            absence.save(update_fields=["past_shifts"])


def recount(absence: Absence) -> None:
    """Conta l'assenza col turno di adesso: quello di allora era sbagliato, o aggiornato tardi."""
    absence.past_shifts = None
    absence.save(update_fields=["past_shifts"])


def _shifts_of(operator: Operator, absence: Absence, day: date_cls, has_pattern: bool, kept: bool):
    """Le finestre di turno che l'assenza ha tolto quel giorno, None se non si conoscono.

    `kept`: quelle di allora, se il turno nel frattempo è cambiato; falso = come
    se fosse sempre stato quello di adesso. Senza turni si conosce solo il
    passato (o niente).
    """
    if kept and absence.past_shifts and out_of_team(operator, day) is None:
        then = absence.past_shifts.get(day.isoformat())
        if then is not None:
            return then
    return planned_windows(operator, day) if has_pattern else None


def _day_of_work(operator: Operator, day: date_cls, windows) -> tuple[bool, int]:
    """(giorno lavorativo?, minuti di turno previsti) per contare un'assenza."""
    if windows is not None:
        minutes = sum(end - start for start, end in windows)
        return minutes > 0, minutes
    # Senza turni si sa solo se il centro era aperto (e, se non ha orari, si
    # conta il giorno): le ore restano sconosciute. Il centro è la sua sede, se
    # ne ha una: con orari propri (Mare aperta la domenica) valgono quelli.
    opening = opening_windows(operator.salon, day, operator.location_id)
    return (opening is None or bool(opening)), 0


def _tally(operator: Operator, absences: list, first: date_cls, last: date_cls, *, kept: bool) -> tuple[dict, dict]:
    """Quanto contano le assenze fra `first` e `last`: (per tipo, per id dell'assenza)."""
    # Senza nessuna riga di pattern non si sa quando avrebbe lavorato (vedi
    # `_day_of_work`); un orario del giorno isolato non basta a dirlo.
    has_pattern = bool(list(operator.shifts.all()))

    totals: dict[str, dict] = {}
    counts = {absence.id: {"work_days": 0, "minutes": 0} for absence in absences}

    def row_of(absence_type: str) -> dict:
        # anche un tipo che non è (più) fra le scelte ha la sua riga, invece di
        # far cadere il riepilogo
        return totals.setdefault(
            absence_type,
            {"type": absence_type, "calendar_days": 0, "work_days": 0, "minutes": 0, "partial_minutes": 0, "count": 0},
        )

    for value in Absence.Type.values:
        row_of(value)

    def days_of(absence):
        return _days(max(absence.date_from, first), min(absence.date_to, last))

    # Giorno → l'assenza di giornata intera che lo copre (quella iniziata più
    # di recente: la malattia dentro le ferie le interrompe).
    full_days: dict[date_cls, Absence] = {}
    for absence in absences:
        row_of(absence.type)["count"] += 1
        if absence.is_partial:
            continue
        for day in days_of(absence):
            current = full_days.get(day)
            if current is None or (absence.date_from, absence.id) >= (current.date_from, current.id):
                full_days[day] = absence
    # Le assenze a ore contano le ore che tolgono al turno; in un giorno già
    # assente per intero, o in una fascia già tolta da un'altra, non tolgono
    # più niente.
    taken: dict[date_cls, list] = {}
    for absence in absences:
        if not absence.is_partial:
            continue
        band = (_time_to_min(absence.start_time), _time_to_min(absence.end_time))
        for day in days_of(absence):
            if day in full_days:
                continue
            windows = _shifts_of(operator, absence, day, has_pattern, kept)
            if windows is None:
                windows = [(0, 24 * 60)]  # turno sconosciuto: conta la fascia intera
            before = taken.setdefault(day, [])
            minutes = sum(_overlap(windows, start, end) for start, end in _subtract([band], before))
            before.append(band)
            row = row_of(absence.type)
            row["minutes"] += minutes
            row["partial_minutes"] += minutes
            counts[absence.id]["minutes"] += minutes
    for day, absence in full_days.items():
        row = row_of(absence.type)
        row["calendar_days"] += 1
        works, minutes = _day_of_work(operator, day, _shifts_of(operator, absence, day, has_pattern, kept))
        if works:
            for into in (row, counts[absence.id]):
                into["work_days"] += 1
                into["minutes"] += minutes
    return totals, counts


def _history(absences: list, counts: dict, today: dict | None) -> list[dict]:
    """Le assenze dell'anno, dalla più recente, con quanto conta ciascuna (HrAbsenceOut).

    `today`: quanto conterebbero col turno di adesso, None se nessuna ricorda
    quello di allora.
    """
    def count_out(count: dict) -> dict:
        return {"work_days": count["work_days"], "hours": _hours(count["minutes"])}

    out = []
    for absence in sorted(absences, key=lambda a: (a.date_from, a.id), reverse=True):
        count, other = counts[absence.id], (today or counts)[absence.id]
        row = {name: getattr(absence, name) for name in (
            "id", "date_from", "date_to", "type", "note", "start_time", "end_time",
        )}
        out.append({**row, **count_out(count), "with_shifts_now": count_out(other) if other != count else None})
    return out


def hr_summary(operator: Operator, year: int) -> dict:
    """Ferie, permessi, malattia e formazione dell'anno, con lo storico.

    `operator` con turni, assenze, orari del giorno e impostazioni del salone
    già letti (vedi `with_calendar`): si guardano fino a 366 giorni.
    """
    year = check_year(year)
    first, last = date_cls(year, 1, 1), date_cls(year, 12, 31)
    absences = sorted(
        (a for a in operator.absences.all() if a.date_from <= last and a.date_to >= first),
        key=lambda a: (a.date_from, a.id),
    )
    totals, counts = _tally(operator, absences, first, last, kept=True)
    counts_now = None
    if any(a.past_shifts for a in absences):
        counts_now = _tally(operator, absences, first, last, kept=False)[1]

    allowance = allowance_for(operator, year)
    vacation_allowed = allowance.vacation_days if allowance and _managed(allowance.vacation_days) else None
    permit_allowed = allowance.permit_hours if allowance and _managed(allowance.permit_hours) else None
    vacation = totals[Absence.Type.VACATION]
    # Solo il tipo «Permesso»: le festività (24 dicembre, Ferragosto) non sono
    # ore di permesso dell'operatrice e non scalano il suo monte.
    permits = totals[Absence.Type.PERMIT]
    sick = totals[Absence.Type.SICK]
    vacation_used = Decimal(vacation["work_days"])
    permit_used = _hours(permits["minutes"])
    return {
        "operator_id": operator.id,
        "year": year,
        "counted_on_shifts": bool(operator.shifts.all()),
        "allowance": {
            "year": allowance.year if allowance else None,
            "inherited": bool(allowance and allowance.year != year),
            "vacation_days": allowance.vacation_days if allowance else None,
            "permit_hours": allowance.permit_hours if allowance else None,
        },
        "vacation": {
            "used_days": vacation_used,
            "residual_days": (vacation_allowed - vacation_used) if vacation_allowed is not None else None,
            # le ferie segnate a ore (rare): non entrano nei giorni
            "partial_hours": _hours(vacation["partial_minutes"]),
        },
        "permits": {
            "used_hours": permit_used,
            "residual_hours": (permit_allowed - permit_used) if permit_allowed is not None else None,
        },
        "sick": {
            "days": sick["calendar_days"],
            "work_days": sick["work_days"],
            "episodes": sick["count"],
        },
        "by_type": [
            {
                "type": row["type"],
                "count": row["count"],
                "calendar_days": row["calendar_days"],
                "work_days": row["work_days"],
                "hours": _hours(row["minutes"]),
            }
            for row in totals.values()
        ],
        "history": _history(absences, counts, counts_now),
    }


# ---- Contratti -----------------------------------------------------------------


def contract_out(contract: OperatorContract) -> dict:
    return {
        "id": contract.id,
        "operator_id": contract.operator_id,
        "kind": contract.kind,
        "start_date": contract.start_date,
        "end_date": contract.end_date,
        "weekly_hours": contract.weekly_hours,
        "level": contract.level,
        "ccnl": contract.ccnl,
        "gross_monthly_salary": contract.gross_monthly_salary,
        "note": contract.note,
        # URL firmato e a scadenza: il documento sta sotto un prefisso riservato
        # di /media/ e senza token non si scarica.
        "document_url": signed_media_url(contract.document) if contract.document else None,
        "document_name": contract.document_name,
        "created_at": contract.created_at,
        "updated_at": contract.updated_at,
    }


def validate_contract(payload: dict, current: OperatorContract | None = None) -> None:
    """Tipo fra quelli previsti, fine non prima dell'inizio, ore e importi nei
    limiti delle colonne (400, non 500). In modifica il corpo può portare un
    solo estremo: l'altro è quello salvato."""
    if "kind" in payload and payload["kind"] not in OperatorContract.Kind.values:
        raise HttpError(400, "Tipo di contratto non valido")
    start = payload.get("start_date", current.start_date if current else None)
    end = payload["end_date"] if "end_date" in payload else (current.end_date if current else None)
    if start is None:
        raise HttpError(400, "Serve la data di inizio del contratto")
    if end is not None and end < start:
        raise HttpError(400, "La fine del contratto non può venire prima dell'inizio")
    hours = payload.get("weekly_hours")
    if hours is not None and not (0 < Decimal(hours) <= MAX_WEEKLY_HOURS):
        raise HttpError(400, "Ore settimanali non valide")
    salary = payload.get("gross_monthly_salary")
    if salary is not None and not (0 <= Decimal(salary) <= MAX_MONEY):
        raise HttpError(400, "Retribuzione non valida")


_CONTRACT_FIELDS = (
    "kind", "start_date", "end_date", "weekly_hours", "level", "ccnl", "gross_monthly_salary", "note",
)


def save_contract(contract: OperatorContract, payload: dict) -> OperatorContract:
    """Scrive i soli campi presenti in `payload` (in creazione: tutti)."""
    validate_contract(payload, None if contract.pk is None else contract)
    for name in _CONTRACT_FIELDS:
        if name in payload:
            value = payload[name]
            if name in ("level", "ccnl", "note"):
                value = (value or "").strip()
            setattr(contract, name, value)
    contract.save()
    return contract


def attach_contract_document(contract: OperatorContract, uploaded) -> OperatorContract:
    """Il documento firmato del contratto: sostituisce quello di prima.

    Stessa regola degli allegati delle clienti (common.media): tipo nella
    whitelist, estensione coerente, nome del file generato dal server.
    """
    stored = stored_upload_name(
        uploaded,
        allowed_types=OperatorContract.DOCUMENT_TYPES,
        max_bytes=OperatorContract.MAX_DOCUMENT_BYTES,
    )
    with transaction.atomic():
        if contract.document:
            contract.document.delete(save=False)
        contract.document_name = (uploaded.name or "")[:200]
        contract.document.save(stored, uploaded, save=False)
        contract.save(update_fields=["document", "document_name", "updated_at"])
    return contract


def remove_contract_document(contract: OperatorContract) -> OperatorContract:
    if contract.document:
        contract.document.delete(save=False)
    contract.document = ""
    contract.document_name = ""
    contract.save(update_fields=["document", "document_name", "updated_at"])
    return contract


def delete_contract(contract: OperatorContract) -> None:
    """Cancella il contratto e il suo documento dal disco."""
    if contract.document:
        contract.document.delete(save=False)
    contract.delete()


def contract_or_404(operator: Operator, contract_id: int) -> OperatorContract:
    """Il contratto di QUESTA operatrice, o 404."""
    contract = operator.contracts.filter(pk=contract_id).first()
    if contract is None:
        raise HttpError(404, "Contratto non trovato")
    return contract
