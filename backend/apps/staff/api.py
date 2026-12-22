"""Endpoint /api/staff — operatrici, turni, assenze, performance, clienti serviti,
orario di un giorno (dall'agenda), area HR (monte ferie e permessi, riepilogo
dell'anno, contratti)."""

from copy import copy
from datetime import date as date_cls
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone
from ninja import File, Router
from ninja.errors import HttpError
from ninja.files import UploadedFile

from apps.core.services import get_salon_by_slug, log_activity
from common import ratelimit
from common.auth import staff_auth
from common.permissions import (
    allowed_location_ids,
    has_scope,
    location_q,
    location_reach,
    location_scope,
    require_scope,
    require_within_my_locations,
    visible_or_404,
)
from common.schemas import OkOut
from common.utils import salon_get
from common.validation import require_hex_color

from . import days as day_rules
from . import hr
from .models import Absence, Operator, OperatorContract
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
    ContractIn,
    ContractOut,
    ContractPatchIn,
    DayAbsenceIn,
    DayScheduleOut,
    HrSummaryOut,
    LeaveAllowanceIn,
    LeaveAllowanceOut,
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
    visits_ahead,
)

router = Router(tags=["staff"])

PUBLIC_OPERATORS_MAX_PER_WINDOW = 120
PUBLIC_OPERATORS_WINDOW_SECONDS = 300


# ---- Helpers -----------------------------------------------------------------


def _operators_qs(ctx):
    # `today_status` legge turni, assenze e orari di apertura del salone: senza
    # questi precaricamenti la lista operatrici faceva una manciata di query per
    # riga, su una pagina che sta aperta tutto il giorno.
    # Chi vede solo alcune sedi vede le loro operatrici e quelle senza sede.
    return (
        Operator.objects.filter(salon=ctx.salon)
        .filter(location_q(allowed_location_ids(ctx)))
        .select_related("salon", "salon__settings")
        .prefetch_related("services", "new_client_services", "shifts", "absences", "shift_overrides")
    )


def _operator(ctx, operator_id) -> Operator:
    """L'operatrice del salone, se è di una sede che chi chiama vede (o senza sede); 404 altrimenti."""
    return visible_or_404(ctx, salon_get(Operator, ctx, operator_id))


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
    """L'operatrice del salone con tutto il suo calendario già letto (`hr.with_calendar`).
    Come `_operator`, 404 per un'operatrice di una sede che chi chiama non vede."""
    operator = hr.with_calendar(Operator.objects.filter(salon=ctx.salon, pk=operator_id)).first()
    if operator is None:
        raise HttpError(404, "Operatrice non trovata")
    return visible_or_404(ctx, operator)


# Chi vede solo alcune sedi gestisce le operatrici di quelle: una manager di
# Nord spostava su Nord Giulia, che gira su tutte le sedi (sparendo dall'agenda e
# dalla prenotazione online di Sud), e metteva in «Tutte le sedi», o creava senza
# sede, un'operatrice che diventava prenotabile anche a Sud (rilievo 17). Le
# operatrici senza sede le gestisce chi le vede tutte.
OTHER_LOCATIONS_OPERATOR = (
    "Quest'operatrice lavora anche in sedi a cui non hai accesso: può modificarla chi le vede tutte"
)
OPERATOR_LOCATION_REQUIRED = "Scegli una delle tue sedi per l'operatrice"


def _require_operator_within(ctx, operator) -> None:
    """403 se chi chiama è limitato e l'operatrice è di un'altra sede o senza sede (tutte)."""
    require_within_my_locations(ctx, location_reach(operator.location_id), OTHER_LOCATIONS_OPERATOR)


