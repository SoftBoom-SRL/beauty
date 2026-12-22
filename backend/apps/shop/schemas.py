from datetime import datetime
from decimal import Decimal
from typing import Optional

from ninja import Schema
from pydantic import Field

from common.money import MAX_MONEY

# ---- Impostazioni -----------------------------------------------------------------


class ShopSettingsIn(Schema):
    """Impostazioni del negozio online: si scrivono solo i campi mandati.

    `enabled` si accende solo con i pagamenti online attivi (Stripe collegato).
    `free_shipping_over: null` = la spedizione non è mai gratuita.
    """

    enabled: Optional[bool] = None
    pickup_enabled: Optional[bool] = None
    shipping_enabled: Optional[bool] = None
    shipping_cost: Optional[Decimal] = Field(None, ge=0, le=MAX_MONEY, max_digits=10, decimal_places=2)
    free_shipping_over: Optional[Decimal] = Field(None, ge=0, le=MAX_MONEY, max_digits=10, decimal_places=2)
    terms_it: Optional[str] = Field(None, max_length=5000)
    terms_en: Optional[str] = Field(None, max_length=5000)
    notify_email: Optional[str] = Field(None, max_length=254)


class ShopSettingsOut(Schema):
    """Impostazioni del negozio. `payments_ready`: Stripe collegato e attivo;
    `open`: le clienti vedono il negozio (acceso E pagamenti attivi)."""

    enabled: bool
    pickup_enabled: bool
    shipping_enabled: bool
    shipping_cost: Decimal
    free_shipping_over: Optional[Decimal] = None
    terms_it: str
    terms_en: str
    notify_email: str
    payments_ready: bool
    open: bool


# ---- Vetrina ----------------------------------------------------------------------


class ListingIn(Schema):
    """Un prodotto del magazzino in vetrina. Titoli e descrizioni vuoti = il nome del
    prodotto; `online_price` vuoto = il prezzo di vendita del prodotto."""

    product_id: int
    title_it: str = Field("", max_length=160)
    title_en: str = Field("", max_length=160)
    description_it: str = Field("", max_length=4000)
    description_en: str = Field("", max_length=4000)
    online_price: Optional[Decimal] = Field(None, ge=0, le=MAX_MONEY, max_digits=10, decimal_places=2)
    active: bool = True
    order: Optional[int] = Field(None, ge=0, le=100000)


class ListingUpdateIn(Schema):
    """Modifica di un prodotto in vetrina: solo i campi mandati (`online_price: null` = prezzo del prodotto)."""

    title_it: Optional[str] = Field(None, max_length=160)
    title_en: Optional[str] = Field(None, max_length=160)
    description_it: Optional[str] = Field(None, max_length=4000)
    description_en: Optional[str] = Field(None, max_length=4000)
    online_price: Optional[Decimal] = Field(None, ge=0, le=MAX_MONEY, max_digits=10, decimal_places=2)
    active: Optional[bool] = None
    order: Optional[int] = Field(None, ge=0, le=100000)


class ListingOut(Schema):
    """Prodotto in vetrina con i dati del magazzino (giacenza vera, prezzo di vendita)."""

    id: int
    product_id: int
    product_name: str
    brand: str = ""
    sku: str = ""
    product_active: bool
    usage: str
    sale_price: Decimal
    stock_qty: Decimal = Field(
        description=(
            "La giacenza che vende il negozio: il totale del magazzino o, con le giacenze per sede "
            "accese, quella della sede da cui scarica l'ordine online (la predefinita)"
        )
    )
    title_it: str
    title_en: str
    description_it: str
    description_en: str
    image_url: Optional[str] = None
    online_price: Optional[Decimal] = None
    # Il prezzo a cui si vende online (quello della vetrina o del prodotto).
    price: Decimal
    active: bool
    order: int


class ShowcaseOut(Schema):
    """I prodotti del magazzino in vetrina online (attivi), per il segno nel Magazzino."""

    enabled: bool
    product_ids: list[int]


class PublicShopOut(Schema):
    """Il negozio come lo vede la web app: consegne, spedizione, condizioni."""

    pickup_enabled: bool
    shipping_enabled: bool
    shipping_cost: Decimal
    free_shipping_over: Optional[Decimal] = None
    terms_it: str
    terms_en: str
    pickup_address: str = ""
    max_line_qty: int


