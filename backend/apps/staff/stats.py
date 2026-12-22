"""KPI dell'operatrice: incasso del mese, clienti di oggi, rendimento, clienti servite.

Leggono `sales.SaleLine` e `agenda.Appointment`/`AppointmentService`, importati
in testa: i moduli dei modelli non importano altre app (solo core), quindi non
c'è ciclo. Prima si cercavano con `apps.get_model` e un ripiego a 0/[] per il
modello «non ancora disponibile», di quando le app si scrivevano in parallelo:
con tutte le app installate quel ramo non si prendeva mai. Chi può vedere gli
incassi lo decide api.py (`_sees_cash`), non queste funzioni.
"""

from datetime import date as date_cls, timedelta
from decimal import Decimal

from django.db.models import Count, Max, Min, Q, Sum
from django.db.models.functions import TruncDate, TruncMonth
from django.utils import timezone

from apps.agenda.models import Appointment, AppointmentService
from apps.clients.search import words_filter
from apps.sales.models import SaleLine
from common.days import day_bounds, in_days
from common.permissions import location_q

# Tetto ai mesi della serie di rendimento: il parametro arriva dalla query
# string di un GET senza scope richiesto, e senza limite superiore
# `?months=50000000` diventava una scansione di cinquant'anni di vendite.
MAX_PERFORMANCE_MONTHS = 36


def first_work_day(operator) -> date_cls | None:
    """Il giorno (nel fuso del salone) del primo servizio dell'operatrice in
    agenda, anche dentro la visita di una collega; gli annullati non contano.
    La scheda lo propone come «nel team dal» quando la data manca."""
    first = (
        AppointmentService.objects.filter(operator=operator)
        .exclude(appointment__status=Appointment.Status.CANCELLED)
        .aggregate(first=Min("appointment__start"))["first"]
    )
    return timezone.localtime(first).date() if first else None


def visits_ahead(operator) -> dict:
    """Le visite ancora da fare con lei, da oggi in poi: quante, e il giorno dell'ultima.

    La scheda lo dice prima di eliminarla, di spegnerla o di chiudere il suo
    rapporto di lavoro: quelle visite restano in agenda, nella sua colonna, da
    spostare a mano. La conferma diceva «Non comparirà più in agenda» e basta
    (note dell'area 07, revisione del 22/12/2026).
    """
    found = AppointmentService.objects.filter(
        operator=operator,
        appointment__status__in=Appointment.OPEN_STATUSES,
        appointment__removed_from_agenda_at__isnull=True,
        appointment__start__gte=day_bounds(timezone.localdate())[0],
    ).aggregate(count=Count("appointment", distinct=True), last=Max("appointment__start"))
    return {
        "booked_visits": found["count"],
        "last_booked_day": timezone.localtime(found["last"]).date() if found["last"] else None,
    }


def month_revenue(operator, on_date: date_cls | None = None) -> Decimal:
    """Incasso del mese (di `on_date`, default oggi) per l'operatrice: somma SaleLine.amount."""
    on_date = on_date or timezone.localdate()
    total = SaleLine.objects.filter(
        operator=operator,
        sale__created_at__year=on_date.year,
        sale__created_at__month=on_date.month,
    ).aggregate(total=Sum("amount"))["total"]
    return total or Decimal("0")


def month_revenue_by_operator(
    operators, on_date: date_cls | None = None, location_ids=None
) -> dict[int, Decimal]:
    """Incasso del mese per OGNI operatrice, in una sola query.

    La lista operatrici resta aperta tutto il giorno sul banco: chiamare
    `month_revenue` una volta per riga significava una query per operatrice a
    ogni ricarica (e altrettante per contarne le clienti di oggi).

    `location_ids` (None = tutte): solo le vendite di quelle sedi e quelle
    senza sede, come `performance_series`. La cassiera limitata a Nord vedeva
    nell'incasso del mese di Giulia, che gira su tutte le sedi, anche le
    vendite di Sud, e il numero non tornava con la sua performance.
    """
    ids = [op.pk for op in operators]
    if not ids:
        return {}
    on_date = on_date or timezone.localdate()
    rows = (
        SaleLine.objects.filter(
            operator_id__in=ids,
            sale__created_at__year=on_date.year,
            sale__created_at__month=on_date.month,
        )
        .filter(location_q(location_ids, "sale__location"))
        .values("operator_id")
        .annotate(total=Sum("amount"))
    )
    return {row["operator_id"]: row["total"] or Decimal("0") for row in rows}


