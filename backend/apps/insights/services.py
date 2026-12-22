"""KPI e analisi per il titolare del salone.

apps.insights non ha modelli propri: aggrega dati di agenda, sales, clients,
catalog e staff. Ogni funzione qui dentro DEVE degradare a 0 (o lista vuota)
quando i dati mancano — mai sollevare eccezioni per un dataset vuoto.

Sedi: ogni funzione accetta `location_ids` (None = tutte, cioè i numeri di
sempre). Con un insieme di sedi vale la regola dell'agenda
(`common.permissions.location_q`): i dati di quelle sedi più quelli senza
sede (vendite al banco di prima, visite importate), che altrimenti non
comparirebbero da nessuna parte. Con None nessun filtro: le query sono quelle
di prima, una per una.

Import cross-app: i modelli sono importati a livello di modulo (a runtime le
altre app esisteranno, vedi SPEC.md §0). `staff.services.shift_windows` viene
invece importato dentro la funzione che lo usa, a ogni chiamata: così chi lo
sostituisce in apps.staff.services (i test dell'agenda lo fanno) lo sostituisce
anche qui. Un ciclo di import da evitare non c'è più.
"""

from datetime import date as date_cls
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, DateField, F, OuterRef, Q, Subquery, Sum
from django.db.models.functions import TruncDate, TruncMonth, TruncWeek
from django.utils import timezone
from ninja.errors import HttpError

from apps.agenda.models import Appointment, AppointmentService
from apps.catalog.models import ServiceCategory
from apps.clients.models import Client, ClientCategory
from apps.sales.models import DepositRefund, Sale, SaleLine
from apps.staff.models import Operator
from common.intervals import merge_intervals
from common.money import CENT
from common.permissions import location_q

from .periods import GRANULARITIES, dates_in_range, resolve_range

ZERO = Decimal("0.00")

# Stati "prenotati" ai fini dell'occupazione e stati terminali usati dai KPI.
# Check-in e trattamento in corso occupano la poltrona esattamente come un
# confermato: escluderli faceva scendere l'occupazione al momento dell'arrivo.
_OCCUPIED_STATUSES = (
    Appointment.Status.CONFIRMED,
    Appointment.Status.CHECKED_IN,
    Appointment.Status.IN_PROGRESS,
    Appointment.Status.CLOSED,
)
_CLOSED = Appointment.Status.CLOSED
_NO_SHOW = Appointment.Status.NO_SHOW
_CANCELLED = Appointment.Status.CANCELLED




# ---------------------------------------------------------------------------
# Helper numerici — degradano sempre a 0, mai eccezioni
# ---------------------------------------------------------------------------


def _safe_div(numerator, denominator, ndigits: int = 4) -> float:
    if not denominator:
        return 0.0
    return round(float(numerator) / float(denominator), ndigits)


def _safe_pct(numerator, denominator, ndigits: int = 1) -> float:
    """Percentuale 0-100, cap a 100."""
    if not denominator:
        return 0.0
    pct = float(numerator) / float(denominator) * 100
    return round(min(pct, 100.0), ndigits)


def _safe_avg_money(total: Decimal, count: int) -> Decimal:
    if not count:
        return ZERO
    return (Decimal(total) / count).quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# Occupazione (turni da staff.shift_windows)
# ---------------------------------------------------------------------------


def _operator_shift_minutes(operator, d: date_cls, places=None) -> int:
    """I minuti di turno dell'operatrice quel giorno.

    `places`: le sedi della vista (None = tutte). Per chi gira fra le sedi
    (senza sede) contano i turni di quelle sedi e quelli senza sede, con i loro
    orari (`shift_windows` con la sede), come nell'agenda della sede: Rosa, il
    martedì al Centro e il mercoledì a Nord, pesava sull'occupazione del Centro
    anche il mercoledì. Senza turni legati a una sede né orari di sede è lo
    stesso conto di prima. Un'operatrice di una sede lavora solo lì: i suoi
    turni contano tutti, come prima.
    """
    from apps.staff.services import shift_windows  # lazy: si risolve a ogni chiamata (vedi in testa)

    if places is None or operator.location_id is not None:
        windows = shift_windows(operator, d) or []
    else:
        windows = merge_intervals([w for place in places for w in shift_windows(operator, d, place) or []])
    return sum(max(0, end - start) for start, end in windows)


