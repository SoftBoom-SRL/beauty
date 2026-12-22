"""Viste dell'agenda per lo staff: giorno, settimana, mese e la lista «da richiamare»."""

import datetime as dt
from collections import Counter, defaultdict
from decimal import Decimal

from django.utils import timezone
from ninja import Router
from ninja.errors import HttpError

from common.auth import staff_auth
from common.days import in_days
from common.permissions import (
    can_see_location,
    location_q,
    location_scope,
    require_scope,
)

from ..models import Appointment, Pause
from ..presenters import (
    _appointment_out,
    _codes_hidden,
    _fmt_min,
    _gifts_out,
    _pause_out,
    first_visit_index,
    gift_index,
    is_new_client,
)
from ..schemas import AppointmentOut, DayMoneyOut
from ..services import deposit_holds
from ..services.occupancy import _operators_qs, busy_elsewhere
from .params import _parse_day

router = Router()


def _visible_appointments(salon, location_ids, first_day, last_day=None):
    """Le visite non annullate fra quei giorni compresi, con la cliente, in ordine d'inizio.

    Fuori anche le visite incassate tolte dall'agenda (`remove_from_agenda`).

    Con `location_ids` (le sedi della vista, vedi `location_scope`), come per le
    operatrici: le sedi richieste più gli appuntamenti senza sede (prenotazioni
    dall'app o importate), che altrimenti sparirebbero. None = tutte. Ogni
    vista aggiunge i suoi prefetch.
    """
    appointments = (
        Appointment.objects.filter(
            in_days("start", first_day, last_day), salon=salon, removed_from_agenda_at__isnull=True
        )
        .exclude(status=Appointment.Status.CANCELLED)
        .select_related("client")
        .order_by("start")
    )
    if location_ids is not None:
        appointments = appointments.filter(location_q(location_ids))
    return appointments


def _in_scope(operator, location_ids) -> bool:
    """L'operatrice lavora in una delle sedi della vista (o non ha sede)."""
    return location_ids is None or operator.location_id is None or operator.location_id in location_ids


def _view_location(location_ids):
    """La sede della vista quando è una sola (None con più sedi o senza filtro).

    Con una sede i turni sono quelli di quella sede (`shift_windows`): Anna,
    che il lunedì è al Centro, nell'agenda di Mare il lunedì non è in turno.
    """
    if location_ids is not None and len(location_ids) == 1:
        return next(iter(location_ids))
    return None


def _windows_at(shift_windows, operator, day, location_id):
    """`shift_windows` con la sede della vista, se c'è (senza, la chiamata di sempre)."""
    if location_id is None:
        return shift_windows(operator, day)
    return shift_windows(operator, day, location_id)


def _elsewhere_out(ctx, spans) -> list[dict]:
    """Gli impegni di un'operatrice in altre sedi (`busy_elsewhere`), per la griglia.

    Il nome della sede solo a chi la vede: chi è limitato a Mare legge che
    Giulia è impegnata altrove, non dove.
    """
    return [
        {
            "start": _fmt_min(start),
            "end": _fmt_min(end),
            "location": location.name if can_see_location(ctx, location.id) else None,
        }
        for start, end, location in spans
    ]


def _by_local_day(appointments) -> dict:
    """{giorno: [visite]}, col giorno del salone (non quello UTC)."""
    by_day = defaultdict(list)
    for appointment in appointments:
        by_day[timezone.localtime(appointment.start).date()].append(appointment)
    return by_day