def today_clients_by_operator(operators, on_date: date_cls | None = None, location_ids=None) -> dict[int, int]:
    """Visite di giornata per OGNI operatrice, in due query per l'intera lista.

    Conta chi fa un servizio qualsiasi della visita, non solo l'operatrice
    principale (`Appointment.operator`, quella del PRIMO servizio): Bea che fa
    tutto il giorno i tagli dopo i colori di Anna risultava «Clienti oggi: 0»,
    mentre l'incasso di quei tagli le veniva contato (09-04). Una visita conta
    una volta per operatrice, anche se lei ne fa due servizi; e la visita è la
    cliente nella giornata (come clients.services.visit_days): due appuntamenti
    della stessa cliente con la stessa operatrice, la mattina e il pomeriggio
    o prenotati come due servizi in contemporanea, sono una cliente, non due.

    `location_ids` (None = tutte): solo le visite di quelle sedi e quelle senza
    sede, come `month_revenue_by_operator`. Per Giulia, che gira su tutte le
    sedi, la cassiera limitata a Nord contava anche le clienti di Sud.
    """
    ids = [op.pk for op in operators]
    if not ids:
        return {}
    on_date = on_date or timezone.localdate()
    excluded = ["cancelled", "no_show"]
    pairs = set(
        Appointment.objects.filter(in_days("start", on_date), operator_id__in=ids)
        .filter(location_q(location_ids))
        .exclude(status__in=excluded)
        .values_list("operator_id", "client_id")
    )
    pairs.update(
        AppointmentService.objects.filter(in_days("appointment__start", on_date), operator_id__in=ids)
        .filter(location_q(location_ids, "appointment__location"))
        .exclude(appointment__status__in=excluded)
        .values_list("operator_id", "appointment__client_id")
    )
    counts: dict[int, int] = {}
    for operator_id, _client_id in pairs:
        counts[operator_id] = counts.get(operator_id, 0) + 1
    return counts


def services_done_by_month(operator, since: date_cls, location_ids=None) -> dict[str, int]:
    """{"YYYY-MM": servizi svolti} dell'operatrice dal giorno `since`.

    Un servizio svolto è una riga di visita (`AppointmentService`) fatta da LEI
    in una visita chiusa, nel mese dell'inizio della visita (fuso del salone):
    anche dentro la visita di una collega, e anche senza incasso (seduta di un
    pacchetto, omaggio). «Vendite (mese)» contava gli scontrini, non i
    trattamenti: colore, taglio e piega fatti da lei in una visita valevano 1, e
    le sedute già pagate 0 (rilievi 6 e 10). Contano solo i trattamenti
    principali: un aggiuntivo (`Service.is_addon`, «Capelli lunghi +15'» sul
    colore) non è un trattamento in più, e il colore con i capelli lunghi
    valeva due servizi. `location_ids` (None = tutte): le visite di quelle sedi
    e quelle senza sede.
    """
    rows = (
        AppointmentService.objects.filter(
            operator=operator,
            appointment__status=Appointment.Status.CLOSED,
            appointment__start__gte=day_bounds(since)[0],
            service__is_addon=False,
        )
        .filter(location_q(location_ids, "appointment__location"))
        .annotate(month=TruncMonth("appointment__start"))
        .values("month")
        .annotate(n=Count("id"))
    )
    return {row["month"].strftime("%Y-%m"): row["n"] for row in rows if row["month"] is not None}


def _past_visits(operator, location_ids=None):
    """Le visite già cominciate in cui l'operatrice ha fatto almeno un servizio,
    senza annullate e no-show; `location_ids` (None = tutte): di quelle sedi e
    quelle senza sede.

    Non solo quelle in cui è la principale: chi fa i servizi secondari perdeva
    le sue clienti dall'elenco (09-04). Sottoquery e non join, così ogni visita
    resta una riga sola e i conteggi non si gonfiano.
    """
    involved = Q(operator=operator) | Q(
        pk__in=AppointmentService.objects.filter(operator=operator).values("appointment_id")
    )
    return Appointment.objects.filter(
        involved, location_q(location_ids), start__lt=timezone.now()
    ).exclude(status__in=["cancelled", "no_show"])


