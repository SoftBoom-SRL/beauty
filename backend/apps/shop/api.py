"""Endpoint del negozio online: impostazioni, vetrina e ordini (dashboard), vetrina pubblica
e ordini della cliente (web app).

Solo il lato HTTP: permessi, appartenenza al salone, forma della risposta. Le
regole stanno in services.py (impostazioni, vetrina, disponibilità), orders.py
(carrello, stati, annullo e rimborso) e payments.py (eventi di Stripe).

Permessi: le impostazioni e i rimborsi sono del titolare (come Stripe e
l'annullo di una vendita in cassa); vetrina e ordini di chi ha la cassa
(`sales`). Pubblici e della cliente rispondono 404 se il negozio è chiuso.

Sedi: l'ordine è della sede in cui si ritira e a cui va la sua vendita. Chi è
limitato ad alcune sedi (`Membership.locations`) vede e tocca solo gli ordini
di quelle (più quelli senza sede), come le vendite della cassa: altrimenti la
lista del negozio mostrava incassi e clienti che lo storico cassa le nasconde.
Chi non ha sedi assegnate vede tutto, come prima.
"""

from django.db.models import Q
from django.utils import timezone
from ninja import File, Query, Router
from ninja.errors import HttpError
from ninja.files import UploadedFile

from apps.clients.search import words_filter
from apps.core.services import get_salon_by_slug
from apps.inventory.models import Product
from common import ratelimit
from common.auth import client_auth, staff_auth
from common.permissions import location_q, location_scope, require_owner, require_scope, visible_or_404
from common.schemas import OkOut
from common.utils import salon_get

from . import orders, presenters, services
from .models import ShopListing, ShopOrder
from .schemas import (
    ClientOrderOut,
    ListingIn,
    ListingOut,
    ListingUpdateIn,
    OrderListOut,
    OrderStatusIn,
    PublicListingOut,
    PublicShopOut,
    ShopCheckoutIn,
    ShopCheckoutOut,
    ShopOrderOut,
    ShopSettingsIn,
    ShopSettingsOut,
    ShowcaseOut,
)

router = Router(tags=["shop"])

# Stesso tetto del listino pubblico: la vetrina si legge a ogni apertura.
PUBLIC_MAX_PER_WINDOW = 120
PUBLIC_WINDOW_SECONDS = 300
# Link di pagamento al massimo così per cliente: ogni tentativo tiene i pezzi
# per mezz'ora, e un ciclo di richieste svuoterebbe la vetrina per tutte.
CHECKOUT_MAX_PER_WINDOW = 10
CHECKOUT_WINDOW_SECONDS = 600

# Gruppi della lista ordini.
STATUS_GROUPS = {
    # Chi aspetta qualcosa dal salone: pagati, pronti e spediti da evadere, e gli
    # annullati con i soldi ancora da restituire. Questi stavano solo fra i chiusi,
    # e il contatore non li diceva: se il rimborso automatico non riusciva, la
    # cliente aspettava i suoi soldi e nessuno lo vedeva (02-17 della revisione
    # del 22/12/2026).
    "open": Q(status__in=(ShopOrder.Status.PAID, ShopOrder.Status.READY, ShopOrder.Status.SHIPPED)) | orders.REFUND_DUE,
    "pending": Q(status=ShopOrder.Status.PENDING_PAYMENT),
    "done": Q(status=ShopOrder.Status.COMPLETED),
    "closed": Q(status__in=(ShopOrder.Status.CANCELLED, ShopOrder.Status.REFUNDED)),
}


# ---- Impostazioni (dashboard) -------------------------------------------------------


@router.get("/settings", auth=staff_auth, response=ShopSettingsOut)
def get_shop_settings(request):
    """Impostazioni del negozio online (chi ha la cassa le legge, il titolare le scrive)."""
    ctx = request.auth
    require_scope(ctx, "sales")
    return presenters.settings_out(ctx.salon, services.get_settings(ctx.salon))


@router.put("/settings", auth=staff_auth, response=ShopSettingsOut)
def put_shop_settings(request, data: ShopSettingsIn):
    """Accende/spegne il negozio e ne cambia consegne, spedizione, condizioni ed email
    (solo il titolare; solo i campi mandati). Accenderlo senza Stripe attivo → 400."""
    ctx = request.auth
    require_owner(ctx)
    shop_settings = services.update_settings(ctx.salon, data.dict(exclude_unset=True), actor=ctx.user)
    return presenters.settings_out(ctx.salon, shop_settings)


