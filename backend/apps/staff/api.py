"""Endpoint /api/staff — operatrici, turni, assenze, performance, clienti serviti,
orario di un giorno (dall'agenda)."""

from datetime import date as date_cls
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone
from ninja import Router
from ninja.errors import HttpError

from apps.core.services import default_location, get_salon_by_slug, log_activity
from common import ratelimit
from common.auth import staff_auth
from common.permissions import has_scope, require_scope
from common.schemas import OkOut
from common.utils import salon_get
from common.validation import require_hex_color

from . import days as day_rules
from .models import Absence, Operator
from .operators import (
    absence_or_404,
    delete_operator as delete_or_archive_operator,
    replace_operator_shifts,
    save_operator,
    validate_absence,
)
from .schemas import (
    AbsenceIn,
    AbsenceOut,
    DayAbsenceIn,
    DayScheduleOut,
    OperatorColorIn,
    OperatorDeleteOut,
    OperatorDetailOut,
    OperatorIn,
    OperatorOut,
    OperatorPatchIn,
    OperatorStatusOut,
    PerformanceOut,
    PublicOperatorOut,
    RosterOut,
    ServedClientOut,
    ShiftOverrideIn,
    ShiftsReplaceIn,
    WeeklyShiftOut,
)
from .services import min_to_hm, roster, today_status
from .stats import (
    first_work_day,
    month_revenue_by_operator,
    occupancy_series,
    performance_series,
    served_clients,
    today_clients_by_operator,
)

router = Router(tags=["staff"])

PUBLIC_OPERATORS_MAX_PER_WINDOW = 120
PUBLIC_OPERATORS_WINDOW_SECONDS = 300


# ---- Helpers -----------------------------------------------------------------


def _operators_qs(ctx):
    # `today_status` legge turni, assenze e orari di apertura del salone: senza
    # questi precaricamenti la lista operatrici faceva una manciata di query per
    # riga, su una pagina che sta aperta tutto il giorno.
    return (
        Operator.objects.filter(salon=ctx.salon)
        .select_related("salon", "salon__settings")
        .prefetch_related("services", "new_client_services", "shifts", "absences", "shift_overrides")
    )


def _sees_cash(ctx) -> bool:
    """Incassi per operatrice e spesa delle clienti sono dati di cassa.

    La stessa regola della scheda cliente (`get_client`) e delle vendite
    (`list_sales` chiede `sales` anche col filtro operatrice): senza, il ruolo
    «Operatrice» — dato proprio perché non veda gli incassi — li leggeva tutti
    da /api/staff (09-01, 10-09).
    """
    return has_scope(ctx, "sales")


def _sees_hourly_cost(ctx) -> bool:
    """Il costo orario è un dato salariale: lo vede chi gestisce il personale."""
    return has_scope(ctx, "team")


def _hr_operator(ctx, operator_id: int) -> Operator:
    """L'operatrice del salone con turni, assenze, orari del giorno e impostazioni
    del salone già letti: riepiloghi e occupazione guardano centinaia di giorni,
    e senza prefetch sarebbero tre query per giorno."""
    operator = (
        Operator.objects.filter(salon=ctx.salon, pk=operator_id)
        .select_related("salon", "salon__settings")
        .prefetch_related("shifts", "absences", "shift_overrides")
        .first()
    )
    if operator is None:
        raise HttpError(404, "Operatrice non trovata")
    return operator


def _parse_date(raw: str) -> date_cls:
    from apps.agenda.api.params import _parse_day  # lazy: l'agenda dipende dallo staff

    return _parse_day(raw)


def _operator_out(op: Operator, ctx) -> dict:
    hourly_cost_visible = _sees_hourly_cost(ctx)
    return {
        "id": op.id,
        "first_name": op.first_name,
        "last_name": op.last_name,
        "initials": op.initials,
        "color": op.color,
        "role_title": op.role_title,
        "location_id": op.location_id,
        "user_id": op.user_id,
        "service_ids": [s.id for s in op.services.all()],
        "new_client_service_ids": [s.id for s in op.new_client_services.all()],
        # null e non 0: «0 €/h» sarebbe un dato falso, non un dato nascosto (C6).
        "hourly_cost": op.hourly_cost if hourly_cost_visible else None,
        "cycle_weeks": op.cycle_weeks,
        "employed_from": op.employed_from,
        "employed_until": op.employed_until,
        "active": op.active,
        "order": op.order,
        "cash_hidden": not hourly_cost_visible,
    }