def _daily_shift_minutes(
    salon, days: list[date_cls], extra_operator_ids=(), location_ids=None
) -> dict[date_cls, int]:
    """Minuti di turno del salone per ciascun giorno.

    `extra_operator_ids` aggiunge operatrici non più attive che nel periodo
    hanno però lavorato: la capacità e i minuti prenotati devono riguardare le
    stesse persone. Contando solo le attive, disattivare un'operatrice
    riscriveva l'occupazione di giornate già chiuse — i suoi appuntamenti
    restavano al numeratore e il suo turno usciva dal denominatore, e il mese
    scorso passava da 33 % a 67 % da solo.

    `location_ids`: solo le operatrici di quelle sedi e quelle senza sede, come
    le colonne dell'agenda della sede, e di chi gira fra le sedi solo i turni
    di quelle sedi (`_operator_shift_minutes`).
    """
    if not days:
        return {}
    # Turni, assenze e impostazioni del salone caricati una volta sola: senza
    # prefetch ogni giorno di ogni operatrice tornava a interrogare il database,
    # e una sola operatrice su trenta giorni costava 63 query.
    operators = list(
        Operator.objects.filter(salon=salon)
        .filter(Q(active=True) | Q(id__in=set(extra_operator_ids or ())))
        .filter(location_q(location_ids))
        .select_related("salon__settings")
        .prefetch_related("shifts", "absences", "shift_overrides")
    )
    if not operators:
        return {d: 0 for d in days}
    places = sorted(location_ids) if location_ids is not None else None
    return {d: sum(_operator_shift_minutes(op, d, places) for op in operators) for d in days}


def _booked_services(salon, start: datetime, end: datetime, statuses, location_ids=None):
    """I servizi prenotati del periodo; con `location_ids` quelli delle visite
    delle sedi (o senza sede) fatti dalle operatrici delle sedi (o senza sede):
    numeratore e capacità riguardano le stesse persone, come nell'agenda."""
    services = AppointmentService.objects.filter(
        appointment__salon=salon,
        appointment__status__in=statuses,
        appointment__start__gte=start,
        appointment__start__lt=end,
    )
    if location_ids is not None:
        services = services.filter(location_q(location_ids, "appointment__location")).filter(
            location_q(location_ids, "operator__location")
        )
    return services


def _worked_operator_ids(salon, start: datetime, end: datetime, statuses, location_ids=None) -> set[int]:
    """Operatrici con almeno un servizio nel periodo (attive o no)."""
    return set(
        _booked_services(salon, start, end, statuses, location_ids)
        .values_list("operator_id", flat=True)
        .distinct()
    )


def _daily_booked_minutes(salon, start: datetime, end: datetime, statuses, location_ids=None) -> dict[date_cls, int]:
    rows = (
        _booked_services(salon, start, end, statuses, location_ids)
        .annotate(day=TruncDate("appointment__start", output_field=DateField()))
        .values("day")
        .annotate(total=Sum("duration_min"))
    )
    return {row["day"]: row["total"] or 0 for row in rows}


def _occupancy_for_days(
    booked_by_day: dict[date_cls, int], shift_by_day: dict[date_cls, int], days: list[date_cls]
) -> float:
    booked = sum(booked_by_day.get(d, 0) for d in days)
    available = sum(shift_by_day.get(d, 0) for d in days)
    return _safe_pct(booked, available)


def occupancy_by_weekday(
    salon, period: str, date: date_cls | None = None, date_from: date_cls | None = None,
    date_to: date_cls | None = None, location_ids=None,
) -> list[dict]:
    start, end = resolve_range(period, date, date_from, date_to)
    days = dates_in_range(start, end)
    booked_by_day = _daily_booked_minutes(salon, start, end, _OCCUPIED_STATUSES, location_ids)
    shift_by_day = _daily_shift_minutes(
        salon, days, _worked_operator_ids(salon, start, end, _OCCUPIED_STATUSES, location_ids), location_ids
    )
    result = []
    for weekday in range(7):
        weekday_days = [d for d in days if d.weekday() == weekday]
        capacity = sum(shift_by_day.get(d, 0) for d in weekday_days)
        result.append(
            {
                "weekday": weekday,
                # Giorno senza capacità (chiuso, nessun turno): nessun dato, non
                # uno 0 % indistinguibile da «aperto e vuoto» — il grafico lo
                # coloriva di rosso e lo proponeva come il giorno più scarico.
                "occupancy_pct": (
                    _occupancy_for_days(booked_by_day, shift_by_day, weekday_days)
                    if capacity
                    else None
                ),
            }
        )
    return result


# ---------------------------------------------------------------------------
# Serie ricavi
# ---------------------------------------------------------------------------

_TRUNC = {"day": TruncDate, "week": TruncWeek, "month": TruncMonth}


