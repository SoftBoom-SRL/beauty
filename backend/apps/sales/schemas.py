from datetime import date as date_type, datetime
from decimal import Decimal
from typing import Literal, Optional

from ninja import Schema
from pydantic import Field

from apps.marketing.gift_cards import MAX_SESSIONS
from common.money import MAX_MONEY
from common.schemas import SentOnceIn

# Visite in più in un conto unico: mani e piedi, magari una piega. Un tetto di
# sanità, come quelli sulle righe: nessuna cliente ne fa dieci in un giorno.
MAX_EXTRA_VISITS = 10

# ---- Input -------------------------------------------------------------------


class SaleLineIn(Schema):
    line_type: str  # service | product | gift_card | package
    service_id: Optional[int] = None
    product_id: Optional[int] = None
    # Riga «package»: il pacchetto di listino venduto. Senza prezzo vale il suo
    # prezzo di listino; crea le sedute della cliente (una carta per servizio).
    package_id: Optional[int] = None
    qty: int = Field(1, ge=1)
    unit_price: Optional[Decimal] = Field(None, ge=0)
    discount_pct: int = Field(0, ge=0, le=100)
    is_gift: bool = False
    # vendita gift card (POS): valore della card + destinatario opzionale
    value: Optional[Decimal] = Field(None, gt=0)
    recipient_name: str = ""
    # Gift card «a trattamento»: il servizio che copre e quante sedute (il
    # valore è il prezzo di tutte). `kind`: «gift» (regalo, di serie) o
    # «prepaid» (trattamento pagato in anticipo dalla cliente stessa, che ne è
    # la destinataria: serve la cliente).
    gift_service_id: Optional[int] = None
    sessions: int = Field(1, ge=1, le=MAX_SESSIONS)
    kind: Optional[str] = None


class BlockIn(Schema):
    operator_id: Optional[int] = None
    lines: list[SaleLineIn]


class PaymentIn(Schema):
    method: str  # cash | card | other | gift_card
    amount: Decimal = Field(..., ge=0)  # niente pagamenti negativi: un reso è un altro flusso
    gift_card_code: str = ""
    # Gift card a sedute (pacchetto, trattamenti già pagati): quante sedute
    # scala questo pagamento, una per riga del servizio coperta nel conto.
    sessions: int = Field(1, ge=1, le=MAX_SESSIONS)


class SaleIn(Schema):
    blocks: list[BlockIn]
    payments: list[PaymentIn]
    # Buono sconto presentato al banco: facoltativo. Vuoto = conto come prima.
    coupon_code: str = ""
    # Vero = la cliente paga ora meno del dovuto e il resto resta da saldare
    # (`Sale.amount_due`, poi POST /{id}/settle). Serve la cliente; pagare più
    # del dovuto resta un errore.
    leave_due: bool = False
    # Vero = la cliente paga meno del dovuto e la differenza è abbuonata
    # (arrotondamento, omaggio): il conto si chiude senza niente da saldare e
    # la differenza resta scritta sulla vendita (`written_off`). Non è un
    # incasso: la cassa del giorno non la conta. Non serve la cliente.
    write_off: bool = False
    # Falso = incasso registrato senza scontrino fiscale (`Sale.receipt_issued`).
    receipt_issued: bool = True


class CheckoutIn(SaleIn):
    # Conto unico: altre visite della STESSA cliente nello STESSO giorno, non
    # annullate e non ancora incassate, chiuse con questa vendita. Le loro
    # righe arrivano nei blocchi come quelle della visita principale.
    extra_appointment_ids: list[int] = Field(default_factory=list, max_length=MAX_EXTRA_VISITS)


class PosIn(SaleIn, SentOnceIn):
    client_id: Optional[int] = None
    # La sede in cui si vende (facoltativa): senza, la vendita resta senza sede,
    # com'era, e la vedono tutte le sedi. Chi ne vede solo alcune vende nella
    # sua, se è una sola, altrimenti deve dirla (400).
    location_id: Optional[int] = None