# ---- Lista operatrici con stato di oggi ----------------------------------------


@router.get("/", auth=staff_auth, response=list[OperatorStatusOut])
def list_operators(request, include_inactive: bool = False):
    """Operatrici con lo stato di oggi.

    `include_inactive=true` restituisce anche le disattivate (`active: false`,
    C8): la scheda si apriva solo da questa lista, quindi un'operatrice spenta
    per errore o rientrata dopo mesi non si ritrovava più per riattivarla
    (09-05, 15-05).
    """
    ctx = request.auth
    today = timezone.localdate()
    operators = _operators_qs(ctx)
    if not include_inactive:
        operators = operators.filter(active=True)
    operators = list(operators)
    sees_cash = _sees_cash(ctx)
    # Incasso del mese e clienti di oggi in due query per l'intera lista, non
    # due per operatrice (vedi `month_revenue_by_operator`).
    revenues = month_revenue_by_operator(operators, today) if sees_cash else {}
    clients = today_clients_by_operator(operators, today)
    result = []
    for op in operators:
        status = today_status(op, today)
        out = _operator_out(op, ctx)
        out.update(
            {
                "on_shift": status["on_shift"],
                "windows": [(min_to_hm(a), min_to_hm(b)) for a, b in status["windows"]],
                "absence_type": status["absence_type"],
                "out_of_team": status["out_of_team"],
                "month_revenue": revenues.get(op.id, Decimal("0")) if sees_cash else None,
                "today_clients": clients.get(op.id, 0),
                "cash_hidden": out["cash_hidden"] or not sees_cash,
            }
        )
        result.append(out)
    return result


# ---- Turni del team ------------------------------------------------------------

ROSTER_MAX_DAYS = 42


@router.get("/roster", auth=staff_auth, response=RosterOut)
def get_roster(request, start: str, days: int = 14, location_id: int = None):
    """I turni delle operatrici attive giorno per giorno, da `start` per `days`
    giorni (al massimo 42): finestre di turno, settimana del ciclo e assenze, con
    gli orari del centro. Con `location_id` le operatrici della sede e quelle
    senza sede, come in agenda. Si legge come l'elenco operatrici, senza
    permessi in più; le assenze si scrivono con i loro endpoint (permesso «team»)."""
    from apps.agenda.api.params import _parse_day  # lazy: l'agenda dipende dallo staff

    ctx = request.auth
    first = _parse_day(start)
    if not 1 <= days <= ROSTER_MAX_DAYS:
        raise HttpError(400, f"Intervallo non valido (da 1 a {ROSTER_MAX_DAYS} giorni)")
    operators = _operators_qs(ctx).filter(active=True).order_by("order", "id")
    if location_id:
        operators = operators.filter(Q(location__isnull=True) | Q(location_id=location_id))
    operators = list(operators)
    return {"operators": operators, "days": roster(ctx.salon, operators, first, days)}


# ---- CRUD operatrici -----------------------------------------------------------


@router.post("/", auth=staff_auth, response=OperatorOut)
def create_operator(request, data: OperatorIn):
    ctx = request.auth
    require_scope(ctx, "team")
    operator = save_operator(Operator(), ctx, data.dict())
    log_activity(
        ctx.salon,
        "operator.created",
        f"Nuova operatrice: {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        payload={"operator_id": operator.id},
    )
    return _operator_out(operator, ctx)


@router.get("/{int:operator_id}", auth=staff_auth, response=OperatorDetailOut)
def get_operator(request, operator_id: int):
    op = salon_get(Operator, request.auth, operator_id)
    out = _operator_out(op, request.auth)
    out["shifts"] = list(op.shifts.all())
    out["first_work_day"] = first_work_day(op)
    return out


