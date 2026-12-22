"""Regole del negozio online: impostazioni, vetrina e disponibilità.

Gli ordini (carrello → pagamento → stati → annullo) stanno in orders.py, gli
eventi di Stripe in payments.py, la forma delle risposte in presenters.py.

«Aperto» vuol dire due cose insieme: il titolare l'ha acceso E i pagamenti
online del salone sono attivi (Stripe collegato). Un negozio acceso ma senza
Stripe per le clienti non esiste: endpoint pubblici e della cliente rispondono
404, come per un salone che il negozio non l'ha mai acceso.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Max, Sum
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.services import log_activity
from apps.inventory.models import Product

from .models import ShopListing, ShopOrder, ShopOrderLine, ShopSettings

# Pezzi al massimo per riga del carrello: un ordine online non svuota il
# magazzino di un salone (e un errore di battitura non ordina 500 flaconi).
MAX_LINE_QTY = 20
# Righe (prodotti diversi) al massimo per ordine.
MAX_ORDER_LINES = 30

SHOP_CLOSED_MSG = "Negozio online non disponibile"
STRIPE_REQUIRED_MSG = (
    "Per aprire il negozio online collega prima Stripe in Impostazioni → Pagamenti: "
    "senza, le clienti non potrebbero pagare"
)


# ---- Impostazioni ---------------------------------------------------------------


def get_settings(salon) -> ShopSettings:
    """Le impostazioni del negozio. Senza riga, quelle di serie (negozio spento), NON salvate.

    Leggere non scrive: un salone che apre la sezione senza toccare niente non
    si ritrova una riga nuova.
    """
    return ShopSettings.objects.filter(salon=salon).first() or ShopSettings(salon=salon)


def payments_ready(salon) -> bool:
    """I pagamenti online del salone sono attivi (chiave della piattaforma e account collegato attivo)."""
    from apps.sales.stripe_service import payments_enabled  # lazy: i test lo sostituiscono

    return payments_enabled(salon)


def is_open(salon, shop_settings: ShopSettings | None = None) -> bool:
    shop_settings = shop_settings or get_settings(salon)
    return bool(shop_settings.enabled) and payments_ready(salon)


def require_open(salon) -> ShopSettings:
    """Le impostazioni del negozio aperto, o 404: per chi compra un negozio spento non esiste."""
    shop_settings = get_settings(salon)
    if not is_open(salon, shop_settings):
        raise HttpError(404, SHOP_CLOSED_MSG)
    return shop_settings


SETTINGS_FIELDS = (
    "enabled", "pickup_enabled", "shipping_enabled", "shipping_cost", "free_shipping_over",
    "terms_it", "terms_en", "notify_email",
)


def update_settings(salon, data: dict, *, actor=None) -> ShopSettings:
    """Salva le impostazioni (solo i campi arrivati). Accendere il negozio chiede Stripe attivo.

    La regola vale solo all'accensione: un negozio già acceso, con Stripe che
    nel frattempo si è scollegato, si può ancora modificare (o spegnere) senza
    che il salvataggio di un testo venga rifiutato.
    """
    with transaction.atomic():
        shop_settings, _ = ShopSettings.objects.select_for_update().get_or_create(salon=salon)
        was_enabled = shop_settings.enabled
        changes = {key: data[key] for key in SETTINGS_FIELDS if key in data and data[key] is not None}
        if "free_shipping_over" in data and data["free_shipping_over"] is None:
            changes["free_shipping_over"] = None
        if changes.get("notify_email"):
            changes["notify_email"] = changes["notify_email"].strip()
            try:
                validate_email(changes["notify_email"])
            except ValidationError:
                raise HttpError(422, "Indirizzo email per le notifiche non valido") from None
        for key, value in changes.items():
            setattr(shop_settings, key, value)
        if shop_settings.enabled and not was_enabled and not payments_ready(salon):
            raise HttpError(400, STRIPE_REQUIRED_MSG)
        if shop_settings.enabled and not (shop_settings.pickup_enabled or shop_settings.shipping_enabled):
            raise HttpError(400, "Scegli almeno un modo di consegna: ritiro in salone o spedizione")
        shop_settings.save()
        if shop_settings.enabled != was_enabled:
            summary = "Negozio online acceso" if shop_settings.enabled else "Negozio online spento"
        else:
            summary = "Impostazioni del negozio online aggiornate"
        log_activity(
            salon, "shop.settings_updated", summary, actor=actor,
            payload={"enabled": shop_settings.enabled, "fields": sorted(changes)},
        )
    return shop_settings


# ---- Vetrina ----------------------------------------------------------------------


LISTING_FIELDS = (
    "title_it", "title_en", "description_it", "description_en", "online_price", "active", "order",
)


def _check_sellable(product: Product) -> None:
    if not product.active:
        raise HttpError(400, "Il prodotto è disattivato in magazzino")
    if product.usage == Product.Usage.INTERNAL:
        raise HttpError(
            400, "È un prodotto a uso interno: per venderlo online cambialo in «Rivendita» o «Misto» nel magazzino"
        )


def create_listing(salon, product: Product, data: dict, *, actor=None) -> ShopListing:
    """Mette in vetrina un prodotto del magazzino (uno solo per prodotto: 409 se c'è già)."""
    _check_sellable(product)
    with transaction.atomic():
        if ShopListing.objects.filter(product=product).exists():
            raise HttpError(409, "Il prodotto è già in vetrina")
        values = {key: data[key] for key in LISTING_FIELDS if key in data and data[key] is not None}
        if "order" not in values:
            last = ShopListing.objects.filter(salon=salon).aggregate(m=Max("order"))["m"]
            values["order"] = 0 if last is None else last + 1
        if "online_price" in data and data["online_price"] is None:
            values["online_price"] = None
        listing = ShopListing.objects.create(salon=salon, product=product, **values)
        log_activity(
            salon, "shop.listing_created", f"In vetrina online: {product.name}", actor=actor,
            payload={"listing_id": listing.id, "product_id": product.id},
        )
    return listing


def update_listing(listing: ShopListing, data: dict, *, actor=None) -> ShopListing:
    """Modifica titolo, descrizione, prezzo online, ordine e stato (solo i campi arrivati).

    `online_price: null` torna al prezzo del prodotto. Riattivare un prodotto
    che il magazzino ha disattivato o messo a uso interno non si può.
    """
    fields = [key for key in LISTING_FIELDS if key in data and data[key] is not None]
    if "online_price" in data and data["online_price"] is None:
        fields.append("online_price")
    for key in fields:
        setattr(listing, key, data[key])
    if listing.active and "active" in fields:
        _check_sellable(listing.product)
    listing.save(update_fields=[*fields, "updated_at"])
    log_activity(
        listing.salon, "shop.listing_updated", f"Vetrina online aggiornata: {listing.product.name}",
        actor=actor, payload={"listing_id": listing.id, "product_id": listing.product_id, "fields": fields},
    )
    return listing


def delete_listing(listing: ShopListing, *, actor=None) -> None:
    """Toglie il prodotto dalla vetrina. Gli ordini già fatti tengono nome e prezzo delle loro righe."""
    if listing.image:
        listing.image.delete(save=False)
    log_activity(
        listing.salon, "shop.listing_deleted", f"Tolto dalla vetrina online: {listing.product.name}",
        actor=actor, payload={"listing_id": listing.id, "product_id": listing.product_id},
    )
    listing.delete()


# Come il logo del salone: niente SVG (può contenere script), file pubblico.
IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")
IMAGE_MAX_BYTES = 3 * 1024 * 1024


def set_listing_image(listing: ShopListing, upload, *, actor=None) -> ShopListing:
    """Foto del prodotto in vetrina: validata e salvata con un nome generato dal server."""
    from common.media import stored_upload_name

    stored_name = stored_upload_name(upload, allowed_types=IMAGE_TYPES, max_bytes=IMAGE_MAX_BYTES)
    # La foto precedente va cancellata: `save` le darebbe solo un nome diverso.
    if listing.image:
        listing.image.delete(save=False)
    listing.image.save(stored_name, upload, save=False)
    listing.save(update_fields=["image", "updated_at"])
    log_activity(
        listing.salon, "shop.listing_updated", f"Foto in vetrina aggiornata: {listing.product.name}",
        actor=actor, payload={"listing_id": listing.id, "product_id": listing.product_id, "fields": ["image"]},
    )
    return listing


def remove_listing_image(listing: ShopListing, *, actor=None) -> ShopListing:
    if listing.image:
        listing.image.delete(save=False)
    listing.image = None
    listing.save(update_fields=["image", "updated_at"])
    return listing


# ---- Disponibilità ----------------------------------------------------------------


def reserved_qty(salon, *, now=None, except_client=None) -> dict[int, int]:
    """{product_id: pezzi} tenuti dagli ordini in attesa di pagamento non ancora scaduti.

    Il magazzino si scarica solo quando il pagamento arriva (è lì che nasce la
    vendita): senza questo conteggio due clienti potevano pagare insieme
    l'ultimo pezzo, e una delle due andava rimborsata. Un ordine abbandonato
    smette di tenere i pezzi quando scade il suo link di pagamento.

    `except_client`: senza contare gli ordini di questa cliente. Il prossimo che
    fa prende il loro posto (`orders._replace_pending`), quindi per lei quei
    pezzi sono liberi.
    """
    now = now or timezone.now()
    held = ShopOrderLine.objects.filter(
        order__salon=salon,
        order__status=ShopOrder.Status.PENDING_PAYMENT,
        order__checkout_expires_at__gt=now,
        product__isnull=False,
    )
    if except_client is not None:
        held = held.exclude(order__client=except_client)
    rows = held.values("product_id").annotate(qty=Sum("qty"))
    return {row["product_id"]: int(row["qty"] or 0) for row in rows}


# La giacenza che vende il negozio, messa da `with_shop_stock` sui prodotti
# della vetrina: una query per tutta la vetrina invece di una per prodotto.
_SHOP_STOCK = "_shop_stock_qty"


def shop_stock(product: Product) -> Decimal:
    """La giacenza che vende il negozio: il totale del salone, oppure, con le
    giacenze per sede accese, quella della sede di ritiro (la predefinita), da
    cui la vendita dell'ordine scaricherà (`inventory.locations.shop_stock_qty`).

    È la stessa cifra per la vetrina della cliente (`available_qty`) e per la
    colonna «Giacenza» della vetrina in dashboard: lì c'era il totale del
    salone, e con la merce in due sedi la dashboard diceva 5 mentre la cliente
    ne poteva ordinare 1.
    """
    stock = getattr(product, _SHOP_STOCK, None)
    if stock is None:
        from apps.inventory.locations import shop_stock_qty  # lazy

        stock = shop_stock_qty(product)
    return stock


def with_shop_stock(salon, listings: list[ShopListing]) -> list[ShopListing]:
    """Mette su ogni prodotto delle righe la giacenza che vende il negozio (`shop_stock`), in una query."""
    from apps.inventory.locations import shop_stock_map  # lazy

    stock = shop_stock_map(salon, [listing.product_id for listing in listings])
    for listing in listings:
        product = listing.product
        setattr(product, _SHOP_STOCK, product.stock_qty if stock is None else stock[product.id])
    return listings


def available_qty(product: Product, reserved: dict[int, int]) -> int:
    """Pezzi interi che si possono ancora ordinare online (mai negativo): la
    giacenza che vende il negozio (`shop_stock`) meno i pezzi tenuti."""
    stock = int(Decimal(shop_stock(product) or 0))  # le confezioni sono pezzi interi
    return max(0, stock - reserved.get(product.id, 0))


def public_listings(salon) -> list[ShopListing]:
    """I prodotti in vetrina che una cliente può vedere: attivi, del magazzino
    attivo, non a uso interno e con un prezzo.

    Senza prezzo (0) comparivano a € 0,00 e disponibili: la cliente li metteva
    nel carrello e solo al pagamento leggeva che non si potevano ordinare (02-14
    della revisione del 22/12/2026). Metterli in vetrina resta possibile, il
    prezzo si può dare dopo: la dashboard segna quelli che ancora non si vedono.
    """
    listings = [
        listing for listing in (
            ShopListing.objects.filter(salon=salon, active=True, product__active=True)
            .exclude(product__usage=Product.Usage.INTERNAL)
            .select_related("product")
            .order_by("order", "id")
        )
        if listing.price > 0
    ]
    return with_shop_stock(salon, listings)


def showcase_product_ids(salon) -> list[int]:
    """Gli id dei prodotti del magazzino che sono in vetrina (attivi): il segno nel Magazzino."""
    return list(
        ShopListing.objects.filter(salon=salon, active=True).order_by("product_id").values_list("product_id", flat=True)
    )
