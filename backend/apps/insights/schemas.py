from datetime import date as date_type
from decimal import Decimal

from ninja import Schema


class ClientCategoryCount(Schema):
    category: str
    count: int


class KpisOut(Schema):
    revenue: Decimal
    gift_card_sold: Decimal = Decimal("0.00")
    # Pacchetti venduti nel periodo (righe «package»): già nel fatturato.
    package_sold: Decimal = Decimal("0.00")
    gift_card_redeemed: Decimal = Decimal("0.00")
    deposit_used: Decimal = Decimal("0.00")
    # Caparre entrate in cassa nel periodo: non sono fatturato (lo diventa il
    # conto del giorno della visita), ma sono denaro incassato.
    deposit_cashed: Decimal = Decimal("0.00")
    # Venduto del periodo non ancora pagato nel periodo (conti da saldare) e
    # saldi arrivati nel periodo per vendite di prima: già dentro `cash_in`.
    due_left: Decimal = Decimal("0.00")
    settled: Decimal = Decimal("0.00")
    # Abbuoni sulle vendite del periodo: venduto mai incassato, già fuori da `cash_in`.
    written_off: Decimal = Decimal("0.00")
    # Movimenti di cassa manuali del titolare (± «Rettifiche»), già dentro
    # `cash_in` come nella Cassa del giorno.
    adjustments: Decimal = Decimal("0.00")
    # Rimborsi fatti nel periodo su vendite di periodi prima (ordini online
    # rimborsati dopo il giorno del pagamento): denaro uscito, già tolto da `cash_in`.
    sale_refunded: Decimal = Decimal("0.00")
    cash_in: Decimal = Decimal("0.00")
    sales_count: int
    avg_ticket: Decimal
    retail_revenue: Decimal
    appointments_count: int
    noshow_rate: float
    cancel_rate: float
    occupancy_pct: float
    return_rate: float
    rebooking_rate: float
    new_clients: int
    returning_clients: int
    avg_frequency: float
    clients_by_category: list[ClientCategoryCount]


class RevenuePointOut(Schema):
    """Un punto dell'andamento: venduto e passaggi in cassa (vendite chiuse,
    senza le caparre) del giorno, della settimana o del mese."""

    date: date_type
    revenue: Decimal
    sales_count: int = 0


class CategoryRevenueOut(Schema):
    """Una voce del venduto. `kind`: service (una categoria di servizi, anche a
    zero), product (sempre presente), poi gift_card, package, membership e
    other solo se nel periodo hanno venduto qualcosa. `category_en` vuoto = la
    categoria non ha il nome inglese."""

    kind: str
    category: str
    category_en: str = ""
    revenue: Decimal


class WeekdayOccupancyOut(Schema):
    weekday: int
    # None = giorno senza capacità nel periodo (chiuso, nessun turno).
    occupancy_pct: float | None


class OperatorServicesOut(Schema):
    """I servizi svolti da un'operatrice nel periodo e il venduto delle sue righe servizio."""

    operator_id: int
    name: str
    count: int
    revenue: Decimal


class ServiceDoneOut(Schema):
    """Quante volte un servizio è stato svolto nel periodo e quanto ha venduto."""

    service_id: int
    name_it: str
    name_en: str = ""
    category: str = ""
    count: int
    revenue: Decimal


class ServicesDoneOut(Schema):
    """Servizi svolti nel periodo (righe di visite chiuse, anche senza incasso, dei
    soli trattamenti principali: gli aggiuntivi come la nail art non contano), per
    operatrice e per servizio, dal più svolto; `revenue` è il venduto delle righe
    servizio delle vendite del periodo, aggiuntivi compresi."""

    total: int
    revenue: Decimal
    by_operator: list[OperatorServicesOut]
    by_service: list[ServiceDoneOut]


class MethodTotalOut(Schema):
    """Il denaro di un metodo di pagamento nel periodo."""

    method: str  # cash | card | transfer | other | gift_card
    # Pagamenti arrivati nel periodo (saldi e caparre compresi).
    payments: Decimal
    # Movimenti di cassa manuali del titolare (± «Rettifiche»).
    adjustments: Decimal = Decimal("0.00")
    # Denaro restituito nel periodo: caparre e rimborsi di vendite di prima.
    refunds: Decimal = Decimal("0.00")
    # payments + adjustments − refunds
    net: Decimal


class PaymentMethodsOut(Schema):
    """Incassi del periodo per metodo di pagamento, con la regola della Cassa del giorno.

    Solo i metodi con qualcosa nel periodo. Le gift card sono pagamenti ma non
    denaro nuovo: `cash_in` (= «Incassato» della Cassa e dei KPI) è la somma dei
    `net` degli altri metodi, `gift_card_redeemed` quanto è stato pagato con le carte.
    """

    methods: list[MethodTotalOut]
    payments: Decimal
    adjustments: Decimal
    refunds: Decimal
    gift_card_redeemed: Decimal
    cash_in: Decimal


class LocationKpisOut(Schema):
    """I KPI principali di una sede nel periodo (i suoi dati più quelli senza sede)."""

    location_id: int
    name: str
    # Sede chiusa: compare solo nei periodi in cui ha lavorato.
    closed: bool = False
    revenue: Decimal
    cash_in: Decimal
    sales_count: int
    avg_ticket: Decimal
    appointments_count: int
    noshow_rate: float
    occupancy_pct: float
    new_clients: int


class UnassignedOut(Schema):
    """Vendite e visite del periodo senza sede: contate in ogni riga del confronto."""

    revenue: Decimal
    sales_count: int
    appointments_count: int


class LocationComparisonOut(Schema):
    locations: list[LocationKpisOut]
    unassigned: UnassignedOut


class AskIn(Schema):
    question: str