def _require_operator_location(ctx, location_id) -> None:
    """La sede in cui chi chiama mette l'operatrice: per chi è limitato, una delle sue (mai «tutte»)."""
    require_within_my_locations(ctx, location_reach(location_id), OPERATOR_LOCATION_REQUIRED)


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
    # due per operatrice (vedi `month_revenue_by_operator`); tutti e due delle
    # sedi di chi guarda (e senza sede), come la performance.
    places = allowed_location_ids(ctx)
    revenues = month_revenue_by_operator(operators, today, places) if sees_cash else {}
    clients = today_clients_by_operator(operators, today, places)
    result = []
    for op in operators:
        status = today_status(op, today)
        out = _operator_out(op, ctx)
        out.update(
            {
                "on_shift": status["on_shift"],
                "windows": [(min_to_hm(a), min_to_hm(b)) for a, b in status["windows"]],
                # la malattia la vede solo chi gestisce il personale (hr.py)
                "absence_type": hr.absence_type_seen_by(ctx, status["absence_type"]),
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
    senza sede, come in agenda (403 per una sede che chi chiama non vede), con
    i turni e gli orari di quella sede: un'operatrice che gira fra le sedi ha
    lì solo i turni di lì. Si legge come l'elenco operatrici, senza permessi in
    più; le assenze si scrivono con i loro endpoint (permesso «team»)."""
    from apps.agenda.api.params import _parse_day  # lazy: l'agenda dipende dallo staff

    ctx = request.auth
    first = _parse_day(start)
    if not 1 <= days <= ROSTER_MAX_DAYS:
        raise HttpError(400, f"Intervallo non valido (da 1 a {ROSTER_MAX_DAYS} giorni)")
    operators = _operators_qs(ctx).filter(active=True).order_by("order", "id")
    if location_id:
        operators = operators.filter(location_q(location_scope(ctx, location_id)))
    operators = list(operators)
    out = roster(ctx.salon, operators, first, days, location_id or None)
    # la malattia la vede solo chi gestisce il personale (hr.py)
    for day in out:
        for cell in day["cells"]:
            if cell["absence"] is not None:
                cell["absence"] = hr.absence_seen_by(ctx, cell["absence"])
            cell["partial_absences"] = [hr.absence_seen_by(ctx, a) for a in cell["partial_absences"]]
    return {"operators": operators, "days": out}


# ---- CRUD operatrici -----------------------------------------------------------


@router.post("/", auth=staff_auth, response=OperatorOut)
def create_operator(request, data: OperatorIn):
    ctx = request.auth
    require_scope(ctx, "team")
    _require_operator_location(ctx, data.location_id)
    operator = save_operator(Operator(), ctx, data.dict())
    log_activity(
        ctx.salon,
        "operator.created",
        f"Nuova operatrice: {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        location=operator.location_id,
        payload={"operator_id": operator.id},
    )
    return _operator_out(operator, ctx)


@router.get("/{int:operator_id}", auth=staff_auth, response=OperatorDetailOut)
def get_operator(request, operator_id: int):
    op = _operator(request.auth, operator_id)
    out = _operator_out(op, request.auth)
    out["shifts"] = list(op.shifts.all())
    out["first_work_day"] = first_work_day(op)
    out.update(visits_ahead(op))
    return out


@router.put("/{int:operator_id}", auth=staff_auth, response=OperatorOut)
def update_operator(request, operator_id: int, data: OperatorPatchIn):
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    payload = data.dict(exclude_unset=True)
    # La lunghezza del ciclo fa parte dei turni (la scheda ora la manda insieme a
    # loro, in PUT /{id}/shifts), e i turni di chi gira fra le sedi li gestisce
    # anche chi ne vede una: segue la loro regola, non quella della scheda.
    if set(payload) - {"cycle_weeks"}:
        _require_operator_within(ctx, operator)
    if "location_id" in payload:
        _require_operator_location(ctx, payload["location_id"])
    # L'accesso passato da una scheda all'altra: la prima si modifica come la seconda.
    moved = None
    if payload.pop("move_user", False) and payload.get("user_id"):
        moved = Operator.objects.filter(salon=ctx.salon, user_id=payload["user_id"]).exclude(pk=operator.pk).first()
        if moved is not None:
            _require_operator_within(ctx, moved)
    operator = save_operator(operator, ctx, payload, free=moved)
    log_activity(
        ctx.salon,
        "operator.updated",
        f"Operatrice aggiornata: {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        location=operator.location_id,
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
    operator = _operator(ctx, operator_id)
    color = (data.color or "").strip()
    require_hex_color(color)
    operator.color = color.upper()
    operator.save(update_fields=["color"])
    log_activity(
        ctx.salon,
        "operator.updated",
        f"Colore in agenda di {operator.first_name} aggiornato",
        actor=ctx.user,
        location=operator.location_id,
        payload={"operator_id": operator.id, "color": operator.color},
    )
    return _operator_out(operator, ctx)


@router.delete("/{int:operator_id}", auth=staff_auth, response=OperatorDeleteOut)
def delete_operator(request, operator_id: int):
    """Elimina l'operatrice. Con appuntamenti o vendite resta in archivio
    (non attiva, storico intatto) e `deleted` è falso; senza, si cancella."""
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    # Archiviarla la toglie anche dalle altre sedi in cui lavora.
    _require_operator_within(ctx, operator)
    operator_id, name = operator.id, f"{operator.first_name} {operator.last_name}"
    deleted = delete_or_archive_operator(operator)
    log_activity(
        ctx.salon,
        "operator.deleted",
        f"Operatrice {'eliminata' if deleted else 'archiviata'}: {name}",
        actor=ctx.user,
        location=operator.location_id,
        payload={"operator_id": operator_id, "deleted": deleted},
    )
    return {"ok": True, "deleted": deleted}


# ---- Turni: sostituzione integrale del pattern ---------------------------------


@router.put("/{int:operator_id}/shifts", auth=staff_auth, response=list[WeeklyShiftOut])
def replace_shifts(request, operator_id: int, data: ShiftsReplaceIn):
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    operator, shifts, left = replace_operator_shifts(
        operator, data.shifts, ctx, cycle_weeks=data.cycle_weeks, force=data.force
    )
    log_activity(
        ctx.salon,
        "operator.shifts_updated",
        f"Turni aggiornati per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        location=operator.location_id,
        payload={"operator_id": operator.id, "shifts_count": len(shifts), "visits_outside": len(left)},
    )
    return list(operator.shifts.all())


# ---- Assenze -----------------------------------------------------------------


@router.get("/{int:operator_id}/absences", auth=staff_auth, response=list[AbsenceOut])
def list_absences(request, operator_id: int):
    """Le assenze dell'operatrice. Una malattia, per chi non ha il permesso
    «team», esce come «other» e senza nota: il motivo di un'assenza per salute
    è un dato sanitario, alle colleghe basta sapere che lei non c'è."""
    ctx = request.auth
    operator = _operator(ctx, operator_id)
    return [hr.absence_seen_by(ctx, a) for a in operator.absences.all()]


@router.post("/{int:operator_id}/absences", auth=staff_auth, response=AbsenceOut)
def create_absence(request, operator_id: int, data: AbsenceIn):
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    validate_absence(data)
    absence = Absence(operator=operator, **data.dict(exclude={"force"}))
    left = day_rules.confirm_absence(operator, absence, force=data.force, location_ids=allowed_location_ids(ctx))
    absence.save()
    log_activity(
        ctx.salon,
        "operator.absence_created",
        f"Assenza registrata per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        location=operator.location_id,
        payload={"operator_id": operator.id, "absence_id": absence.id, "visits_outside": len(left)},
    )
    return absence


@router.put("/{int:operator_id}/absences/{int:absence_id}", auth=staff_auth, response=AbsenceOut)
def update_absence(request, operator_id: int, absence_id: int, data: AbsenceIn):
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    absence = absence_or_404(operator, absence_id)
    validate_absence(data)
    before = copy(absence)
    for name, value in data.dict(exclude={"force"}).items():
        setattr(absence, name, value)
    left = day_rules.confirm_absence(
        operator, absence, before=before, force=data.force, location_ids=allowed_location_ids(ctx)
    )
    absence.save()
    log_activity(
        ctx.salon,
        "operator.absence_updated",
        f"Assenza aggiornata per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        location=operator.location_id,
        payload={"operator_id": operator.id, "absence_id": absence.id, "visits_outside": len(left)},
    )
    return absence


@router.delete("/{int:operator_id}/absences/{int:absence_id}", auth=staff_auth, response=OkOut)
def delete_absence(request, operator_id: int, absence_id: int):
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    absence = absence_or_404(operator, absence_id)
    absence.delete()
    log_activity(
        ctx.salon,
        "operator.absence_deleted",
        f"Assenza eliminata per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        location=operator.location_id,
        payload={"operator_id": operator.id},
    )
    return OkOut()


@router.post("/{int:operator_id}/absences/{int:absence_id}/recount", auth=staff_auth, response=OkOut)
def recount_absence(request, operator_id: int, absence_id: int):
    """Conta l'assenza col turno di adesso (`with_shifts_now` in `hr-summary`).

    Quando i turni o gli orari del centro cambiano, i giorni di assenza già
    passati restano contati col turno di allora. Se quello di allora era
    sbagliato, o è stato aggiornato tardi, qui si passa a quello di adesso."""
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    hr.recount(absence_or_404(operator, absence_id))
    log_activity(
        ctx.salon,
        "operator.absence_updated",
        f"Assenza ricontata coi turni di oggi per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        location=operator.location_id,
        payload={"operator_id": operator.id, "absence_id": absence_id},
    )
    return OkOut()


# ---- Performance e clienti serviti ---------------------------------------------


@router.get("/{int:operator_id}/performance", auth=staff_auth, response=list[PerformanceOut])
def get_performance(request, operator_id: int, months: int = 6, location_id: int = None):
    """Serie mensile: incassi (null senza il permesso vendite), vendite, servizi
    svolti (`services_count`: righe di visita chiuse fatte da lei, senza gli
    aggiuntivi come la nail art), clienti servite (`clients_count`, ognuna una
    volta al mese) e occupazione (minuti prenotati / minuti di turno, la regola di Analisi).
    `location_id` (403 se non è fra le sedi di chi chiama): incassi, vendite,
    servizi, clienti e occupazione solo di quella sede (e quelli senza sede); per chi
    gira fra le sedi, al denominatore dell'occupazione i suoi turni di quella
    sede, come Analisi per sede. Senza, chi vede solo alcune sedi conta le sue."""
    ctx = request.auth
    operator = _operator(ctx, operator_id)
    scope = location_scope(ctx, location_id)
    series = performance_series(operator, months=months, location_ids=scope)
    occupancy = {
        row["month"]: row
        for row in occupancy_series(_hr_operator(ctx, operator_id), months=months, location_ids=scope)
    }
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
    """Le clienti che l'operatrice ha servito, dall'ultima venuta: visite (i giorni),
    ultima visita e quanto hanno speso con lei (null, con `cash_hidden`, senza il
    permesso vendite). Chi vede solo alcune sedi: visite e speso di quelle e
    quelli senza sede."""
    ctx = request.auth
    operator = _operator(ctx, operator_id)
    rows = served_clients(operator, q=q, location_ids=allowed_location_ids(ctx))
    if not _sees_cash(ctx):
        # Spesa, visite e ultima visita: gli stessi dati che la scheda cliente
        # nasconde a chi non ha il permesso vendite (`stats_hidden`), che qui
        # passavano comunque (09-01, C6).
        for row in rows:
            row.update(visits=None, last_visit=None, total_spent=None, cash_hidden=True)
    return rows


# ---- Orario di un giorno (dall'agenda) ---------------------------------------------


def _day_out(ctx, operator_id: int, day: date_cls, location_id=None) -> dict:
    # Le visite fuori orario delle sedi di chi chiama (e senza sede): quelle di
    # un'altra sede, col nome della cliente, non sono sue (`day_schedule`).
    out = day_rules.day_schedule(
        _hr_operator(ctx, operator_id), day, location_id or None, location_ids=allowed_location_ids(ctx)
    )
    if out["absence"] is not None:
        out["absence"] = hr.absence_seen_by(ctx, out["absence"])
    out["partial_absences"] = [hr.absence_seen_by(ctx, a) for a in out["partial_absences"]]
    return out


def _view_location(ctx, location_id):
    """La sede della vista (`location_id` facoltativo): 403 se chi chiama non la vede."""
    if location_id:
        location_scope(ctx, location_id)
    return location_id or None


@router.get("/{int:operator_id}/days/{day}", auth=staff_auth, response=DayScheduleOut)
def get_day(request, operator_id: int, day: str, location_id: int = None):
    """Cosa vale per l'operatrice in quel giorno: il pattern, l'orario del
    giorno se è stato cambiato, le finestre vere (quelle dell'agenda), le
    assenze e le visite da fare che restano fuori turno. Con `location_id` (la
    sede dell'agenda) pattern, finestre e orari del centro sono quelli di
    quella sede. Chi vede solo alcune sedi trova fra le visite fuori turno solo
    quelle delle sue sedi e quelle senza sede. Permesso «team», come i turni."""
    ctx = request.auth
    require_scope(ctx, "team")
    return _day_out(ctx, operator_id, _parse_date(day), _view_location(ctx, location_id))


@router.put("/{int:operator_id}/days/{day}", auth=staff_auth, response=DayScheduleOut)
def set_day(request, operator_id: int, day: str, data: ShiftOverrideIn, location_id: int = None):
    """Cambia l'orario di QUEL giorno soltanto (il pattern resta com'è):
    `windows` vuoto = riposo. Con visite ancora da fare fuori dal nuovo orario
    risponde 409 e non salva; con `force: true` salva e le visite restano dove
    sono, da spostare a mano. `location_id` nel corpo: la sede in cui vale
    (vedi `ShiftOverrideIn`); `location_id` fra i parametri: la sede della
    vista, per la risposta come in GET. Permesso «team»."""
    ctx = request.auth
    require_scope(ctx, "team")
    on = _parse_date(day)
    view = _view_location(ctx, location_id)
    operator = _operator(ctx, operator_id)
    kwargs = {}
    if "location_id" in data.model_fields_set:
        kwargs["location"] = day_rules.override_location(ctx, operator, data.location_id)
    day_rules.require_day_within(ctx, operator, on)
    override, outside = day_rules.set_day_override(
        operator, on, data.windows, data.note.strip(), force=data.force,
        location_ids=allowed_location_ids(ctx), **kwargs
    )
    name = f"{operator.first_name} {operator.last_name}"
    log_activity(
        ctx.salon,
        "operator.shift_override_set",
        f"Orario del {on.strftime('%d/%m/%Y')} cambiato per {name}"
        + (" (riposo)" if override.is_rest else ""),
        actor=ctx.user,
        location=override.location_id or operator.location_id,
        payload={"operator_id": operator.id, "date": on.isoformat(), "rest": override.is_rest,
                 "visits_outside": len(outside), "location_id": override.location_id},
    )
    return _day_out(ctx, operator_id, on, view)


@router.delete("/{int:operator_id}/days/{day}", auth=staff_auth, response=DayScheduleOut)
def clear_day(request, operator_id: int, day: str, location_id: int = None):
    """Ripristina il turno del pattern per quel giorno (toglie l'orario del
    giorno). Le visite fuori dal turno ripristinato, se ce ne sono, si leggono
    in `outside_visits`. `location_id`: la sede della vista, come in GET.
    Permesso «team»."""
    ctx = request.auth
    require_scope(ctx, "team")
    on = _parse_date(day)
    view = _view_location(ctx, location_id)
    operator = _operator(ctx, operator_id)
    day_rules.require_day_within(ctx, operator, on)
    if day_rules.clear_day_override(operator, on):
        log_activity(
            ctx.salon,
            "operator.shift_override_deleted",
            f"Ripristinato il turno del {on.strftime('%d/%m/%Y')} per {operator.first_name} {operator.last_name}",
            actor=ctx.user,
            location=operator.location_id,
            payload={"operator_id": operator.id, "date": on.isoformat()},
        )
    return _day_out(ctx, operator_id, on, view)


@router.post("/{int:operator_id}/days/{day}/absence", auth=staff_auth, response=DayScheduleOut)
def mark_day_absence(request, operator_id: int, day: str, data: DayAbsenceIn, location_id: int = None):
    """Assente tutto quel giorno (ferie, permesso, malattia, formazione, altro):
    un'assenza come quelle della scheda Staff. Con visite ancora da fare quel
    giorno risponde 409; con `force: true` la segna e le visite restano da
    spostare. `location_id`: la sede della vista, come in GET. Permesso «team»."""
    ctx = request.auth
    require_scope(ctx, "team")
    on = _parse_date(day)
    view = _view_location(ctx, location_id)
    operator = _operator(ctx, operator_id)
    absence, _outside = day_rules.mark_day_absent(
        operator, on, data.type, data.note.strip(), force=data.force, location_ids=allowed_location_ids(ctx)
    )
    log_activity(
        ctx.salon,
        "operator.absence_created",
        f"Assenza registrata per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        location=operator.location_id,
        payload={"operator_id": operator.id, "absence_id": absence.id},
    )
    return _day_out(ctx, operator_id, on, view)


# ---- Area HR: riepilogo dell'anno, monte ferie e permessi, contratti -------------
# Dati del personale: li legge e li scrive solo chi vede il costo orario (il
# titolare o chi ha il permesso «team», `hr.sees_hr`).


@router.get("/{int:operator_id}/hr-summary", auth=staff_auth, response=HrSummaryOut)
def get_hr_summary(request, operator_id: int, year: int = None):
    """Ferie godute e residue, ore di permesso, malattia e formazione
    dell'anno (di default quello in corso), con lo storico delle assenze.
    Senza monte impostato i residui sono null. Permesso «team»."""
    ctx = request.auth
    require_scope(ctx, "team")
    year = year or timezone.localdate().year
    return hr.hr_summary(_hr_operator(ctx, operator_id), year)


@router.put("/{int:operator_id}/leave-allowance/{int:year}", auth=staff_auth, response=LeaveAllowanceOut)
def set_leave_allowance(request, operator_id: int, year: int, data: LeaveAllowanceIn):
    """Il monte di ferie (giorni) e permessi (ore) dall'anno `year`; vale anche
    per gli anni dopo finché non se ne imposta un altro. null o 0 = non
    gestito. Permesso «team»."""
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    row = hr.save_allowance(operator, year, data.vacation_days, data.permit_hours)
    log_activity(
        ctx.salon,
        "hr.leave_allowance_updated",
        f"Monte ferie e permessi {row.year} aggiornato per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        location=operator.location_id,
        payload={"operator_id": operator.id, "year": row.year},
    )
    return {"year": row.year, "inherited": False, "vacation_days": row.vacation_days, "permit_hours": row.permit_hours}


@router.get("/{int:operator_id}/contracts", auth=staff_auth, response=list[ContractOut])
def list_contracts(request, operator_id: int):
    """Lo storico dei contratti, dal più recente. Permesso «team»."""
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    return [hr.contract_out(c) for c in operator.contracts.all()]


def _log_contract(ctx, operator, contract, what: str, kind: str):
    # Nel registro va solo che cosa è successo, mai la retribuzione: il
    # registro lo legge anche chi ha il solo permesso «registro attività».
    log_activity(
        ctx.salon,
        f"hr.contract_{kind}",
        f"{what} per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        location=operator.location_id,
        payload={"operator_id": operator.id, "contract_id": contract.id},
    )


@router.post("/{int:operator_id}/contracts", auth=staff_auth, response=ContractOut)
def create_contract(request, operator_id: int, data: ContractIn):
    """Registra un contratto dell'operatrice (tipo, date, ore, livello, CCNL, lordo).
    Permesso «team»; 404 se l'operatrice non è del salone."""
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    contract = hr.save_contract(OperatorContract(operator=operator), data.dict())
    _log_contract(ctx, operator, contract, "Contratto registrato", "created")
    return hr.contract_out(contract)


@router.put("/{int:operator_id}/contracts/{int:contract_id}", auth=staff_auth, response=ContractOut)
def update_contract(request, operator_id: int, contract_id: int, data: ContractPatchIn):
    """Si applicano solo i campi presenti nel corpo (`end_date` e gli importi
    accettano null)."""
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    contract = hr.contract_or_404(operator, contract_id)
    payload = data.dict(exclude_unset=True)
    for name in ("kind", "start_date"):
        if name in payload and payload[name] is None:
            raise HttpError(400, f"Campo obbligatorio: {name}")
    contract = hr.save_contract(contract, payload)
    _log_contract(ctx, operator, contract, "Contratto aggiornato", "updated")
    return hr.contract_out(contract)


@router.delete("/{int:operator_id}/contracts/{int:contract_id}", auth=staff_auth, response=OkOut)
def delete_contract(request, operator_id: int, contract_id: int):
    """Elimina il contratto e cancella il suo documento dal disco (non si recupera).
    Permesso «team»; 404 se il contratto non è di questa operatrice."""
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    contract = hr.contract_or_404(operator, contract_id)
    log_id = contract.id
    hr.delete_contract(contract)
    log_activity(
        ctx.salon,
        "hr.contract_deleted",
        f"Contratto eliminato per {operator.first_name} {operator.last_name}",
        actor=ctx.user,
        location=operator.location_id,
        payload={"operator_id": operator.id, "contract_id": log_id},
    )
    return OkOut()


@router.post("/{int:operator_id}/contracts/{int:contract_id}/document", auth=staff_auth, response=ContractOut)
def upload_contract_document(request, operator_id: int, contract_id: int, file: UploadedFile = File(...)):
    """Il documento del contratto (PDF, Word o foto), sostituisce quello di
    prima. Si scarica solo dall'URL firmato della risposta. Permesso «team»."""
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    contract = hr.attach_contract_document(hr.contract_or_404(operator, contract_id), file)
    _log_contract(ctx, operator, contract, "Documento del contratto caricato", "document")
    return hr.contract_out(contract)


@router.delete("/{int:operator_id}/contracts/{int:contract_id}/document", auth=staff_auth, response=ContractOut)
def delete_contract_document(request, operator_id: int, contract_id: int):
    """Toglie il documento del contratto e lo cancella dal disco (non si recupera); il
    contratto resta. Permesso «team»; 404 se il contratto non è di questa operatrice."""
    ctx = request.auth
    require_scope(ctx, "team")
    operator = _operator(ctx, operator_id)
    contract = hr.remove_contract_document(hr.contract_or_404(operator, contract_id))
    _log_contract(ctx, operator, contract, "Documento del contratto tolto", "document")
    return hr.contract_out(contract)


# ---- Endpoint pubblico (web app cliente, no auth) -------------------------------


@router.get("/public/operators", response=list[PublicOperatorOut])
def public_operators(request, salon: str, location_id: int = None):
    """Operatrici prenotabili dall'app, per la scelta dello stilista.

    Solo quelle della sede su cui l'app cerca e prenota (`location_id`, la sede
    scelta dalla cliente; senza, la predefinita) e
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
    from apps.agenda.services.availability import booking_location  # lazy

    # La stessa sede che userà la ricerca degli orari (`booking_location`).
    location = booking_location(s, location_id)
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