@router.get("/day", auth=staff_auth)
def agenda_day(request, date: str, location_id: int = None):
    """Agenda del giorno: per ogni operatrice attiva turno, appuntamenti e pause.

    `location_id` filtra la sede (con le operatrici e le visite senza sede);
    senza, chi vede solo alcune sedi vede quelle. Una sede che non è fra le sue
    è un 403. Con una sede sola i turni (`windows`) sono quelli di quella sede:
    i turni legati a un'altra sede non contano, e valgono i suoi orari.

    `elsewhere`: quando l'operatrice è impegnata in una sede che la vista non
    mostra, `[{start, end, location}]` in HH:MM, senza dire con chi;
    `location` è il nome della sede, null per chi non la vede."""
    ctx = request.auth
    require_scope(ctx, "agenda")
    day = _parse_day(date)
    scope = location_scope(ctx, location_id)
    here = _view_location(scope)
    deposit_holds.process_deposit_holds(ctx.salon)

    from apps.staff.models import Operator  # lazy
    from apps.staff.services import out_of_team, shift_windows  # lazy

    # Le operatrici su cui cercano disponibilità e conferma (attive, della sede o
    # senza sede), con turni, assenze e settings del salone già letti:
    # `shift_windows` li legge per ogni operatrice, e senza il prefetch la vista
    # giorno faceva tre query per colonna invece di tre in tutto.
    operators = _operators_qs(ctx.salon).filter(location_q(scope))

    appointments = _visible_appointments(ctx.salon, scope, day).prefetch_related(
        # la cabina di ogni voce nella sede della visita (presenters._cabin_name)
        "items__service__cabin", "items__service__location_overrides__cabin", "items__operator"
    )
    pauses = (
        Pause.objects.filter(in_days("start", day), salon=ctx.salon)
        .select_related("operator")
        .order_by("start")
    )

    appointments = list(appointments)
    gifts = gift_index(ctx.salon, [a.client_id for a in appointments])
    first_days = first_visit_index(ctx.salon, [a.client_id for a in appointments])
    appointments_by_operator = defaultdict(list)
    for appointment in appointments:
        appointments_by_operator[appointment.operator_id].append(appointment)
    pauses = list(pauses)
    pauses_by_operator = defaultdict(list)
    for pause in pauses:
        pauses_by_operator[pause.operator_id].append(pause)

    # Un'operatrice disattivata non compare più in elenco, ma i suoi appuntamenti
    # di oggi restano: senza questa riga le clienti si presentano a un orario che
    # in agenda non esiste. La colonna viene mostrata con `inactive: true` finché
    # ha qualcosa dentro, così si possono riassegnare.
    # «Qualcosa dentro» vuol dire anche un servizio SECONDARIO di una visita:
    # ogni visita sta nella riga della principale, ma la griglia disegna ogni
    # servizio nella colonna di chi lo esegue. Il colore di Laura (disattivata,
    # o di un'altra sede col filtro) dentro la visita di Giulia non aveva una
    # colonna e spariva dalla giornata.
    # Una pausa invece apre una colonna solo se è di un'operatrice della sede
    # richiesta (o senza sede): col filtro «Centro», la pausa di Lia della sede
    # Nord ne apriva la colonna, con le sue finestre libere in cui trascinare.
    operators = list(operators)
    known = {o.id for o in operators}
    wanted = set(appointments_by_operator)
    wanted.update(item.operator_id for a in appointments for item in a.items.all())
    wanted.update(pause.operator_id for pause in pauses if _in_scope(pause.operator, scope))
    orphan_ids = {op_id for op_id in wanted if op_id and op_id not in known}
    if orphan_ids:
        orphans = list(
            Operator.objects.filter(salon=ctx.salon, id__in=orphan_ids)
            .select_related("salon__settings")
            .prefetch_related("shifts", "absences", "shift_overrides")
            .order_by("order", "id")
        )
        operators = operators + orphans
    elsewhere = busy_elsewhere(ctx.salon, day, day, scope, {o.id for o in operators})

    return [
        {
            "operator": {
                "id": operator.id,
                "name": operator.full_name,
                "color": operator.color,
                "role_title": operator.role_title,
                "inactive": not operator.active,
            },
            "windows": [
                [_fmt_min(start), _fmt_min(end)]
                for start, end in _windows_at(shift_windows, operator, day, here)
            ],
            # «before»/«after»: quel giorno non è (ancora, più) nel team
            "out_of_team": out_of_team(operator, day),
            "appointments": [
                _appointment_out(a, gifts, ctx, first_days)
                for a in appointments_by_operator.get(operator.id, [])
            ],
            "pauses": [_pause_out(p) for p in pauses_by_operator.get(operator.id, [])],
            "elsewhere": _elsewhere_out(ctx, elsewhere.get((day, operator.id), ())),
        }
        for operator in operators
    ]