# ---- Vetrina (dashboard) ------------------------------------------------------------


@router.get("/showcase", auth=staff_auth, response=ShowcaseOut)
def showcase(request):
    """Gli id dei prodotti del magazzino in vetrina online: il segno nel Magazzino.
    Per tutto lo staff: solo id, nessun prezzo."""
    ctx = request.auth
    return {
        "enabled": services.get_settings(ctx.salon).enabled,
        "product_ids": services.showcase_product_ids(ctx.salon),
    }


@router.get("/listings", auth=staff_auth, response=list[ListingOut])
def list_listings(request):
    """I prodotti in vetrina, nell'ordine in cui li vede la cliente. `stock_qty` è la
    giacenza che vende il negozio: il totale del magazzino, o, con le giacenze per
    sede accese, quella della sede da cui scarica l'ordine online (la predefinita)."""
    ctx = request.auth
    require_scope(ctx, "sales")
    listings = list(ShopListing.objects.filter(salon=ctx.salon).select_related("product").order_by("order", "id"))
    return [presenters.listing_out(listing) for listing in services.with_shop_stock(ctx.salon, listings)]


@router.post("/listings", auth=staff_auth, response=ListingOut)
def create_listing(request, data: ListingIn):
    """Mette in vetrina un prodotto del magazzino (a rivendita o misto, attivo); 409 se c'è già."""
    ctx = request.auth
    require_scope(ctx, "sales")
    payload = data.dict(exclude_unset=True)
    product = salon_get(Product, ctx, payload.pop("product_id"))
    listing = services.create_listing(ctx.salon, product, payload, actor=ctx.user)
    return presenters.listing_out(listing)


@router.put("/listings/{int:listing_id}", auth=staff_auth, response=ListingOut)
def update_listing(request, listing_id: int, data: ListingUpdateIn):
    """Modifica titolo, descrizione, prezzo online, ordine o stato di un prodotto in vetrina."""
    ctx = request.auth
    require_scope(ctx, "sales")
    listing = salon_get(ShopListing.objects.select_related("product", "salon"), ctx, listing_id)
    listing = services.update_listing(listing, data.dict(exclude_unset=True), actor=ctx.user)
    return presenters.listing_out(listing)


@router.delete("/listings/{int:listing_id}", auth=staff_auth, response=OkOut)
def delete_listing(request, listing_id: int):
    """Toglie il prodotto dalla vetrina (il prodotto resta in magazzino)."""
    ctx = request.auth
    require_scope(ctx, "sales")
    listing = salon_get(ShopListing.objects.select_related("product", "salon"), ctx, listing_id)
    services.delete_listing(listing, actor=ctx.user)
    return {"ok": True}


@router.post("/listings/{int:listing_id}/image", auth=staff_auth, response=ListingOut)
def upload_listing_image(request, listing_id: int, image: UploadedFile = File(...)):
    """Foto del prodotto in vetrina (JPEG, PNG o WebP, fino a 3 MB)."""
    ctx = request.auth
    require_scope(ctx, "sales")
    listing = salon_get(ShopListing.objects.select_related("product", "salon"), ctx, listing_id)
    return presenters.listing_out(services.set_listing_image(listing, image, actor=ctx.user))


@router.delete("/listings/{int:listing_id}/image", auth=staff_auth, response=ListingOut)
def delete_listing_image(request, listing_id: int):
    """Toglie la foto del prodotto in vetrina (il file si cancella). Permesso «sales»;
    404 se l'articolo non è del salone."""
    ctx = request.auth
    require_scope(ctx, "sales")
    listing = salon_get(ShopListing.objects.select_related("product", "salon"), ctx, listing_id)
    return presenters.listing_out(services.remove_listing_image(listing, actor=ctx.user))


# ---- Ordini (dashboard) -------------------------------------------------------------