def _buckets(days: list[date_cls], granularity: str) -> list[date_cls]:
    if granularity == "day":
        return days
    seen: list[date_cls] = []
    for d in days:
        bucket = d - timedelta(days=d.weekday()) if granularity == "week" else d.replace(day=1)
        if bucket not in seen:
            seen.append(bucket)
    return seen


def revenue_series(
    salon, period: str, granularity: str = "day", date: date_cls | None = None,
    date_from: date_cls | None = None, date_to: date_cls | None = None, location_ids=None,
) -> list[dict]:
    if granularity not in GRANULARITIES:
        raise HttpError(400, "Granularità non valida: usa day, week o month")
    start, end = resolve_range(period, date, date_from, date_to)
    trunc = _TRUNC[granularity]
    rows = (
        # Stessa base dei KPI: senza le vendite-caparra, che al checkout
        # verrebbero contate una seconda volta dentro il conto pieno.
        Sale.objects.filter(
            salon=salon,
            created_at__gte=start,
            created_at__lt=end,
            deposit_appointment__isnull=True,
        )
        .filter(location_q(location_ids))
        .annotate(bucket=trunc("created_at", output_field=DateField()))
        .values("bucket")
        # `sales_count`: i passaggi in cassa del giorno (scontrini), sulla
        # stessa base di `sales_count` dei KPI. Il salone li voleva giorno per
        # giorno e i KPI davano solo il totale del periodo (Beauty Boutique, 11/2026).
        .annotate(revenue=Sum("total"), sales_count=Count("id"))
    )
    by_bucket = {row["bucket"]: row for row in rows}
    buckets = _buckets(dates_in_range(start, end), granularity)
    points = []
    for b in buckets:
        row = by_bucket.get(b, {})
        points.append({"date": b, "revenue": row.get("revenue") or ZERO, "sales_count": row.get("sales_count", 0)})
    return points


# Quello che si vende oltre ai servizi, nell'ordine in cui «Per categoria» lo elenca.
_SOLD_BESIDES_SERVICES = (
    ("product", "Prodotti", "Products"),
    ("gift_card", "Gift card", "Gift cards"),
    ("package", "Pacchetti", "Packages"),
    ("membership", "Exclusive Card", "Exclusive Card"),
)


def revenue_by_category(
    salon, period: str, date: date_cls | None = None, date_from: date_cls | None = None,
    date_to: date_cls | None = None, location_ids=None,
) -> list[dict]:
    """Il venduto del periodo voce per voce: le categorie di servizi, i prodotti e il resto.

    La somma delle voci è sempre il venduto dei KPI. Prima c'erano solo le
    categorie e i prodotti: con 571 € venduti, 250 dei quali in gift card, il
    riquadro ne mostrava 321 e niente spiegava la differenza (08-06 della
    revisione del 22/12/2026). Le gift card, i pacchetti e le Exclusive Card
    vendute compaiono se nel periodo ce ne sono; in «Altro» finisce quello che
    una categoria non ce l'ha: i servizi eliminati o senza categoria, gli
    addebiti per mancata presentazione, le spedizioni.
    """
    start, end = resolve_range(period, date, date_from, date_to)
    # Stessa base dei KPI: senza le vendite-caparra, che il conto comprende già.
    sales = Sale.objects.filter(
        salon=salon, created_at__gte=start, created_at__lt=end, deposit_appointment__isnull=True
    ).filter(location_q(location_ids))
    sold = sales.aggregate(total=Sum("total"))["total"] or ZERO
    by_category: dict[int, Decimal] = {}
    by_type: dict[str, Decimal] = {}
    lines = SaleLine.objects.filter(sale__in=sales).values("line_type", "service__category_id")
    for row in lines.annotate(revenue=Sum("amount")):
        if row["line_type"] == "service":
            by_category[row["service__category_id"]] = row["revenue"]
        else:
            by_type[row["line_type"]] = by_type.get(row["line_type"], ZERO) + row["revenue"]

    result = [
        {"kind": "service", "category": c.name_it, "category_en": c.name_en, "revenue": by_category.get(c.id, ZERO)}
        for c in ServiceCategory.objects.filter(salon=salon).order_by("order", "id")
    ]
    for kind, name, name_en in _SOLD_BESIDES_SERVICES:
        revenue = by_type.get(kind, ZERO)
        if revenue or kind == "product":
            result.append({"kind": kind, "category": name, "category_en": name_en, "revenue": revenue})
    # Per differenza, così la somma torna qualunque riga abbia la vendita.
    other = sold - sum((row["revenue"] for row in result), ZERO)
    if other:
        result.append({"kind": "other", "category": "Altro", "category_en": "Other", "revenue": other})
    return result