class PublicListingOut(Schema):
    """Un prodotto in vetrina. `max_qty`: quanti se ne possono mettere nel carrello ora
    (la disponibilità, con un tetto per riga), non la giacenza."""

    id: int
    title_it: str
    title_en: str
    description_it: str
    description_en: str
    brand: str = ""
    image_url: Optional[str] = None
    price: Decimal
    in_stock: bool
    max_qty: int


# ---- Ordini -----------------------------------------------------------------------


class CartLineIn(Schema):
    listing_id: int
    qty: int = Field(..., ge=1, le=1000)


class ShippingIn(Schema):
    name: str = Field("", max_length=160)
    address: str = Field("", max_length=255)
    zip: str = Field("", max_length=20)
    city: str = Field("", max_length=120)
    province: str = Field("", max_length=60)
    phone: str = Field("", max_length=40)


# I nomi col prefisso del negozio servono: django-ninja chiama i componenti
# OpenAPI con il nome della classe, e `OrderOut`, `OrderLineOut`, `CheckoutIn`
# e `CheckoutOut` c'erano già per gli ordini ai fornitori e per il conto della
# cassa. Ne restava uno solo per nome, e /api/docs documentava il conto della
# cassa con la risposta del negozio.
class ShopCheckoutIn(Schema):
    """Il carrello della cliente: le righe, ritiro (`pickup`) o spedizione (`shipping`,
    con l'indirizzo). Prezzi e totale li calcola il server."""

    lines: list[CartLineIn] = Field(..., max_length=100)
    fulfilment: str = "pickup"
    shipping: Optional[ShippingIn] = None
    notes: str = Field("", max_length=500)


class ShopOrderLineOut(Schema):
    id: int
    listing_id: Optional[int] = None
    product_id: Optional[int] = None
    name: str
    qty: int
    unit_price: Decimal
    amount: Decimal


class ClientOrderOut(Schema):
    """Un ordine come lo vede la cliente. `checkout_url` solo finché si può ancora pagare."""

    id: int
    code: str
    status: str
    fulfilment: str
    shipping_name: str = ""
    shipping_address: str = ""
    shipping_zip: str = ""
    shipping_city: str = ""
    shipping_province: str = ""
    notes: str = ""
    tracking: str = ""
    subtotal: Decimal
    shipping_cost: Decimal
    total: Decimal
    cancel_reason: str = ""
    created_at: datetime
    paid_at: Optional[datetime] = None
    checkout_url: str = ""
    checkout_expires_at: Optional[datetime] = None
    lines: list[ShopOrderLineOut]


class ShopCheckoutOut(Schema):
    """L'ordine appena nato e il link di Stripe Checkout dove pagarlo."""

    order: ClientOrderOut
    checkout_url: str


class ShopOrderOut(ClientOrderOut):
    """Un ordine per la dashboard: con cliente, vendita collegata e stato del rimborso.
    `refund_due`: pagato su un ordine annullato o esaurito e non ancora restituito.
    `refunded_amount`: quanto è già tornato alla cliente, anche solo in parte (un
    rimborso parziale si fa dalla dashboard di Stripe, e l'ordine resta in piedi)."""

    client_id: Optional[int] = None
    client_name: str = ""
    client_phone: str = ""
    client_email: str = ""
    sale_id: Optional[int] = None
    refund_status: str = ""
    refund_due: bool = False
    refunded_amount: Decimal = Decimal("0.00")
    shipping_phone: str = ""
    ready_at: Optional[datetime] = None
    shipped_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    refunded_at: Optional[datetime] = None


class OrderListOut(Schema):
    items: list[ShopOrderOut]
    count: int
    # Ordini pagati ancora da evadere (pagati, pronti, spediti): il numerino del menu.
    open_count: int = 0


class OrderStatusIn(Schema):
    """Nuovo stato dato dal salone: `ready`, `shipped` (solo spedizioni) o `completed`."""

    status: str = Field(max_length=20)
    tracking: str = Field("", max_length=200)