class SettleIn(SentOnceIn):
    """Pagamento (anche parziale) di quanto resta da saldare su una vendita."""

    payments: list[PaymentIn] = Field(..., min_length=1)
    # La sede che incassa: un conto lasciato aperto in una sede si salda in
    # qualunque altra, e il denaro entra nella cassa di quella. Senza, vale la
    # sede della vendita (o l'unica sede di chi chiama, se quella non la vede).
    location_id: Optional[int] = None


# ---- Output ------------------------------------------------------------------


class SaleLineOut(Schema):
    id: int
    line_type: str
    operator_id: Optional[int] = None
    operator_name: str = ""
    service_id: Optional[int] = None
    service_name: str = ""
    product_id: Optional[int] = None
    product_name: str = ""
    package_id: Optional[int] = None
    package_name: str = ""
    gift_card_code: Optional[str] = None
    qty: int
    unit_price: Decimal
    discount_pct: int
    is_gift: bool
    # Già al netto della quota di buono sconto della riga (`coupon_share`).
    amount: Decimal
    coupon_share: Decimal = Decimal("0.00")


class PaymentOut(Schema):
    id: int
    method: str
    amount: Decimal
    gift_card_code: Optional[str] = None
    # Quando è arrivato il denaro: per un saldo pagato dopo è il giorno del saldo.
    created_at: Optional[datetime] = None
    # La sede che ha incassato, solo quando non è quella della vendita.
    location_id: Optional[int] = None


class SaleOut(Schema):
    id: int
    kind: str
    appointment_id: Optional[int] = None
    # Vendita-caparra: l'appuntamento di cui è l'anticipo (vedi reports.sales_history).
    deposit_appointment_id: Optional[int] = None
    client_id: Optional[int] = None
    client_name: str = ""
    location_id: Optional[int] = None
    total: Decimal
    coupon_discount: Decimal = Decimal("0.00")
    deposit_deducted: Decimal
    # Quanto la cliente deve ancora su questo conto (0 = saldato).
    amount_due: Decimal = Decimal("0.00")
    # Abbuono: la parte del conto lasciata perdere chiudendolo (non incassata).
    written_off: Decimal = Decimal("0.00")
    receipt_issued: bool = True
    created_at: datetime


class RegisterPaymentOut(PaymentOut):
    sale_id: int
    kind: str
    client_id: Optional[int] = None
    client_name: str = ""
    receipt_issued: bool = True
    is_settlement: bool = False
    is_deposit: bool = False


class CashMovementOut(Schema):
    """Un movimento di cassa manuale del titolare (voce «Rettifiche» della cassa)."""

    id: int
    day: date_type
    # Positivo = denaro entrato, negativo = denaro uscito.
    amount: Decimal
    method: str
    reason: str
    location_id: Optional[int] = None
    created_by_name: str = ""
    created_at: datetime


class SaleRefundOut(Schema):
    """Rimborso di una vendita di un giorno precedente: denaro uscito il giorno di `created_at`."""

    id: int
    sale_id: Optional[int] = None
    amount: Decimal
    method: str
    reason: str = ""
    client_name: str = ""
    location_id: Optional[int] = None
    created_at: datetime


class DayRegisterOut(Schema):
    """La cassa di un giorno: i pagamenti arrivati e i loro totali."""

    date: date_type
    sold: Decimal
    cash_in: Decimal
    due_left: Decimal
    by_method: dict[str, Decimal]
    receipt: Decimal
    no_receipt: Decimal
    refunded: Decimal
    payments: list[RegisterPaymentOut]
    # Movimenti di cassa manuali del titolare in quel giorno: il totale (già
    # dentro `cash_in`), i totali per metodo (fuori da `by_method`, che resta
    # dei soli pagamenti) e l'elenco. Senza movimenti 0, {} e [].
    adjustments: Decimal = Decimal("0.00")
    adjustments_by_method: dict[str, Decimal] = {}
    movements: list[CashMovementOut] = []
    # Rimborsi fatti quel giorno su vendite di giorni prima (ordini online
    # rimborsati dopo il giorno del pagamento): denaro uscito, già tolto da
    # `cash_in`, fuori da `by_method`. Senza rimborsi 0, {} e [].
    sale_refunded: Decimal = Decimal("0.00")
    sale_refunds_by_method: dict[str, Decimal] = {}
    refunds: list[SaleRefundOut] = []