# ---------------------------------------------------------------------------
# Clienti acquisite nel periodo
# ---------------------------------------------------------------------------


# Un «cliente dal» che precede di più di tanto la prima visita registrata è la
# data di una cliente storica (scheda importata con la sua data, o scritta a
# mano): la sua prima visita in youty non è la prima al salone. Una data vicina
# alla prima visita è invece l'iscrizione (app, form, reception), che precede di
# qualche giorno la prima prenotazione.
HISTORIC_SINCE_DAYS = 90


def _new_client_ids(salon, start: datetime, end: datetime, location_ids=None) -> set:
    """Clienti acquisite nel periodo [start, end): la PRIMA visita (non annullata
    né no-show) o il primo acquisto della cliente cade nel periodo.

    Prima bastava `Client.since` nel periodo, senza guardare l'attività: l'import
    CSV e il primo sync Yourang lo impostano al giorno dell'operazione, quindi
    nel mese dell'avvio l'intera rubrica risultava «nuova» e la cliente storica
    tornata quel giorno non era «di ritorno». Ora conta il primo contatto reale;
    `since` può solo dire che una cliente è più vecchia (vedi
    HISTORIC_SINCE_DAYS), mai renderla nuova da sola.

    Con `location_ids`: le clienti nuove per il SALONE (il primo contatto si
    cerca in tutte le sedi) passate nel periodo da quelle sedi. Chi era già
    cliente a Nord e prova il Centro non è una cliente nuova.
    """
    visits = Appointment.objects.filter(status__in=_OCCUPIED_STATUSES)
    # Le vendite-caparra no: sono l'anticipo di una visita, che conta da sé.
    sales = Sale.objects.filter(deposit_appointment__isnull=True, client__isnull=False)
    # Chi è stata acquisita nel periodo ha per forza una visita o uno scontrino
    # NEL periodo: si parte da quelle e si guarda indietro. Così il conto non
    # scorre l'anagrafica intera a ogni apertura della dashboard.
    seen_in_period = set(
        visits.filter(salon=salon, start__gte=start, start__lt=end)
        .filter(location_q(location_ids))
        .values_list("client_id", flat=True)
    )
    seen_in_period.update(
        sales.filter(salon=salon, created_at__gte=start, created_at__lt=end)
        .filter(location_q(location_ids))
        .values_list("client_id", flat=True)
    )
    if not seen_in_period:
        return set()
    rows = (
        Client.objects.filter(salon=salon, id__in=seen_in_period)
        .annotate(
            # Sottoquery e non Min() sulle due relazioni: il doppio JOIN
            # moltiplicava visite per scontrini di ogni cliente.
            first_visit=Subquery(
                visits.filter(client=OuterRef("pk")).order_by("start").values("start")[:1]
            ),
            first_sale=Subquery(
                sales.filter(client=OuterRef("pk")).order_by("created_at").values("created_at")[:1]
            ),
        )
        .values_list("id", "since", "first_visit", "first_sale")
    )
    ids = set()
    for client_id, since, first_visit, first_sale in rows:
        seen = [d for d in (first_visit, first_sale) if d is not None]
        if not seen:
            continue
        first = min(seen)
        if not start <= first < end:
            continue
        if since and since < timezone.localdate(first) - timedelta(days=HISTORIC_SINCE_DAYS):
            continue
        ids.add(client_id)
    return ids


# ---------------------------------------------------------------------------
# KPI principali
# ---------------------------------------------------------------------------


def kpis(
    salon, period: str, date: date_cls | None = None, date_from: date_cls | None = None,
    date_to: date_cls | None = None, location_ids=None,
) -> dict:
    """I KPI del cruscotto per il periodo: vendite, visite, clienti.

    Tre parti, nello stesso ordine di sempre (le query sono quelle di prima,
    una dopo l'altra): `_sales_figures`, poi le visite chiuse e il riferimento
    temporale, `_visit_figures` e `_client_figures`. `location_ids`: vedi in
    testa al modulo.
    """
    start, end = resolve_range(period, date, date_from, date_to)
    days = dates_in_range(start, end)

    # --- vendite -------------------------------------------------------
    sales_qs = Sale.objects.filter(salon=salon, created_at__gte=start, created_at__lt=end).filter(
        location_q(location_ids)
    )
    sales = _sales_figures(salon, sales_qs, start, end, location_ids)

    # --- appuntamenti ----------------------------------------------------
    appts_qs = Appointment.objects.filter(salon=salon, start__gte=start, start__lt=end).filter(
        location_q(location_ids)
    )
    closed_qs = appts_qs.filter(status=_CLOSED)
    appointments_count = closed_qs.count()
    # Per il periodo in corso il riferimento è adesso, per quelli passati la fine.
    reference = min(end, timezone.now())
    visits = _visit_figures(salon, appts_qs, reference, start, end, days, location_ids)

    # --- clienti -----------------------------------------------------------
    clients = _client_figures(
        salon, closed_qs, sales_qs, reference, start, end, appointments_count, location_ids
    )
    return {**sales, "appointments_count": appointments_count, **visits, **clients}


