"""Endpoint KPI e analisi: al titolare e a chi ha il permesso «Analisi dati».

Lo scope `insights` si poteva assegnare dall'editor dei ruoli ma nessun
endpoint lo leggeva (require_owner ovunque): la Manager a cui la titolare dava
«Analisi dati» trovava «Funzione riservata al titolare».

Ogni endpoint accetta `location_id` (facoltativo): i numeri di quella sede, con
i dati senza sede, come l'agenda della sede. Senza, i numeri di tutto il salone
come sempre; chi vede solo alcune sedi ha quelli delle sue (403 per le altre).
"""

from django.utils.dateparse import parse_date
from ninja import Router
from ninja.errors import HttpError

from common.auth import staff_auth
from common.permissions import location_scope, require_scope

from .schemas import (
    AskIn,
    CategoryRevenueOut,
    KpisOut,
    LocationComparisonOut,
    PaymentMethodsOut,
    RevenuePointOut,
    ServicesDoneOut,
    WeekdayOccupancyOut,
)
from .services import (
    by_location,
    kpis,
    occupancy_by_weekday,
    payment_methods,
    revenue_by_category,
    revenue_series,
    services_done,
)

router = Router(tags=["insights"])


def _parse_date(raw: str | None):
    if not raw:
        return None
    try:
        # Una data ben scritta ma inesistente («2026-02-30») fa sollevare
        # ValueError a parse_date: era un 500.
        parsed = parse_date(raw)
    except ValueError:
        parsed = None
    if parsed is None:
        raise HttpError(400, "Data non valida: usa il formato YYYY-MM-DD")
    return parsed


def _period_dates(date, date_from, date_to):
    """Le tre date facoltative di ogni endpoint (giorno del periodo, inizio e fine
    dell'intervallo), lette in quest'ordine: la prima non valida risponde 400."""
    return _parse_date(date), _parse_date(date_from), _parse_date(date_to)


@router.get("/kpis", auth=staff_auth, response=KpisOut)
def get_kpis(
    request, period: str = "month", date: str | None = None, date_from: str | None = None,
    date_to: str | None = None, location_id: int | None = None,
):
    """I KPI del cruscotto nel periodo: venduto, incassato, visite, clienti, occupazione.

    `location_id` (facoltativo): i numeri di quella sede, con i dati senza sede;
    403 se chi chiede non vede quella sede. Senza, tutto il salone (chi vede solo
    alcune sedi: le sue). Periodo: `period` (month, quarter, year) con `date`, o
    l'intervallo `date_from`–`date_to`; 400 per una data non valida."""
    ctx = request.auth
    require_scope(ctx, "insights")
    return kpis(
        ctx.salon, period, *_period_dates(date, date_from, date_to),
        location_ids=location_scope(ctx, location_id),
    )


@router.get("/revenue-series", auth=staff_auth, response=list[RevenuePointOut])
def get_revenue_series(
    request, period: str = "month", granularity: str = "day", date: str | None = None,
    date_from: str | None = None, date_to: str | None = None, location_id: int | None = None,
):
    """Il venduto del periodo punto per punto, per giorno, settimana o mese
    (`granularity`: day, week, month; 400 altrimenti).

    `location_id` (facoltativo): i numeri di quella sede, con i dati senza sede;
    403 se chi chiede non vede quella sede. Senza, tutto il salone (chi vede solo
    alcune sedi: le sue). Periodo: `period` (month, quarter, year) con `date`, o
    l'intervallo `date_from`–`date_to`; 400 per una data non valida."""
    ctx = request.auth
    require_scope(ctx, "insights")
    return revenue_series(
        ctx.salon, period, granularity, *_period_dates(date, date_from, date_to),
        location_ids=location_scope(ctx, location_id),
    )


@router.get("/revenue-by-category", auth=staff_auth, response=list[CategoryRevenueOut])
def get_revenue_by_category(
    request, period: str = "month", date: str | None = None, date_from: str | None = None,
    date_to: str | None = None, location_id: int | None = None,
):
    """Il venduto del periodo voce per voce: le categorie di servizi, i prodotti,
    le gift card, i pacchetti, le Exclusive Card e «Altro» (servizi eliminati o
    senza categoria, mancate presentazioni, spedizioni). La somma delle voci è
    il `revenue` di `/kpis` per lo stesso periodo e la stessa sede.

    `location_id` (facoltativo): i numeri di quella sede, con i dati senza sede;
    403 se chi chiede non vede quella sede. Senza, tutto il salone (chi vede solo
    alcune sedi: le sue). Periodo: `period` (month, quarter, year) con `date`, o
    l'intervallo `date_from`–`date_to`; 400 per una data non valida."""
    ctx = request.auth
    require_scope(ctx, "insights")
    return revenue_by_category(
        ctx.salon, period, *_period_dates(date, date_from, date_to),
        location_ids=location_scope(ctx, location_id),
    )