class OnlineOrderRefOut(Schema):
    """L'ordine del negozio online da cui nasce una vendita."""

    id: int
    code: str
    status: str


class SaleDetailOut(SaleOut):
    lines: list[SaleLineOut]
    payments: list[PaymentOut]
    # Perché i pagamenti non si possono rettificare (`POST /{id}/correct-payments`,
    # solo il titolare); vuoto = si può. `corrected`: rettificati almeno una volta.
    correction_blocker: str = ""
    corrected: bool = False
    # Conto unico: le altre visite chiuse con questa vendita (oltre ad `appointment_id`).
    covered_appointment_ids: list[int] = []
    # Perché il conto non si può annullare dalla cassa (`POST /{id}/void`);
    # vuoto = si può (solo il titolare).
    void_blocker: str = ""
    # La vendita di un ordine del negozio online (apps.shop): {id, code, status}.
    online_order: Optional[OnlineOrderRefOut] = None
    # I rimborsi della vendita fatti in un giorno successivo (vedi SaleRefundOut),
    # dal primo; senza rimborsi [].
    refunds: list[SaleRefundOut] = []


class VoidOut(Schema):
    """Vendita annullata: l'id che aveva, il totale e le visite tornate da incassare.

    `overlapping_appointment_ids`: quelle, fra le riaperte, che erano state tolte
    dall'agenda e il cui posto intanto è di un'altra cliente (tornano `forced`)."""

    sale_id: int
    total: Decimal
    reopened_appointment_ids: list[int]
    overlapping_appointment_ids: list[int] = []


class OperatorBreakdownOut(Schema):
    operator_id: Optional[int] = None
    operator_name: str
    amount: Decimal


class CheckoutOut(Schema):
    sale: SaleDetailOut
    breakdown: list[OperatorBreakdownOut]


class SalesKpiOut(Schema):
    revenue: Decimal
    count: int
    items_count: int
    # Quanto resta da saldare sulle vendite del filtro corrente.
    due_total: Decimal = Decimal("0.00")


class SaleListOut(Schema):
    count: int
    kpi: SalesKpiOut
    items: list[SaleOut]


class ClientDuesOut(Schema):
    """I conti ancora da saldare di una cliente, dal più vecchio."""

    client_id: int
    amount_due: Decimal
    sales: list[SaleOut]


class TodaySummaryOut(Schema):
    total: Decimal
    count: int
    checkout_total: Decimal
    pos_total: Decimal
    gift_card_sold: Decimal = Decimal("0.00")
    # Pacchetti venduti oggi (righe «package»): sono già nel venduto.
    package_sold: Decimal = Decimal("0.00")
    gift_card_redeemed: Decimal = Decimal("0.00")
    deposit_used: Decimal = Decimal("0.00")
    # Caparre arrivate oggi: denaro in cassa, ma non venduto di oggi.
    deposit_cashed: Decimal = Decimal("0.00")
    # Caparre restituite oggi: denaro uscito, già tolto da `cash_in`.
    deposit_refunded: Decimal = Decimal("0.00")
    # Parte del venduto di oggi lasciata da saldare: non è entrata, già tolta da `cash_in`.
    due_left: Decimal = Decimal("0.00")
    # Saldi arrivati oggi per conti di giorni precedenti: entrati, già in `cash_in`.
    settled: Decimal = Decimal("0.00")
    # Abbuoni sul venduto di oggi: mai entrati, già tolti da `cash_in`.
    written_off: Decimal = Decimal("0.00")
    # Movimenti di cassa manuali del titolare di oggi (± «Rettifiche»): già in `cash_in`.
    adjustments: Decimal = Decimal("0.00")
    # Rimborsi fatti oggi su vendite di giorni prima: denaro uscito, già tolto da `cash_in`.
    sale_refunded: Decimal = Decimal("0.00")
    cash_in: Decimal = Decimal("0.00")


class ChargeNoShowOut(Schema):
    ok: bool = True
    payment_intent_id: str
    amount: Decimal