@router.get("/week", auth=staff_auth)
def agenda_week(request, start: str, location_id: int = None):
    """Vista settimanale: per ogni giorno conteggi, turni e appuntamenti compatti.

    `location_id` filtra come nella vista giorno: senza, cambiare sede dalla
    barra in alto non cambiava nulla in settimana e i conteggi mescolavano le
    sedi. Anche i turni sono quelli della sede, come nella vista giorno.

    `shifts`: per ogni operatrice le finestre di turno del giorno (HH:MM,
    già tagliate sugli orari del centro, come in vista giorno) e il tipo di
    assenza se quel giorno è assente. Senza, la settimana tratteggiava solo
    gli orari del centro: non si vedeva chi lavorava, e si trascinava una
    cliente sul giorno di riposo di un'operatrice senza accorgersene.
    `shifts[].elsewhere`: i suoi impegni in altre sedi, come nella vista giorno.

    `extra_operators`: chi quel giorno ha un servizio ma non è fra le
    operatrici attive della sede (disattivata, o di un'altra sede), con nome
    e `inactive`. La dashboard elenca solo le attive, e la colonna di una
    disattivata in settimana si chiamava «Non più in team» invece che col
    suo nome, come in vista giorno.
    """
    ctx = request.auth
    require_scope(ctx, "agenda")
    first_day = _parse_day(start)
    scope = location_scope(ctx, location_id)
    here = _view_location(scope)
    deposit_holds.process_deposit_holds(ctx.salon)
    days = [first_day + dt.timedelta(days=offset) for offset in range(7)]

    from apps.staff.hr import absence_type_seen_by  # lazy
    from apps.staff.models import Operator  # lazy
    from apps.staff.services import today_status  # lazy

    appointments = list(
        _visible_appointments(ctx.salon, scope, days[0], days[-1]).prefetch_related("items__service")
    )
    gifts = gift_index(ctx.salon, [a.client_id for a in appointments])
    first_days = first_visit_index(ctx.salon, [a.client_id for a in appointments])
    hide_codes = _codes_hidden(ctx)
    by_day = _by_local_day(appointments)

    # Le operatrici della sede, con turni, assenze e orari del centro già letti
    # (vedi agenda_day), più chi ha comunque un servizio in settimana (di
    # un'altra sede, disattivata): la settimana dà una colonna anche a loro.
    operators = list(_operators_qs(ctx.salon).filter(location_q(scope)))
    known = {operator.id for operator in operators}
    wanted = {a.operator_id for a in appointments}
    wanted.update(item.operator_id for a in appointments for item in a.items.all())
    orphan_ids = {op_id for op_id in wanted if op_id and op_id not in known}
    orphans = []
    if orphan_ids:
        orphans = list(
            Operator.objects.filter(salon=ctx.salon, id__in=orphan_ids)
            .select_related("salon__settings")
            .prefetch_related("shifts", "absences", "shift_overrides")
            .order_by("order", "id")
        )
        operators += orphans

    elsewhere = busy_elsewhere(ctx.salon, days[0], days[-1], scope, {o.id for o in operators})

    def day_extra_operators(day_appointments):
        ids = {a.operator_id for a in day_appointments}
        ids.update(item.operator_id for a in day_appointments for item in a.items.all())
        return [
            {
                "id": operator.id,
                "first_name": operator.first_name,
                "last_name": operator.last_name,
                "inactive": not operator.active,
            }
            for operator in orphans
            if operator.id in ids
        ]

    def day_shifts(day):
        shifts = []
        for operator in operators:
            status = today_status(operator, day) if here is None else today_status(operator, day, here)
            shifts.append(
                {
                    "operator_id": operator.id,
                    "windows": [[_fmt_min(s), _fmt_min(e)] for s, e in status["windows"]],
                    # la malattia la vede solo chi gestisce il personale
                    "absence": absence_type_seen_by(ctx, status["absence_type"]),
                    # fuori dal rapporto di lavoro («before»/«after»): la colonna
                    # dice «Non ancora in team» invece di «Riposo»
                    "out_of_team": status["out_of_team"],
                    "elsewhere": _elsewhere_out(ctx, elsewhere.get((day, operator.id), ())),
                }
            )
        return shifts

    result = []
    for day in days:
        day_appointments = by_day.get(day, [])
        result.append(
            {
                "date": day.isoformat(),
                "count": len(day_appointments),
                "by_status": dict(Counter(a.status for a in day_appointments)),
                "shifts": day_shifts(day),
                "extra_operators": day_extra_operators(day_appointments),
                "appointments": [
                    {
                        "id": a.id,
                        "start": a.start,
                        "client_name": a.client.full_name,
                        "client_phone": a.client.phone,
                        # la «permanenza» (stessi giorno e cliente, uno dopo
                        # l'altro) si riconosce in settimana dall'id
                        "client_id": a.client_id,
                        "operator_id": a.operator_id,
                        # trascinandola a chi lavora in un'altra sede lo si dice
                        "location_id": a.location_id,
                        "status": a.status,
                        "duration_min": a.total_duration_min,
                        "total_price": a.total_price,
                        "forced": a.forced,
                        "deposit_status": a.deposit_status,
                        # Il bordo inferiore di un blocco cambia la durata
                        # anche in settimana: con `updated_at` il PUT scrive
                        # solo se la visita non è cambiata altrove (412),
                        # come in vista giorno.
                        "updated_at": a.updated_at,
                        # L'anteprima al passaggio del mouse è la stessa della
                        # vista giorno: senza la nota il riquadro di avviso
                        # («allergia alla tinta») spariva in settimana.
                        "note": a.note,
                        # I segni della vista giorno: nota della cliente,
                        # cliente nuova, lista nera.
                        "client_note": a.client_note,
                        "client_is_new": is_new_client(a, first_days),
                        "client_blacklisted": bool(a.client.blacklisted_at),
                        "gifts": _gifts_out(a, gifts, hide_codes),
                        "items": [
                            {
                                # `service_id` serve al COLORE: in settimana ogni
                                # servizio è disegnato nella tinta della sua
                                # categoria, e senza l'id la dashboard non può
                                # risalire al listino — ripiegava sul colore
                                # dell'operatrice e i trattamenti diventavano
                                # tutti uguali.
                                "service_id": it.service_id,
                                # `id` e `order`: in settimana una visita con più
                                # operatrici si disegna a pezzi, uno per colonna,
                                # e il pezzo trascinato si stacca (split con
                                # `item_ids`) come in vista giorno.
                                "id": it.id,
                                "order": it.order,
                                "operator_id": it.operator_id,
                                "duration_min": it.duration_min,
                                "soak_min": it.soak_min,
                                # Il nome del servizio serve all'anteprima al
                                # passaggio del mouse e a far vedere che la visita
                                # è composta da più servizi.
                                "service_name": it.service.name_it,
                                "operator_requested": it.operator_requested,
                            }
                            for it in a.items.all()
                        ],
                    }
                    for a in day_appointments
                ],
            }
        )
    return result