@router.get("/occupancy-by-weekday", auth=staff_auth, response=list[WeekdayOccupancyOut])
def get_occupancy_by_weekday(
    request, period: str = "month", date: str | None = None, date_from: str | None = None,
    date_to: str | None = None, location_id: int | None = None,
):
    """L'occupazione dell'agenda nel periodo per giorno della settimana: minuti
    prenotati sui minuti di turno.

    `location_id` (facoltativo): i numeri di quella sede, con i dati senza sede;
    403 se chi chiede non vede quella sede. Senza, tutto il salone (chi vede solo
    alcune sedi: le sue). Periodo: `period` (month, quarter, year) con `date`, o
    l'intervallo `date_from`–`date_to`; 400 per una data non valida."""
    ctx = request.auth
    require_scope(ctx, "insights")
    return occupancy_by_weekday(
        ctx.salon, period, *_period_dates(date, date_from, date_to),
        location_ids=location_scope(ctx, location_id),
    )


@router.get("/services", auth=staff_auth, response=ServicesDoneOut)
def get_services_done(
    request, period: str = "month", date: str | None = None, date_from: str | None = None,
    date_to: str | None = None, location_id: int | None = None,
):
    """Servizi svolti nel periodo (righe di visite chiuse, anche senza incasso) per
    operatrice e per servizio, con il venduto delle righe servizio. Contano solo
    i trattamenti principali: un aggiuntivo (nail art, «Capelli lunghi +15'») non
    è un servizio svolto, ma il suo venduto sta nel venduto.

    `location_id` (facoltativo): i numeri di quella sede, con i dati senza sede;
    403 se chi chiede non vede quella sede. Senza, tutto il salone (chi vede solo
    alcune sedi: le sue). Periodo: `period` (month, quarter, year) con `date`, o
    l'intervallo `date_from`–`date_to`; 400 per una data non valida."""
    ctx = request.auth
    require_scope(ctx, "insights")
    return services_done(
        ctx.salon, period, *_period_dates(date, date_from, date_to),
        location_ids=location_scope(ctx, location_id),
    )


@router.get("/payment-methods", auth=staff_auth, response=PaymentMethodsOut)
def get_payment_methods(
    request, period: str = "month", date: str | None = None, date_from: str | None = None,
    date_to: str | None = None, location_id: int | None = None,
):
    """Incassi del periodo per metodo di pagamento (contanti, carta, bonifico, gift card,
    altro): pagamenti arrivati, rettifiche del titolare e rimborsi, metodo per metodo,
    con la regola della Cassa del giorno (`cash_in` è lo stesso «Incassato»).

    `location_id` (facoltativo): i numeri di quella sede, con i dati senza sede;
    403 se chi chiede non vede quella sede. Senza, tutto il salone (chi vede solo
    alcune sedi: le sue). Periodo: `period` (month, quarter, year) con `date`, o
    l'intervallo `date_from`–`date_to`; 400 per una data non valida."""
    ctx = request.auth
    require_scope(ctx, "insights")
    return payment_methods(
        ctx.salon, period, *_period_dates(date, date_from, date_to),
        location_ids=location_scope(ctx, location_id),
    )


@router.get("/by-location", auth=staff_auth, response=LocationComparisonOut)
def get_by_location(
    request, period: str = "month", date: str | None = None, date_from: str | None = None,
    date_to: str | None = None,
):
    """Confronto fra sedi: i KPI principali del periodo (venduto, incassato,
    passaggi in cassa, scontrino medio, visite chiuse, no-show, occupazione,
    clienti nuove) una riga per sede, ognuna con la regola del filtro per sede
    (i suoi dati più quelli senza sede, che `unassigned` quantifica). Chi vede
    solo alcune sedi ha le righe delle sue."""
    ctx = request.auth
    require_scope(ctx, "insights")
    return by_location(
        ctx.salon, period, *_period_dates(date, date_from, date_to),
        location_ids=location_scope(ctx, None),
    )


@router.post("/ask", auth=staff_auth)
def ask_youty(request, data: AskIn):
    require_scope(request.auth, "insights")
    raise HttpError(501, "Chiedi a Youty sarà disponibile nella fase 2")
