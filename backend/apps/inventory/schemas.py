from datetime import datetime
from decimal import Decimal
from typing import Optional

from ninja import Schema
from pydantic import Field

from common.media import signed_media_url
from common.money import MAX_MONEY
from common.permissions import allowed_location_ids, has_scope


# ---- Fornitori ---------------------------------------------------------------


class SupplierIn(Schema):
    # Testi lunghi al massimo quanto la colonna che li accoglie. Senza limite una
    # partita IVA come «IT01234567890 sede di Milano» arrivava intatta a
    # PostgreSQL, che rifiutava la riga: 500 invece di un errore che dice quale
    # campo correggere (bug sospetti del 24/09, voce 21). `order_method` lo
    # controlla l'endpoint contro le scelte del modello (400).
    name: str = Field(max_length=120)
    email: str = Field("", max_length=254)
    phone: str = Field("", max_length=40)
    order_method: str = "email"
    address: str = Field("", max_length=255)
    vat_number: str = Field("", max_length=20)
    sdi_pec: str = Field("", max_length=120)
    notes: str = ""


class SupplierOut(Schema):
    id: int
    name: str
    email: str
    phone: str
    order_method: str
    address: str
    vat_number: str
    sdi_pec: str
    notes: str


# ---- Categorie ---------------------------------------------------------------


# Il prefisso dell'app serve: django-ninja chiama i componenti OpenAPI con il
# nome della classe, e le `CategoryIn`/`CategoryOut` di magazzino, listino ed
# etichette si sovrascrivevano. Ne restava una sola, quella del magazzino, e
# le altre due risultavano documentate con i suoi campi (voce 24 dei bug
# sospetti del 24/09).
class ProductCategoryIn(Schema):
    name: str = Field(max_length=120)  # come la colonna: più lungo, su PostgreSQL era un 500
    order: int = 0
    color: Optional[str] = None


class ProductCategoryOut(Schema):
    id: int
    name: str
    order: int
    color: str


# ---- Prodotti ----------------------------------------------------------------


class ProductIn(Schema):
    # Come per i fornitori, testi lunghi quanto le colonne (voce 21). Sconto e
    # aliquota IVA sono percentuali in colonne senza segno: un -5 violava il
    # vincolo ≥ 0 anche su SQLite (500), un 40000 usciva dallo smallint di
    # PostgreSQL, un 150 finiva in archivio. Importi e quantità stanno in colonne
    # numeric(10,2): oltre i cento milioni, anche in negativo, PostgreSQL rifiuta
    # la riga. Il minimo è quello della colonna: vietare i negativi (oggi si
    # salvano) sarebbe un'altra scelta.
    name: str = Field(max_length=160)
    sku: str = Field("", max_length=60)
    brand: str = Field("", max_length=120)
    category_id: Optional[int] = None
    usage: str = "retail"
    package_unit: str = Field("", max_length=20)
    package_qty: Decimal = Field(Decimal("1"), ge=-MAX_MONEY, le=MAX_MONEY)
    supplier_id: int
    purchase_price: Decimal = Field(Decimal("0"), ge=-MAX_MONEY, le=MAX_MONEY)
    purchase_discount_pct: int = Field(0, ge=0, le=100)
    sale_price: Decimal = Field(Decimal("0"), ge=-MAX_MONEY, le=MAX_MONEY)
    vat_rate: int = Field(22, ge=0, le=100)
    min_threshold: Decimal = Field(Decimal("0"), ge=-MAX_MONEY, le=MAX_MONEY)
    reorder_qty: Decimal = Field(Decimal("0"), ge=-MAX_MONEY, le=MAX_MONEY)
    active: bool = True


class StockLevelOut(Schema):
    """La giacenza di una sede (solo con le giacenze per sede accese).

    `min_threshold` null = vale la scorta minima del prodotto; `stock_state`
    è calcolato con la soglia che vale per la sede. Una sede che non compare
    ha giacenza zero.
    """

    location_id: int
    location_name: str
    qty: Decimal
    min_threshold: Optional[Decimal] = None
    stock_state: str