def clients_by_month(operator, since: date_cls, location_ids=None) -> dict[str, int]:
    """{"YYYY-MM": clienti servite} dell'operatrice dal giorno `since`, ognuna una
    volta sola per mese (le visite di `served_clients`).

    La linguetta Performance contava l'elenco delle clienti di sempre, che
    cambiava anche con la ricerca scritta nella linguetta accanto: cercata
    «Rossi», «Clienti serviti» diventava 2 (11-15 della revisione del 22/12/2026).
    """
    rows = (
        _past_visits(operator, location_ids)
        .filter(start__gte=day_bounds(since)[0])
        .annotate(month=TruncMonth("start"))
        .values("month")
        .annotate(n=Count("client_id", distinct=True))
    )
    return {row["month"].strftime("%Y-%m"): row["n"] for row in rows if row["month"] is not None}


def performance_series(operator, months: int = 6, location_ids=None) -> list[dict]:
    """Serie mensile {month, revenue, sales_count, services_count, clients_count} sugli
    ultimi `months` mesi (incluso quello corrente). `services_count`: i servizi svolti
    nel mese (`services_done_by_month`, senza gli aggiuntivi), non gli scontrini;
    `clients_count`: le clienti servite nel mese (`clients_by_month`).

    `location_ids` (None = tutte) conta solo le vendite di quelle sedi e quelle
    senza sede, come il resto dei dati per sede (`common.permissions.location_q`):
    un'operatrice che lavora in due sedi si guarda sede per sede.

    `months` è limitato a `MAX_PERFORMANCE_MONTHS`: prima accettava qualunque
    intero e faceva una query di aggregazione PER MESE, quindi bastava un GET
    con `?months=20000` per tenere occupato un worker. Ora i mesi si contano in
    una sola query raggruppata.
    """
    months = min(max(1, int(months)), MAX_PERFORMANCE_MONTHS)
    today = timezone.localdate()
    month_starts: list[tuple[int, int]] = []
    y, m = today.year, today.month
    for _ in range(months):
        month_starts.append((y, m))
        m -= 1
        if m == 0:
            m, y = 12, y - 1
    month_starts.reverse()

    totals: dict[str, tuple[Decimal, int, Decimal, Decimal]] = {}
    first_year, first_month = month_starts[0]
    rows = (
        SaleLine.objects.filter(
            operator=operator,
            sale__created_at__gte=day_bounds(date_cls(first_year, first_month, 1))[0],
        )
        .filter(location_q(location_ids, "sale__location"))
        .annotate(month=TruncMonth("sale__created_at"))
        .values("month")
        .annotate(
            revenue=Sum("amount"),
            # Servizi e prodotti separati: il salone vuole vedere quanto
            # incassa l'operatrice con i trattamenti e quanto con la vendita
            # al banco, non un totale unico (richiesta 15/12).
            services_revenue=Sum("amount", filter=Q(line_type=SaleLine.LineType.SERVICE)),
            products_revenue=Sum("amount", filter=Q(line_type=SaleLine.LineType.PRODUCT)),
            sales_count=Count("sale", distinct=True),
        )
    )
    for row in rows:
        if row["month"] is None:
            continue
        totals[row["month"].strftime("%Y-%m")] = (
            row["revenue"] or Decimal("0"),
            row["sales_count"] or 0,
            row["services_revenue"] or Decimal("0"),
            row["products_revenue"] or Decimal("0"),
        )

    since = date_cls(first_year, first_month, 1)
    done = services_done_by_month(operator, since, location_ids)
    served = clients_by_month(operator, since, location_ids)
    series = []
    for y, m in month_starts:
        key = f"{y:04d}-{m:02d}"
        revenue, sales_count, services, products = totals.get(key, (Decimal("0"), 0, Decimal("0"), Decimal("0")))
        series.append({
            "month": key, "revenue": revenue, "sales_count": sales_count,
            "services_revenue": services, "products_revenue": products,
            "services_count": done.get(key, 0), "clients_count": served.get(key, 0),
        })
    return series