def _sales_figures(salon, sales_qs, start: datetime, end: datetime, location_ids=None) -> dict:
    """Fatturato, caparre, scontrini, prodotti e gift card del periodo (`sales_qs`)."""
    # La caparra è un anticipo, non un conto: entra in cassa il giorno in cui
    # arriva con una vendita sua (`record_deposit_cashed`), e al checkout il
    # servizio viene fatturato PER INTERO con l'anticipo detratto da quanto
    # resta da pagare. Sommandole entrambe, un servizio da 100 con 30 di caparra
    # risultava un fatturato di 130 e due scontrini invece di uno. Il fatturato
    # è quindi il venduto (senza le caparre); la caparra torna in `cash_in`, che
    # è il denaro davvero entrato nel periodo.
    billed_qs = sales_qs.filter(deposit_appointment__isnull=True)
    revenue = billed_qs.aggregate(total=Sum("total"))["total"] or ZERO
    # Al netto delle caparre restituite nel periodo (annullamento in tempo,
    # eccedenza al conto, restituzione a mano): prima una caparra rimborsata
    # restava per sempre in `deposit_cashed` e in `cash_in` (08-17). Il
    # rimborso conta nel periodo in cui avviene, come l'incasso.
    deposit_refunded = (
        DepositRefund.objects.filter(salon=salon, created_at__gte=start, created_at__lt=end)
        .filter(location_q(location_ids, "appointment__location"))
        .aggregate(total=Sum("amount"))["total"]
        or ZERO
    )
    deposit_cashed = (
        sales_qs.filter(deposit_appointment__isnull=False).aggregate(total=Sum("total"))["total"]
        or ZERO
    ) - deposit_refunded
    sales_count = billed_qs.count()
    avg_ticket = _safe_avg_money(revenue, sales_count)
    retail_revenue = (
        SaleLine.objects.filter(
            sale__salon=salon,
            sale__created_at__gte=start,
            sale__created_at__lt=end,
            line_type="product",
        ).filter(location_q(location_ids, "sale__location")).aggregate(total=Sum("amount"))["total"]
        or ZERO
    )
    # Gift card: vendute (già nel ricavo) e riscattate (pagamenti con gift card,
    # denaro incassato quando la carta fu venduta). cash_in = ricavo − riscatti,
    # così un trattamento regalato non conta due volte.
    gift_card_sold = (
        SaleLine.objects.filter(
            sale__salon=salon, sale__created_at__gte=start, sale__created_at__lt=end, line_type="gift_card"
        ).filter(location_q(location_ids, "sale__location")).aggregate(total=Sum("amount"))["total"]
        or ZERO
    )
    # Il denaro entra quando arriva, non quando si vende: la parte del venduto
    # lasciata da saldare esce dal periodo, i saldi di vendite di prima ci
    # entrano, e le gift card contano nel periodo in cui pagano. Le regole sono
    # quelle del riepilogo di cassa (`sales.reports.cash_movements`).
    from apps.sales.reports import cash_movements  # lazy: regola della cassa

    moves = cash_movements(salon, start, end, location_ids)
    gift_card_redeemed = moves["gift_card_redeemed"]
    # Caparre versate prima e detratte al checkout: denaro incassato in un altro
    # periodo, da non sommare di nuovo qui.
    deposit_used = billed_qs.aggregate(total=Sum("deposit_deducted"))["total"] or ZERO
    return {
        "revenue": revenue,
        "gift_card_sold": gift_card_sold,
        "package_sold": moves["package_sold"],
        "gift_card_redeemed": gift_card_redeemed,
        "deposit_used": deposit_used,
        "deposit_cashed": deposit_cashed,
        "due_left": moves["due_left"],
        "settled": moves["settled"],
        "written_off": moves["written_off"],
        # Movimenti di cassa manuali del titolare (± «Rettifiche»): la Cassa del
        # giorno li conta nell'incassato, e senza qui Analisi diceva un altro
        # numero per lo stesso giorno (fondo cassa +100 → 1.100 in cassa, 1.000 qui).
        "adjustments": moves["adjustments"],
        # Rimborsi del periodo su vendite di prima (ordini online rimborsati
        # dopo il giorno del pagamento): escono qui, come nella Cassa del giorno,
        # e il venduto del periodo del pagamento resta quello.
        "sale_refunded": moves["sale_refunded"],
        "cash_in": (
            revenue + deposit_cashed - gift_card_redeemed - deposit_used
            - moves["due_left"] - moves["written_off"] + moves["settled"] + moves["adjustments"]
            - moves["sale_refunded"]
        ),
        "sales_count": sales_count,
        "avg_ticket": avg_ticket,
        "retail_revenue": retail_revenue,
    }