@router.put("/{int:operator_id}", auth=staff_auth, response=OperatorOut)
def update_operator(request, operator_id: int, data: OperatorPatchIn):
    ctx = request.auth
    require_scope(ctx, "team")
    operator = salon_get(Operator, ctx, operator_id)
    operator = save_operator(operator, ctx, data.dict(exclude_unset=True))
    log_activity(
        ctx.salon,
        "operator.updated",
        f"Operatrice aggiornata: {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        payload={"operator_id": operator.id},
    )
    return _operator_out(operator, ctx)


@router.patch("/{int:operator_id}/color", auth=staff_auth, response=OperatorOut)
def set_operator_color(request, operator_id: int, data: OperatorColorIn):
    """Colore dell'operatrice in agenda: condiviso fra tutte le postazioni.

    Prima viveva solo nello stato locale della dashboard e ogni pc vedeva il
    suo. Basta il permesso agenda: è una preferenza di lavoro in sala, non
    un dato anagrafico. L'evento `operator.updated` fa ricaricare le altre.
    """
    ctx = request.auth
    require_scope(ctx, "agenda")
    operator = salon_get(Operator, ctx, operator_id)
    color = (data.color or "").strip()
    require_hex_color(color)
    operator.color = color.upper()
    operator.save(update_fields=["color"])
    log_activity(
        ctx.salon,
        "operator.updated",
        f"Colore in agenda di {operator.first_name} aggiornato",
        actor=ctx.user,
        payload={"operator_id": operator.id, "color": operator.color},
    )
    return _operator_out(operator, ctx)


@router.delete("/{int:operator_id}", auth=staff_auth, response=OperatorDeleteOut)
def delete_operator(request, operator_id: int):
    """Elimina l'operatrice. Con appuntamenti o vendite resta in archivio
    (non attiva, storico intatto) e `deleted` è falso; senza, si cancella."""
    ctx = request.auth
    require_scope(ctx, "team")
    operator = salon_get(Operator, ctx, operator_id)
    operator_id, name = operator.id, f"{operator.first_name} {operator.last_name}"
    deleted = delete_or_archive_operator(operator)
    log_activity(
        ctx.salon,
        "operator.deleted",
        f"Operatrice {'eliminata' if deleted else 'archiviata'}: {name}",
        actor=ctx.user,
        payload={"operator_id": operator_id, "deleted": deleted},
    )
    return {"ok": True, "deleted": deleted}


# ---- Turni: sostituzione integrale del pattern ---------------------------------


@router.put("/{int:operator_id}/shifts", auth=staff_auth, response=list[WeeklyShiftOut])
def replace_shifts(request, operator_id: int, data: ShiftsReplaceIn):
    ctx = request.auth
    require_scope(ctx, "team")
    operator = salon_get(Operator, ctx, operator_id)
    operator, shifts = replace_operator_shifts(operator, data.shifts)
    log_activity(
        ctx.salon,
        "operator.shifts_updated",
        f"Turni aggiornati per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        payload={"operator_id": operator.id, "shifts_count": len(shifts)},
    )
    return list(operator.shifts.all())


# ---- Assenze -----------------------------------------------------------------


@router.get("/{int:operator_id}/absences", auth=staff_auth, response=list[AbsenceOut])
def list_absences(request, operator_id: int):
    operator = salon_get(Operator, request.auth, operator_id)
    return operator.absences.all()


@router.post("/{int:operator_id}/absences", auth=staff_auth, response=AbsenceOut)
def create_absence(request, operator_id: int, data: AbsenceIn):
    ctx = request.auth
    require_scope(ctx, "team")
    operator = salon_get(Operator, ctx, operator_id)
    validate_absence(data)
    absence = Absence.objects.create(operator=operator, **data.dict())
    log_activity(
        ctx.salon,
        "operator.absence_created",
        f"Assenza registrata per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        payload={"operator_id": operator.id, "absence_id": absence.id},
    )
    return absence


@router.put("/{int:operator_id}/absences/{int:absence_id}", auth=staff_auth, response=AbsenceOut)
def update_absence(request, operator_id: int, absence_id: int, data: AbsenceIn):
    ctx = request.auth
    require_scope(ctx, "team")
    operator = salon_get(Operator, ctx, operator_id)
    absence = absence_or_404(operator, absence_id)
    validate_absence(data)
    for name, value in data.dict().items():
        setattr(absence, name, value)
    absence.save()
    log_activity(
        ctx.salon,
        "operator.absence_updated",
        f"Assenza aggiornata per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        payload={"operator_id": operator.id, "absence_id": absence.id},
    )
    return absence