@router.get("/day-money", auth=staff_auth, response=DayMoneyOut)
def agenda_day_money(request, date: str, location_id: int = None):
    """I soldi del giorno, per la scheda sulla testata in vista settimana:
    valore atteso, già fatto, entrato in cassa e ancora da incassare. Totali di
    giornata, come il riepilogo di cassa dell'agenda: basta il permesso
    «agenda». `location_id` (facoltativo, 403 se non è fra le sedi di chi
    chiama): le visite di quella sede e senza sede, e la cassa di quella sede e
    delle vendite senza sede, come `/api/sales/today-summary`; senza, tutto il
    salone o le sedi di chi ne vede solo alcune."""
    from apps.sales.reports import day_money  # lazy: sales dipende da agenda

    ctx = request.auth
    require_scope(ctx, "agenda")
    # Visite e cassa seguono la sede della vista. La cassa restava quella di
    # tutto il salone: nell'agenda di Sud la testata della settimana diceva
    # 154 € entrati e il riepilogo di destra, dello stesso giorno, 54 €. Con
    # una sede sola non cambia niente: le vendite sono di quella o senza sede.
    scope = location_scope(ctx, location_id)
    return day_money(ctx.salon, _parse_day(date), scope, cash_location_ids=scope)


@router.get("/range", auth=staff_auth)
def agenda_range(request, start: str, end: str, location_id: int = None):
    """Riepilogo per intervallo di giorni (vista mese): per ogni giorno capacità
    (minuti di turno, nella sede della vista se è una sola), minuti prenotati,
    incasso atteso, stato per operatrice e appuntamenti compatti. Massimo 42
    giorni (6 settimane)."""
    ctx = request.auth
    require_scope(ctx, "agenda")
    first_day, last_day = _parse_day(start), _parse_day(end)
    # Estremi inclusi: la differenza fra i due giorni è uno in meno dei giorni
    # restituiti, e il tetto lasciava passare 43 giorni invece di 42.
    if last_day < first_day or (last_day - first_day).days + 1 > 42:
        raise HttpError(400, "Intervallo non valido (massimo 42 giorni)")
    scope = location_scope(ctx, location_id)
    here = _view_location(scope)
    deposit_holds.process_deposit_holds(ctx.salon)

    from apps.staff.models import Operator  # lazy
    from apps.staff.services import shift_windows  # lazy

    operators = list(
        Operator.objects.filter(salon=ctx.salon, active=True)
        .select_related("salon", "salon__settings")
        .prefetch_related("shifts", "absences", "shift_overrides")
        .order_by("order", "id")
    )
    operators = [o for o in operators if _in_scope(o, scope)]
    appointments = list(
        _visible_appointments(ctx.salon, scope, first_day, last_day).prefetch_related("items__service")
    )
    gifts = gift_index(ctx.salon, [a.client_id for a in appointments])
    hide_codes = _codes_hidden(ctx)
    by_day = _by_local_day(appointments)

    result = []
    day = first_day
    while day <= last_day:
        day_appointments = by_day.get(day, [])
        per_operator = {
            o.id: {
                "operator_id": o.id,
                "capacity_min": sum(e - s for s, e in _windows_at(shift_windows, o, day, here)),
                "booked_min": 0,
            }
            for o in operators
        }
        revenue = Decimal("0")
        for a in day_appointments:
            if a.status == Appointment.Status.NO_SHOW:
                continue
            revenue += Decimal(a.total_price or 0)
            for item in a.items.all():
                if item.operator_id in per_operator:
                    per_operator[item.operator_id]["booked_min"] += item.duration_min
        result.append(
            {
                "date": day.isoformat(),
                "count": len(day_appointments),
                "by_status": dict(Counter(a.status for a in day_appointments)),
                "capacity_min": sum(o["capacity_min"] for o in per_operator.values()),
                "booked_min": sum(o["booked_min"] for o in per_operator.values()),
                "revenue": revenue,
                "operators": list(per_operator.values()),
                "appointments": [
                    {
                        "id": a.id,
                        "start": a.start,
                        "client_name": a.client.full_name,
                        "operator_id": a.operator_id,
                        "status": a.status,
                        "duration_min": a.total_duration_min,
                        "total_price": a.total_price,
                        "forced": a.forced,
                        "deposit_status": a.deposit_status,
                        "gifts": _gifts_out(a, gifts, hide_codes),
                        "services": [it.service.name_it for it in a.items.all()],
                    }
                    for a in day_appointments
                ],
            }
        )
        day += dt.timedelta(days=1)
    return result


@router.get("/released", auth=staff_auth, response=list[AppointmentOut])
def list_released(request, days: int = 30):
    """Appuntamenti liberati automaticamente per caparra non pagata: la lista «da richiamare».

    Non ci sono quelli già ripristinati o segnati «fatto» (`called-back`), né le
    clienti che dopo il rilascio hanno prenotato un'altra visita.

    Come ogni altra vista dell'agenda richiede il permesso «agenda»: era l'unica
    rotta senza, e un ruolo «Magazzino» ci leggeva nomi e telefoni delle
    clienti (e faceva girare le scadenze delle caparre, che scrivono).
    """
    ctx = request.auth
    require_scope(ctx, "agenda")
    deposit_holds.process_deposit_holds(ctx.salon)
    released = [
        appointment
        for appointment in deposit_holds.released_appointments(ctx.salon, days=max(1, min(days, 90)))
        if can_see_location(ctx, appointment.location_id)
    ]
    gifts = gift_index(ctx.salon, [a.client_id for a in released])
    first_days = first_visit_index(ctx.salon, [a.client_id for a in released])
    return [_appointment_out(a, gifts, ctx, first_days) for a in released]