def _visit_figures(salon, appts_qs, reference, start: datetime, end: datetime, days, location_ids=None) -> dict:
    """No-show e annullamenti sugli appuntamenti già passati, e occupazione del periodo."""
    # No-show e annullamenti sugli appuntamenti già passati: un confermato di
    # domani non può ancora essere un no-show, e contandolo al denominatore il
    # periodo in corso risultava sempre migliore del precedente (5 no-show su
    # 10 visite passate davano 25 % con dieci prenotazioni future).
    elapsed_qs = appts_qs.filter(start__lt=reference)
    elapsed_appointments = elapsed_qs.count()
    noshow_count = elapsed_qs.filter(status=_NO_SHOW).count()
    cancel_count = elapsed_qs.filter(status=_CANCELLED).count()
    noshow_rate = _safe_div(noshow_count, elapsed_appointments)
    cancel_rate = _safe_div(cancel_count, elapsed_appointments)

    booked_by_day = _daily_booked_minutes(salon, start, end, _OCCUPIED_STATUSES, location_ids)
    shift_by_day = _daily_shift_minutes(
        salon, days, _worked_operator_ids(salon, start, end, _OCCUPIED_STATUSES, location_ids), location_ids
    )
    occupancy_pct = _occupancy_for_days(booked_by_day, shift_by_day, days)
    return {
        "noshow_rate": noshow_rate,
        "cancel_rate": cancel_rate,
        "occupancy_pct": occupancy_pct,
    }


def _client_figures(
    salon, closed_qs, sales_qs, reference, start: datetime, end: datetime, appointments_count: int,
    location_ids=None,
) -> dict:
    """Ritorno, riaggancio, clienti nuove e di ritorno, frequenza e clienti per categoria."""
    closed_client_ids = set(closed_qs.values_list("client_id", flat=True).distinct())
    clients_1plus = len(closed_client_ids)
    per_client_counts = closed_qs.values("client_id").annotate(cnt=Count("id"))
    clients_2plus = sum(1 for row in per_client_counts if row["cnt"] >= 2)
    return_rate = _safe_div(clients_2plus, clients_1plus)

    # Il riaggancio si misura dal PERIODO, non da oggi: con "oggi" un mese
    # passato veniva confrontato con la rubrica di adesso e la freccia di
    # variazione mostrava sempre un miglioramento inventato a parità di
    # comportamento. Conta chi al riferimento (adesso, o la fine di un periodo
    # passato) aveva già in agenda una visita successiva: la visita chiusa di
    # stamattina non è futura, ma quella del 10/9 di chi era passata ad agosto
    # sì, anche se nel frattempo è stata fatta e chiusa — escludere le chiuse
    # azzerava il riaggancio di ogni periodo passato. Le prenotazioni fatte dopo
    # il riferimento non contano, come non possono contare per il periodo in
    # corso.
    future_client_ids: set = set()
    # La visita successiva vale in qualunque sede: è la cliente che torna,
    # anche quando la statistica è di una sede sola.
    if closed_client_ids:
        future_client_ids = set(
            Appointment.objects.filter(
                salon=salon,
                client_id__in=closed_client_ids,
                start__gte=reference,
                created_at__lt=reference,
            )
            .exclude(status__in=[_CANCELLED, _NO_SHOW])
            .values_list("client_id", flat=True)
        )
    rebooking_rate = _safe_div(len(future_client_ids), clients_1plus)

    new_client_ids = _new_client_ids(salon, start, end, location_ids)
    new_clients = len(new_client_ids)
    returning_clients = len(closed_client_ids - new_client_ids)

    avg_frequency = _safe_div(appointments_count, clients_1plus)

    # Le clienti del periodo: chi ha chiuso una visita e chi ha comprato al
    # banco. Prima era una COUNT per categoria sull'anagrafica intera, quindi la
    # torta "Clienti per categoria" restava identica qualunque periodo si
    # scegliesse, accanto a KPI che invece cambiavano.
    period_client_ids = closed_client_ids | {
        cid for cid in sales_qs.values_list("client_id", flat=True) if cid
    }
    clients_by_category = [
        {"category": row.name, "count": row.period_clients}
        for row in ClientCategory.objects.filter(salon=salon)
        .annotate(
            period_clients=Count(
                "clients", filter=Q(clients__id__in=period_client_ids), distinct=True
            )
        )
        .order_by("order", "id")
    ]
    return {
        "return_rate": return_rate,
        "rebooking_rate": rebooking_rate,
        "new_clients": new_clients,
        "returning_clients": returning_clients,
        "avg_frequency": avg_frequency,
        "clients_by_category": clients_by_category,
    }