@router.delete("/{int:operator_id}/absences/{int:absence_id}", auth=staff_auth, response=OkOut)
def delete_absence(request, operator_id: int, absence_id: int):
    ctx = request.auth
    require_scope(ctx, "team")
    operator = salon_get(Operator, ctx, operator_id)
    absence = absence_or_404(operator, absence_id)
    absence.delete()
    log_activity(
        ctx.salon,
        "operator.absence_deleted",
        f"Assenza eliminata per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        payload={"operator_id": operator.id},
    )
    return OkOut()


# ---- Performance e clienti serviti ---------------------------------------------


@router.get("/{int:operator_id}/performance", auth=staff_auth, response=list[PerformanceOut])
def get_performance(request, operator_id: int, months: int = 6):
    """Serie mensile: incassi (null senza il permesso vendite), vendite e
    occupazione (minuti prenotati / minuti di turno, la regola di Analisi)."""
    ctx = request.auth
    operator = salon_get(Operator, ctx, operator_id)
    series = performance_series(operator, months=months)
    occupancy = {row["month"]: row for row in occupancy_series(_hr_operator(ctx, operator_id), months=months)}
    for row in series:
        row.update({k: v for k, v in occupancy.get(row["month"], {}).items() if k != "month"})
    if not _sees_cash(ctx):
        # Il fatturato mese per mese dell'operatrice è un dato di cassa (C6).
        for row in series:
            row["revenue"] = None
            row["services_revenue"] = None
            row["products_revenue"] = None
            row["cash_hidden"] = True
    return series


@router.get("/{int:operator_id}/clients", auth=staff_auth, response=list[ServedClientOut])
def get_served_clients(request, operator_id: int, q: str = ""):
    ctx = request.auth
    operator = salon_get(Operator, ctx, operator_id)
    rows = served_clients(operator, q=q)
    if not _sees_cash(ctx):
        # Spesa, visite e ultima visita: gli stessi dati che la scheda cliente
        # nasconde a chi non ha il permesso vendite (`stats_hidden`), che qui
        # passavano comunque (09-01, C6).
        for row in rows:
            row.update(visits=None, last_visit=None, total_spent=None, cash_hidden=True)
    return rows


# ---- Orario di un giorno (dall'agenda) ---------------------------------------------


def _day_out(ctx, operator_id: int, day: date_cls) -> dict:
    return day_rules.day_schedule(_hr_operator(ctx, operator_id), day)


@router.get("/{int:operator_id}/days/{day}", auth=staff_auth, response=DayScheduleOut)
def get_day(request, operator_id: int, day: str):
    """Cosa vale per l'operatrice in quel giorno: il pattern, l'orario del
    giorno se è stato cambiato, le finestre vere (quelle dell'agenda), le
    assenze e le visite da fare che restano fuori turno. Permesso «team»,
    come i turni."""
    ctx = request.auth
    require_scope(ctx, "team")
    return _day_out(ctx, operator_id, _parse_date(day))


@router.put("/{int:operator_id}/days/{day}", auth=staff_auth, response=DayScheduleOut)
def set_day(request, operator_id: int, day: str, data: ShiftOverrideIn):
    """Cambia l'orario di QUEL giorno soltanto (il pattern resta com'è):
    `windows` vuoto = riposo. Con visite ancora da fare fuori dal nuovo orario
    risponde 409 e non salva; con `force: true` salva e le visite restano dove
    sono, da spostare a mano. Permesso «team»."""
    ctx = request.auth
    require_scope(ctx, "team")
    on = _parse_date(day)
    operator = salon_get(Operator, ctx, operator_id)
    override, outside = day_rules.set_day_override(
        operator, on, data.windows, data.note.strip(), force=data.force
    )
    name = f"{operator.first_name} {operator.last_name}"
    log_activity(
        ctx.salon,
        "operator.shift_override_set",
        f"Orario del {on.strftime('%d/%m/%Y')} cambiato per {name}"
        + (" (riposo)" if override.is_rest else ""),
        actor=ctx.user,
        payload={"operator_id": operator.id, "date": on.isoformat(), "rest": override.is_rest,
                 "visits_outside": len(outside)},
    )
    return _day_out(ctx, operator_id, on)