class SetupIntentOut(Schema):
    setup_intent_id: str
    client_secret: Optional[str] = None


class StripeConnectStatusOut(Schema):
    available: bool           # la piattaforma ha la chiave Stripe: si può collegare
    oauth_available: bool = False  # si può collegare un account già esistente (client id OAuth)
    payments_enabled: bool    # si possono creare link di pagamento (account del salone attivo)
    # none | incomplete (dati da finire su Stripe) | pending (Stripe verifica) | active
    state: str = "none"
    connected: bool           # account attivo
    account_id: str = ""
    connected_at: Optional[datetime] = None


class StripeConnectStartIn(Schema):
    # create: il portale crea l'account e il titolare lo completa su Stripe;
    # existing: collega un account che il titolare ha già (OAuth).
    mode: Literal["create", "existing"] = "create"


class StripeConnectStartOut(Schema):
    url: str


class StripeConnectCallbackIn(Schema):
    # Solo l'OAuth torna con code e state; l'onboarding di Stripe torna senza niente.
    code: str = ""
    state: str = ""


class DepositLinkOut(Schema):
    url: str
    amount: Decimal
    due_at: Optional[datetime] = None


# ---- Note di vendita ---------------------------------------------------------


class SalesNoteIn(Schema):
    """Una vendita annotata a mano: chi, quanto, quando."""

    operator_id: Optional[int] = None
    label: str = Field("", max_length=200)
    amount: Decimal = Field(..., gt=0)
    # Senza data vale oggi (nel fuso del salone).
    sold_on: Optional[date_type] = None


class SalesNoteOut(Schema):
    id: int
    operator_id: Optional[int] = None
    operator_name: str
    label: str
    amount: Decimal
    sold_on: date_type
    created_at: datetime


class SalesNoteOperatorTotalOut(Schema):
    name: str
    total: Decimal
    count: int


class SalesNotesOut(Schema):
    """Le note di un mese con il totale: `total` è la somma di `items`."""

    month: str
    total: Decimal
    by_operator: list[SalesNoteOperatorTotalOut]
    items: list[SalesNoteOut]


# ---- Rettifiche di cassa (titolare) ------------------------------------------


class CorrectionPaymentIn(Schema):
    """Una riga dei pagamenti corretti: metodo di cassa e importo."""

    method: str  # cash | card | transfer | other (le gift card non si toccano)
    amount: Decimal = Field(..., gt=0, le=MAX_MONEY)


class CorrectPaymentsIn(Schema):
    """Metodo o ripartizione corretti dei pagamenti di una vendita chiusa.

    `payments` sostituisce i pagamenti `payment_ids` (di serie tutti quelli in
    contanti, carta, bonifico o altro, che devono essere dello stesso giorno) e
    deve sommare quanto loro: il totale incassato non cambia.
    """

    payments: list[CorrectionPaymentIn] = Field(..., min_length=1, max_length=10)
    payment_ids: list[int] = Field(default_factory=list, max_length=50)
    reason: str = Field(..., max_length=300)


class CashMovementIn(SentOnceIn):
    """Movimento di cassa manuale: denaro entrato (+) o uscito (−) fuori da una vendita."""

    amount: Decimal = Field(..., ge=-MAX_MONEY, le=MAX_MONEY)
    method: str  # cash | card | transfer | other
    reason: str = Field(..., max_length=300)
    # Il giorno della cassa (di serie oggi, nel fuso del salone); non nel futuro.
    day: Optional[date_type] = None
    location_id: Optional[int] = None


class CorrectionOut(Schema):
    """Una rettifica del registro: chi, quando, perché, e la fotografia di prima e dopo.

    `kind` payments: `before`/`after` = {sale_id, day, payments:[{id, method,
    amount, at}]}; movement: `after` = {adjustment_id, day, amount, method,
    location_id}.
    """

    id: int
    kind: str
    sale_id: Optional[int] = None
    adjustment_id: Optional[int] = None
    day: Optional[date_type] = None
    before: dict
    after: dict
    reason: str
    actor_name: str = ""
    created_at: datetime


class CorrectionListOut(Schema):
    count: int
    items: list[CorrectionOut]