# ---------------------------------------------------------------------------
# Servizi svolti, per operatrice e per servizio
# ---------------------------------------------------------------------------


def services_done(
    salon, period: str, date: date_cls | None = None, date_from: date_cls | None = None,
    date_to: date_cls | None = None, location_ids=None,
) -> dict:
    """Servizi svolti nel periodo, per operatrice e per servizio, con il venduto dei servizi.

    In Analisi c'erano solo il venduto per categoria e il numero di visite
    chiuse: quanti trattamenti ha fatto Giulia nel trimestre, o quante manicure
    il salone (o una sede), non si sapeva (rilievi 6 e 10). Un servizio svolto è
    una riga di una visita chiusa che comincia nel periodo (`AppointmentService`,
    la regola di `staff.stats.services_done_by_month`), anche senza incasso
    (seduta di un pacchetto, omaggio), e solo dei trattamenti principali: gli
    aggiuntivi (`Service.is_addon`, la nail art o «Capelli lunghi +15'») non
    contano, se no una manicure con la nail art valeva due servizi. Il venduto è
    quello delle righe servizio delle vendite del periodo (la regola di «Per
    categoria»), aggiuntivi compresi: un servizio venduto al banco senza visita,
    o un aggiuntivo, ha venduto e nessun servizio svolto.

    {total, revenue, by_operator: [{operator_id, name, count, revenue}],
    by_service: [{service_id, name_it, name_en, category, count, revenue}]},
    dal più svolto. `location_ids`: le visite e le vendite di quelle sedi e quelle
    senza sede, come gli altri insight.
    """
    start, end = resolve_range(period, date, date_from, date_to)
    done = AppointmentService.objects.filter(
        appointment__salon=salon,
        appointment__status=_CLOSED,
        appointment__start__gte=start,
        appointment__start__lt=end,
        service__is_addon=False,
    ).filter(location_q(location_ids, "appointment__location"))
    count_by_operator = {
        row["operator_id"]: row["n"] for row in done.values("operator_id").annotate(n=Count("id")).order_by()
    }
    count_by_service = {
        row["service_id"]: row["n"] for row in done.values("service_id").annotate(n=Count("id")).order_by()
    }
    sold = SaleLine.objects.filter(
        sale__salon=salon,
        sale__created_at__gte=start,
        sale__created_at__lt=end,
        line_type=SaleLine.LineType.SERVICE,
    ).filter(location_q(location_ids, "sale__location"))
    revenue = sold.aggregate(total=Sum("amount"))["total"] or ZERO
    # Le righe senza operatrice o senza servizio (la spedizione di un ordine
    # online) restano nel totale ma non hanno una riga loro.
    revenue_by_operator = {
        row["operator_id"]: row["t"] or ZERO
        for row in sold.filter(operator__isnull=False).values("operator_id").annotate(t=Sum("amount")).order_by()
    }
    revenue_by_service = {
        row["service_id"]: row["t"] or ZERO
        for row in sold.filter(service__isnull=False).values("service_id").annotate(t=Sum("amount")).order_by()
    }

    from apps.catalog.models import Service  # lazy: come Location in by_location

    operator_ids = set(count_by_operator) | set(revenue_by_operator)
    operators = {op.id: op for op in Operator.objects.filter(salon=salon, id__in=operator_ids)}
    by_operator = [
        {
            "operator_id": op_id,
            "name": f"{operators[op_id].first_name} {operators[op_id].last_name}".strip(),
            "count": count_by_operator.get(op_id, 0),
            "revenue": revenue_by_operator.get(op_id, ZERO),
        }
        for op_id in operator_ids
        if op_id in operators
    ]
    by_operator.sort(key=lambda r: (-r["count"], -r["revenue"], r["name"].lower()))

    service_ids = set(count_by_service) | set(revenue_by_service)
    services = {
        svc.id: svc
        for svc in Service.objects.filter(salon=salon, id__in=service_ids).select_related("category")
    }
    by_service = [
        {
            "service_id": svc_id,
            "name_it": services[svc_id].name_it,
            "name_en": services[svc_id].name_en or "",
            "category": services[svc_id].category.name_it if services[svc_id].category_id else "",
            "count": count_by_service.get(svc_id, 0),
            "revenue": revenue_by_service.get(svc_id, ZERO),
        }
        for svc_id in service_ids
        if svc_id in services
    ]
    by_service.sort(key=lambda r: (-r["count"], -r["revenue"], r["name_it"].lower()))
    return {
        "total": sum(count_by_service.values()),
        "revenue": revenue,
        "by_operator": by_operator,
        "by_service": by_service,
    }