@router.get("/orders", auth=staff_auth, response=OrderListOut)
def list_orders(
    request,
    status: str = "",
    q: str = "",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Ordini del negozio, dal più recente. `status`: uno stato, oppure un gruppo —
    `open` (da evadere: pagati, pronti, spediti, e quelli annullati ancora da
    rimborsare, `refund_due`), `pending`, `done`, `closed` (annullati e rimborsati).
    `open_count` conta il gruppo `open`. `q` cerca per nome della cliente o numero."""
    ctx = request.auth
    require_scope(ctx, "sales")
    in_my_locations = location_q(location_scope(ctx))
    qs = ShopOrder.objects.filter(salon=ctx.salon).filter(in_my_locations)
    if status in STATUS_GROUPS:
        qs = qs.filter(STATUS_GROUPS[status])
    elif status:
        if status not in ShopOrder.Status.values:
            raise HttpError(400, "Stato non valido")
        qs = qs.filter(status=status)
    q = q.strip()
    if q:
        match = words_filter(q, "client__first_name", "client__last_name")
        if q.lstrip("#").isdecimal():  # non isdigit(): «²» passava, e int() rispondeva 500
            match |= Q(number=int(q.lstrip("#")))
        qs = qs.filter(match)
    count = qs.count()
    page = (
        qs.select_related("client", "client__contact_client", "location")
        .prefetch_related("lines")
        .order_by("-created_at", "-id")[offset:offset + limit]
    )
    now = timezone.now()
    open_count = ShopOrder.objects.filter(STATUS_GROUPS["open"], salon=ctx.salon).filter(in_my_locations).count()
    return {"items": [presenters.order_out(o, now=now) for o in page], "count": count, "open_count": open_count}


@router.get("/orders/{int:order_id}", auth=staff_auth, response=ShopOrderOut)
def get_order(request, order_id: int):
    """Un ordine del negozio con righe, cliente, stato, consegna e rimborso. Permesso
    «sales»; 404 se non è del salone o, per chi vede solo alcune sedi, di un'altra sede."""
    ctx = request.auth
    require_scope(ctx, "sales")
    order = salon_get(ShopOrder.objects.select_related("client"), ctx, order_id)
    return presenters.order_out(visible_or_404(ctx, order))  # 404 fuori dal salone o dalle sue sedi


@router.post("/orders/{int:order_id}/status", auth=staff_auth, response=ShopOrderOut)
def set_order_status(request, order_id: int, data: OrderStatusIn):
    """Pronto (`ready`), spedito (`shipped`, solo spedizioni, con il tracciamento) o
    completato/ritirato (`completed`). Pronto e spedito avvisano Yourang (`shop.order_*`)."""
    ctx = request.auth
    require_scope(ctx, "sales")
    visible_or_404(ctx, salon_get(ShopOrder, ctx, order_id))  # 404 fuori dal salone o dalle sue sedi
    order = orders.set_status(ctx.salon, order_id, data.status, tracking=data.tracking, actor=ctx.user)
    return presenters.order_out(order)


@router.post("/orders/{int:order_id}/cancel", auth=staff_auth, response=ShopOrderOut)
def cancel_order(request, order_id: int):
    """Annulla un ordine. Non pagato: si chiude (anche il link di pagamento). Pagato:
    rimborso intero su Stripe, merce di nuovo a magazzino e punti tolti — solo il
    titolare (403 per gli altri). La vendita si annulla come dalla cassa se il
    rimborso è nello stesso giorno del pagamento; in un giorno successivo resta nel
    giorno del pagamento e il rimborso è un'uscita nella cassa di oggi. 422 se la
    vendita non si può annullare, 400 se Stripe non rimborsa (e allora non cambia niente)."""
    ctx = request.auth
    require_scope(ctx, "sales")
    visible_or_404(ctx, salon_get(ShopOrder, ctx, order_id))  # 404 fuori dal salone o dalle sue sedi
    order = orders.cancel_order(ctx.salon, order_id, actor=ctx.user, can_refund=ctx.is_owner)
    order.refresh_from_db()
    return presenters.order_out(order)


# ---- Pubblici (web app, senza sessione) ---------------------------------------------


@router.get("/public/shop", response=PublicShopOut)
def public_shop(request, salon: str):
    """Il negozio del salone per la web app (consegne, spedizione, condizioni); 404 se
    il negozio è chiuso: allora la web app non mostra nessuna voce «Negozio»."""
    s = get_salon_by_slug(salon)
    ratelimit.enforce_public(request, s, "shop", PUBLIC_MAX_PER_WINDOW, PUBLIC_WINDOW_SECONDS)
    return presenters.public_shop_out(s, services.require_open(s))


@router.get("/public/products", response=list[PublicListingOut])
def public_products(request, salon: str):
    """La vetrina: prodotti attivi con prezzo e disponibilità (quelli senza un prezzo
    non ci sono: non si possono ordinare); 404 se il negozio è chiuso."""
    s = get_salon_by_slug(salon)
    ratelimit.enforce_public(request, s, "shop-products", PUBLIC_MAX_PER_WINDOW, PUBLIC_WINDOW_SECONDS)
    services.require_open(s)
    reserved = services.reserved_qty(s)
    return [presenters.public_listing_out(listing, reserved) for listing in services.public_listings(s)]


# ---- Della cliente (web app, con la sessione) ---------------------------------------


@router.get("/client/products", auth=client_auth, response=list[PublicListingOut])
def client_products(request):
    """La vetrina per la cliente collegata: come quella pubblica, ma i pezzi che tiene un
    suo ordine ancora da pagare risultano disponibili, perché li riprende il prossimo.
    404 se il negozio è chiuso."""
    ctx = request.auth
    services.require_open(ctx.salon)
    # Con quella pubblica, chi dalla pagina di Stripe tornava al carrello trovava
    # «Esaurito» l'ultimo pezzo che si teneva da sola, e «Paga» non partiva.
    reserved = services.reserved_qty(ctx.salon, except_client=ctx.client)
    return [presenters.public_listing_out(listing, reserved) for listing in services.public_listings(ctx.salon)]


@router.post("/client/checkout", auth=client_auth, response=ShopCheckoutOut)
def client_checkout(request, data: ShopCheckoutIn):
    """Dal carrello all'ordine e al link di Stripe Checkout. 404 negozio chiuso, 409
    prodotto non più in vendita o non abbastanza pezzi (il messaggio dice quanti ne
    restano), 422 carrello o indirizzo non validi. L'ordine diventa «pagato» solo
    quando Stripe lo conferma (webhook)."""
    ctx = request.auth
    ratelimit.enforce(
        f"shop-checkout:{ctx.salon.id}:{ctx.client.id}", CHECKOUT_MAX_PER_WINDOW, CHECKOUT_WINDOW_SECONDS,
        "Troppi tentativi di pagamento: riprova fra qualche minuto",
    )
    payload = data.dict()
    order = orders.create_order(
        ctx.salon, ctx.client,
        lines=payload["lines"], fulfilment=payload["fulfilment"], shipping=payload["shipping"],
        notes=payload["notes"], lang=ctx.client.lang,
    )
    order = orders.start_checkout(order)
    return {"order": presenters.client_order_out(order), "checkout_url": order.checkout_url}


def _client_orders(ctx):
    # Gli ordini mai pagati e chiusi (link scaduto, annullati prima del
    # pagamento) non sono acquisti: nella lista della cliente non servono.
    return (
        ShopOrder.objects.filter(salon=ctx.salon, client=ctx.client)
        .exclude(status=ShopOrder.Status.CANCELLED, paid_at__isnull=True)
        .prefetch_related("lines")
        .order_by("-created_at", "-id")
    )


@router.get("/client/orders", auth=client_auth, response=list[ClientOrderOut])
def client_orders(request):
    """I miei ordini (gli ultimi 50), dal più recente; quelli mai pagati e chiusi non ci sono."""
    ctx = request.auth
    now = timezone.now()
    return [presenters.client_order_out(o, now=now) for o in _client_orders(ctx)[:50]]


@router.get("/client/orders/{int:order_id}", auth=client_auth, response=ClientOrderOut)
def client_order(request, order_id: int):
    """Un ordine della cliente collegata (per tornare all'ordine dopo il pagamento);
    404 se non è suo."""
    ctx = request.auth
    order = ShopOrder.objects.filter(salon=ctx.salon, client=ctx.client, pk=order_id).first()
    if order is None:
        raise HttpError(404, "Ordine non trovato")
    return presenters.client_order_out(order)