def served_clients(operator, q: str = "", location_ids=None) -> list[dict]:
    """Clienti serviti dall'operatrice (da appuntamenti passati) + storico vendite.

    `location_ids` (None = tutte): visite e speso di quelle sedi e quelli senza
    sede, come `performance_series`. Di un'operatrice che gira, chi vede solo
    Centro leggeva le clienti e gli incassi anche di Nord (04-04 della revisione
    del 22/12/2026).
    """
    qs = _past_visits(operator, location_ids)
    if q:
        qs = qs.filter(words_filter(q, "client__first_name", "client__last_name", "client__phone"))
    # Le visite sono i GIORNI (nel fuso del salone) con un appuntamento, come
    # nella scheda cliente (clients.services.visit_days): mani e piedi in
    # contemporanea sono due appuntamenti ma una visita.
    rows = (
        qs.values("client_id", "client__first_name", "client__last_name", "client__phone")
        .annotate(visits=Count(TruncDate("start"), distinct=True), last_visit=Max("start"))
        .order_by("-last_visit")
    )

    rows = list(rows)

    # Speso per cliente in UNA query raggruppata: prima era un aggregate per
    # riga, quindi seicento clienti serviti volevano seicentouna query e la
    # scheda dell'operatrice diventava inservibile proprio per chi lavora di più.
    spent_by_client: dict[int, Decimal] = {}
    if rows:
        spent_by_client = {
            item["sale__client_id"]: item["total"] or Decimal("0")
            for item in SaleLine.objects.filter(
                location_q(location_ids, "sale__location"),
                operator=operator, sale__client_id__in=[r["client_id"] for r in rows],
            )
            .values("sale__client_id")
            .annotate(total=Sum("amount"))
        }

    result = []
    for row in rows:
        total_spent = spent_by_client.get(row["client_id"], Decimal("0"))
        result.append(
            {
                "client_id": row["client_id"],
                "first_name": row["client__first_name"],
                "last_name": row["client__last_name"],
                "phone": row["client__phone"],
                "visits": row["visits"],
                "last_visit": row["last_visit"],
                "total_spent": total_spent,
            }
        )
    return result


def occupancy_series(operator, months: int = 6, location_ids=None) -> list[dict]:
    """Occupazione dell'operatrice mese per mese: minuti prenotati / minuti di turno.

    La stessa regola dell'occupazione del salone in Analisi
    (`insights.services`): al numeratore i minuti dei servizi che fa LEI (anche
    dentro la visita di una collega) negli stati che occupano la poltrona,
    l'intero mese compreso il prenotato dei giorni che vengono; al
    denominatore le sue finestre di turno da `shift_windows`, con assenze,
    orari del giorno e del centro. Un mese senza turni (prima dell'arrivo, o
    senza pattern) ha `occupancy_pct` null, non 0: «nessun dato» non è «vuota».

    `location_ids` (None = tutte), come Analisi per sede: al numeratore le
    visite di quelle sedi e quelle senza sede, al denominatore, per chi gira fra
    le sedi, i turni di quelle sedi (`insights.services._operator_shift_minutes`).
    Con la sede scelta in Performance incassi e servizi erano di quella sede e
    l'occupazione di tutte. Senza sedi, o senza turni legati a una sede, il
    conto è quello di prima.

    `operator` con turni, assenze e orari del giorno già letti: si guardano
    fino a 36 mesi di giorni.
    """
    # lazy: la regola è quella di Analisi, che a sua volta legge `shift_windows`
    # da apps.staff.services (i test la sostituiscono lì)
    from apps.insights.services import _OCCUPIED_STATUSES, _operator_shift_minutes

    months = min(max(1, int(months)), MAX_PERFORMANCE_MONTHS)
    places = sorted(location_ids) if location_ids is not None else None
    today = timezone.localdate()
    month_starts: list[date_cls] = []
    y, m = today.year, today.month
    for _ in range(months):
        month_starts.append(date_cls(y, m, 1))
        m -= 1
        if m == 0:
            m, y = 12, y - 1
    month_starts.reverse()

    booked = {
        row["month"].strftime("%Y-%m"): row["total"] or 0
        for row in (
            AppointmentService.objects.filter(
                operator=operator,
                appointment__status__in=_OCCUPIED_STATUSES,
                appointment__start__gte=day_bounds(month_starts[0])[0],
            )
            .filter(location_q(location_ids, "appointment__location"))
            .annotate(month=TruncMonth("appointment__start"))
            .values("month")
            .annotate(total=Sum("duration_min"))
        )
        if row["month"] is not None
    }

    series = []
    for first in month_starts:
        key = first.strftime("%Y-%m")
        next_month = date_cls(first.year + (first.month == 12), first.month % 12 + 1, 1)
        shift_min = 0
        day = first
        while day < next_month:
            shift_min += _operator_shift_minutes(operator, day, places)
            day += timedelta(days=1)
        booked_min = int(booked.get(key, 0))
        series.append({
            "month": key,
            "booked_min": booked_min,
            "shift_min": shift_min,
            # come `_safe_pct` di Analisi: una cifra decimale, al massimo 100
            "occupancy_pct": round(min(booked_min / shift_min * 100, 100.0), 1) if shift_min else None,
        })
    return series