# ---------------------------------------------------------------------------
# Incassi per metodo di pagamento
# ---------------------------------------------------------------------------


def payment_methods(
    salon, period: str, date: date_cls | None = None, date_from: date_cls | None = None,
    date_to: date_cls | None = None, location_ids=None,
) -> dict:
    """Il denaro del periodo diviso per metodo (contanti, carta, bonifico, gift card,
    altro), con rettifiche e rimborsi: la regola della Cassa del giorno
    (`sales.reports.method_totals`) su un mese, un trimestre, un anno o un
    intervallo, per sede o per tutto il salone."""
    from apps.sales.reports import method_totals  # lazy: regola della cassa

    start, end = resolve_range(period, date, date_from, date_to)
    return method_totals(salon, start, end, location_ids)


# ---------------------------------------------------------------------------
# Confronto fra sedi
# ---------------------------------------------------------------------------

# I KPI che il confronto mette affiancati: i principali del cruscotto.
COMPARISON_KPIS = (
    "revenue", "cash_in", "sales_count", "avg_ticket", "appointments_count",
    "noshow_rate", "occupancy_pct", "new_clients",
)


def _worked_in(location, start, end) -> bool:
    """Vero se nel periodo la sede ha vendite o visite sue."""
    return (
        Sale.objects.filter(location=location, created_at__gte=start, created_at__lt=end).exists()
        or Appointment.objects.filter(location=location, start__gte=start, start__lt=end).exists()
    )


def by_location(
    salon, period: str, date: date_cls | None = None, date_from: date_cls | None = None,
    date_to: date_cls | None = None, location_ids=None,
) -> dict:
    """I KPI principali del periodo sede per sede, con la regola dei filtri.

    Ogni riga è quello che si vede in Analisi scegliendo quella sede: i suoi
    dati più quelli senza sede. Questi ultimi quindi compaiono in ogni riga, e
    `unassigned` dice quanto pesano, perché chi confronta lo sappia (sono le
    vendite al banco di prima che le vendite avessero una sede, e le visite
    importate senza sede). `location_ids` (None = tutte) limita le righe alle
    sedi di chi chiama. Una sede chiusa (`closed`) ha la sua riga, in fondo, nei
    periodi in cui ha lavorato: fuori da quelli mostrerebbe solo ciò che non ha
    sede.
    """
    from apps.core.models import Location  # lazy: core non dipende dagli insight

    start, end = resolve_range(period, date, date_from, date_to)
    locations = Location.objects.filter(salon=salon).order_by(
        F("closed_at").asc(nulls_first=True), "-is_default", "id"
    )
    if location_ids is not None:
        locations = locations.filter(id__in=location_ids)
    rows = []
    for location in locations:
        if location.closed_at is not None and not _worked_in(location, start, end):
            continue
        figures = kpis(salon, period, date, date_from, date_to, location_ids=frozenset({location.id}))
        rows.append({
            "location_id": location.id,
            "name": location.name,
            "closed": location.closed_at is not None,
            **{key: figures[key] for key in COMPARISON_KPIS},
        })
    unassigned_sales = Sale.objects.filter(
        salon=salon, created_at__gte=start, created_at__lt=end,
        deposit_appointment__isnull=True, location__isnull=True,
    ).aggregate(total=Sum("total"), count=Count("id"))
    unassigned_visits = Appointment.objects.filter(
        salon=salon, start__gte=start, start__lt=end, status=_CLOSED, location__isnull=True,
    ).count()
    return {
        "locations": rows,
        "unassigned": {
            "revenue": unassigned_sales["total"] or ZERO,
            "sales_count": unassigned_sales["count"] or 0,
            "appointments_count": unassigned_visits,
        },
    }