class ProductOut(Schema):
    """Un prodotto del magazzino. `stock_qty` è la giacenza totale del salone.

    `stock_levels`: con le giacenze per sede accese, la giacenza di ogni sede
    che chi chiama vede (chi è limitato ad alcune sedi vede solo le sue; il
    totale resta visibile a tutti); spente, è vuoto.
    """

    id: int
    name: str
    sku: str
    brand: str
    category_id: Optional[int] = None
    category_name: Optional[str] = None
    usage: str
    package_unit: str
    package_qty: Decimal
    supplier_id: int
    supplier_name: str
    purchase_price: Decimal
    purchase_discount_pct: int
    sale_price: Decimal
    vat_rate: int
    stock_qty: Decimal
    min_threshold: Decimal
    reorder_qty: Decimal
    stock_state: str
    active: bool
    stock_levels: list[StockLevelOut] = []

    @staticmethod
    def resolve_category_name(obj):
        return obj.category.name if obj.category_id else None

    @staticmethod
    def resolve_stock_levels(obj, context=None):
        from .locations import effective_threshold, level_state

        auth = getattr((context or {}).get("request"), "auth", None)
        allowed = allowed_location_ids(auth) if auth is not None else None
        out = []
        for level in obj.stock_levels.all():
            if allowed is not None and level.location_id not in allowed:
                continue
            if level.location.closed_at is not None:
                continue  # sede chiusa: la sua merce è passata alla predefinita
            out.append({
                "location_id": level.location_id,
                "location_name": level.location.name,
                "qty": level.qty,
                "min_threshold": level.min_threshold,
                "stock_state": level_state(level.qty, effective_threshold(level, obj)),
            })
        return out

    @staticmethod
    def resolve_supplier_name(obj):
        return obj.supplier.name


class ProductLoadIn(Schema):
    """Body form-data del carico (l'eventuale fattura viaggia come file).

    `location_id`: la sede in cui entra la merce, obbligatoria con le giacenze
    per sede accese (422 senza); spente, non conta.
    """

    qty: Decimal
    reason: str = Field("", max_length=255)  # come la colonna del movimento
    location_id: Optional[int] = None


class ProductUnloadIn(Schema):
    """Scarico a mano. Con le giacenze per sede accese `location_id` (la sede da
    cui esce la merce) è obbligatoria, e la causale `transfer` vuole anche
    `to_location_id`: la merce passa da una sede all'altra e il totale non cambia.
    Spente, le due sedi non contano e `transfer` scarica come sempre."""

    qty: Decimal
    kind: str  # internal_use / adjustment / transfer
    reason: str = Field("", max_length=255)  # come la colonna del movimento
    operator_id: Optional[int] = None
    location_id: Optional[int] = None
    to_location_id: Optional[int] = None


class StockLevelThresholdIn(Schema):
    """La scorta minima di una sede; null = quella del prodotto (il campo va mandato)."""

    # numeric(10,2) come la colonna; una scorta minima negativa non ha senso.
    # Obbligatorio anche se può essere null: un corpo vuoto non deve azzerare
    # la soglia scritta dal titolare.
    min_threshold: Optional[Decimal] = Field(..., ge=0, le=MAX_MONEY)


class LocationStockSettingsIn(Schema):
    """Accende o spegne le giacenze per sede."""

    enabled: bool


class LocationStockSettingsOut(Schema):
    """Le giacenze per sede: accese o no (spente di serie), quante sedi ha il
    salone (si accendono solo con più di una) e la sede predefinita, quella in
    cui va la giacenza di oggi all'accensione."""

    enabled: bool
    locations_count: int
    default_location_id: Optional[int] = None


class CsvRowIn(Schema):
    # Prodotto scelto dall'elenco o abbinato dalla dashboard (C7): se c'è
    # identifica il prodotto (del salone) e vince su SKU e nome.
    product_id: Optional[int] = None
    name: str = ""
    sku: str = ""
    qty: Decimal
    supplier_id: Optional[int] = None


class LoadCsvIn(Schema):
    rows: list[CsvRowIn]
    supplier_id: Optional[int] = None
    # La sede in cui entra la merce: obbligatoria con le giacenze per sede accese.
    location_id: Optional[int] = None


class CsvRowResultOut(Schema):
    row: int
    product_id: Optional[int] = None
    name: str = ""
    status: str  # loaded / created / error
    error: str = ""


class LoadCsvOut(Schema):
    results: list[CsvRowResultOut]
    loaded: int
    created: int
    errors: int


# ---- Movimenti ---------------------------------------------------------------