@router.delete("/{int:operator_id}/days/{day}", auth=staff_auth, response=DayScheduleOut)
def clear_day(request, operator_id: int, day: str):
    """Ripristina il turno del pattern per quel giorno (toglie l'orario del
    giorno). Le visite fuori dal turno ripristinato, se ce ne sono, si leggono
    in `outside_visits`. Permesso «team»."""
    ctx = request.auth
    require_scope(ctx, "team")
    on = _parse_date(day)
    operator = salon_get(Operator, ctx, operator_id)
    if day_rules.clear_day_override(operator, on):
        log_activity(
            ctx.salon,
            "operator.shift_override_deleted",
            f"Ripristinato il turno del {on.strftime('%d/%m/%Y')} per {operator.first_name} {operator.last_name}",
            actor=ctx.user,
            payload={"operator_id": operator.id, "date": on.isoformat()},
        )
    return _day_out(ctx, operator_id, on)


@router.post("/{int:operator_id}/days/{day}/absence", auth=staff_auth, response=DayScheduleOut)
def mark_day_absence(request, operator_id: int, day: str, data: DayAbsenceIn):
    """Assente tutto quel giorno (ferie, permesso, malattia, formazione, altro):
    un'assenza come quelle della scheda Staff. Con visite ancora da fare quel
    giorno risponde 409; con `force: true` la segna e le visite restano da
    spostare. Permesso «team»."""
    ctx = request.auth
    require_scope(ctx, "team")
    on = _parse_date(day)
    operator = salon_get(Operator, ctx, operator_id)
    absence, _outside = day_rules.mark_day_absent(
        operator, on, data.type, data.note.strip(), force=data.force
    )
    log_activity(
        ctx.salon,
        "operator.absence_created",
        f"Assenza registrata per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        payload={"operator_id": operator.id, "absence_id": absence.id},
    )
    return _day_out(ctx, operator_id, on)


# ---- Endpoint pubblico (web app cliente, no auth) -------------------------------


@router.get("/public/operators", response=list[PublicOperatorOut])
def public_operators(request, salon: str):
    """Operatrici prenotabili dall'app, per la scelta dello stilista.

    Solo quelle della sede su cui l'app cerca e prenota (la predefinita) e
    quelle senza sede, lo stesso filtro di `agenda.services.occupancy._operators_qs`.
    Elencandole tutte, la cliente sceglieva una stilista di un'altra sede, la
    ricerca le mostrava orari di una collega e la conferma rispondeva 400
    «Operatrice non idonea»: con lei dall'app non si prenotava mai (09-03,
    16-04, 04-04).
    """
    s = get_salon_by_slug(salon)
    # Endpoint senza auth: come la disponibilità pubblica in agenda, va limitato
    # per IP, altrimenti chiunque può sfogliare il team di ogni salone a raffica.
    ratelimit.enforce_public(
        request, s, "operators", PUBLIC_OPERATORS_MAX_PER_WINDOW, PUBLIC_OPERATORS_WINDOW_SECONDS
    )
    # Chi ha finito il rapporto di lavoro non si sceglie più: non avrebbe
    # nessun orario libero, e la cliente non capirebbe perché.
    operators = Operator.objects.filter(salon=s, active=True).exclude(
        employed_until__lt=timezone.localdate()
    )
    location = default_location(s)
    if location is not None:
        operators = operators.filter(Q(location__isnull=True) | Q(location=location))
    operators = operators.order_by("order", "id").prefetch_related("services")
    return [
        {
            "id": op.id,
            "first_name": op.first_name,
            "last_name": op.last_name,
            "initials": op.initials,
            "color": op.color,
            # `values_list` avrebbe ignorato il prefetch e rifatto una query per riga.
            "service_ids": [service.id for service in op.services.all()],
        }
        for op in operators
    ]