class MovementOut(Schema):
    id: int
    product_id: int
    product_name: str
    kind: str
    qty: Decimal
    reason: str
    sale_id: Optional[int] = None
    order_id: Optional[int] = None
    invoice_url: Optional[str] = None
    author_name: str = ""
    operator_name: str = ""
    # La sede del movimento: solo con le giacenze per sede accese, altrimenti null.
    location_id: Optional[int] = None
    location_name: str = ""
    created_at: datetime

    @staticmethod
    def resolve_product_name(obj):
        return obj.product.name

    @staticmethod
    def resolve_location_name(obj):
        return obj.location.name if obj.location_id else ""

    @staticmethod
    def resolve_invoice_url(obj, context=None):
        if not obj.invoice:
            return None
        # La fattura del fornitore (prezzi d'acquisto, sconti, condizioni) è un
        # documento di cassa: il link firmato solo al titolare e a chi ha
        # «sales», come gli incassi. Prima bastava l'accesso al magazzino
        # (10-09). Senza un contesto di richiesta non si espone nulla.
        auth = getattr((context or {}).get("request"), "auth", None)
        if auth is None or not has_scope(auth, "sales"):
            return None
        # `inventory/invoices/` è un prefisso riservato in common/media.py: senza
        # token firmato la vista /media/ risponde 403 e il link della fattura
        # nello storico di magazzino non apriva mai nulla.
        return signed_media_url(obj.invoice)

    @staticmethod
    def resolve_author_name(obj):
        if not obj.author:
            return ""
        return obj.author.get_full_name() or obj.author.email

    @staticmethod
    def resolve_operator_name(obj):
        op = obj.operator
        if not op:
            return ""
        return op.full_name


# ---- Ordini ------------------------------------------------------------------


class OrderLineOut(Schema):
    id: int
    product_id: int
    product_name: str
    sku: str = ""
    qty_ordered: Decimal
    qty_received: Decimal

    @staticmethod
    def resolve_product_name(obj):
        return obj.product.name

    @staticmethod
    def resolve_sku(obj):
        return obj.product.sku


class OrderOut(Schema):
    id: int
    supplier_id: int
    supplier_name: str
    status: str
    sent_method: str
    sent_at: Optional[datetime] = None
    created_at: datetime
    lines: list[OrderLineOut]

    @staticmethod
    def resolve_supplier_name(obj):
        return obj.supplier.name

    @staticmethod
    def resolve_lines(obj):
        return list(obj.lines.all())


class OrderLineUpdateIn(Schema):
    id: int
    # numeric(10,2): più grande, su PostgreSQL era un 500. Zero o meno toglie la riga.
    qty_ordered: Decimal = Field(le=MAX_MONEY)


class OrderUpdateIn(Schema):
    lines: list[OrderLineUpdateIn]


class OrderSendIn(Schema):
    method: str = ""  # default: order_method del fornitore


class OrderReceiveLineIn(Schema):
    id: int
    # numeric(10,2), come la quantità ordinata; sotto zero risponde receive_order (422).
    qty_received: Decimal = Field(le=MAX_MONEY)


class OrderReceiveIn(Schema):
    lines: list[OrderReceiveLineIn]
    # La sede in cui entra la merce: obbligatoria con le giacenze per sede accese.
    location_id: Optional[int] = None


class DiscrepancyOut(Schema):
    line_id: int
    product_id: int
    product_name: str
    qty_ordered: Decimal
    qty_received: Decimal
    delta: Decimal


class OrderReceiveOut(Schema):
    order: OrderOut
    discrepancies: list[DiscrepancyOut]


# ---- Avvisi di sotto scorta --------------------------------------------------


class StockAlertSettingsIn(Schema):
    """Email degli avvisi di sotto scorta: accesa o spenta, e a chi.

    `recipients` vuoto = le email dei titolari del salone.
    """

    email_enabled: bool = False
    recipients: list[str] = Field(default_factory=list, max_length=5)


class StockAlertSettingsOut(Schema):
    """Le impostazioni degli avvisi di sotto scorta (spente se il titolare non le ha mai toccate).

    `owner_emails`: dove va l'email se `recipients` è vuoto; `email_available`:
    il server ha un servizio email configurato (senza, le email non partono).
    """

    email_enabled: bool
    recipients: list[str]
    owner_emails: list[str]
    email_available: bool
