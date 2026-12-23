from typing import Optional

from decimal import Decimal

from django.db import transaction
from django.db.models import (
    Case, DecimalField, F, IntegerField, OuterRef, Prefetch, ProtectedError, Q, Subquery, Value, When,
)
from django.db.models.functions import Coalesce
from django.utils.dateparse import parse_date
from ninja import File, Form, Router
from ninja.errors import HttpError
from ninja.files import UploadedFile
from ninja.pagination import LimitOffsetPagination, paginate

from apps.core.models import Location
from apps.core.services import emit_event, log_activity
from common.auth import staff_auth
from common.days import day_bounds
from common.media import stored_upload_name
from common.permissions import (
    location_q,
    location_scope,
    open_location,
    require_location,
    require_owner,
    require_scope,
)
from common.schemas import OkOut
from common.utils import counted, salon_get
from common.validation import MAX_POSITIVE_SMALL_INT, validate_category_in

from . import alerts, locations
from .csv_load import load_rows
from .models import (
    STOCK_WARNING_FACTOR,
    Product,
    ProductCategory,
    PurchaseOrder,
    StockLevel,
    StockMovement,
    Supplier,
)
from .schemas import (
    LoadCsvIn,
    LoadCsvOut,
    LocationStockSettingsIn,
    LocationStockSettingsOut,
    MovementOut,
    OrderOut,
    OrderReceiveIn,
    OrderReceiveOut,
    OrderSendIn,
    OrderUpdateIn,
    ProductCategoryIn,
    ProductCategoryOut,
    ProductIn,
    ProductLoadIn,
    ProductOut,
    ProductUnloadIn,
    StockAlertSettingsIn,
    StockAlertSettingsOut,
    StockLevelThresholdIn,
    SupplierIn,
    SupplierOut,
)
from .orders import (
    generate_draft_orders,
    mark_order_sent,
    receive_order,
    supplier_order_payload,
    update_draft_order,
)
from .services import MAX_LOAD_QTY, UNLOAD_KINDS, apply_movement, save_product, transfer_stock

router = Router(tags=["inventory"])

# PositiveSmallIntegerField: sopra questo valore il database rifiuta la riga, e
# al cliente arriva un 500 invece del 400 che gli spiega cosa ha sbagliato.
MAX_CATEGORY_ORDER = MAX_POSITIVE_SMALL_INT

# La fattura del carico finisce in uno storage servito da noi: senza un tetto
# alla dimensione e un elenco di formati, il campo «allega fattura» è un
# caricamento libero di file arbitrari (stesso controllo degli allegati delle
# note cliente, clients/records.py).
INVOICE_TYPES = (
    "application/pdf",
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/heic",
    "image/heif",
)
INVOICE_MAX_BYTES = 15 * 1024 * 1024


def _products_qs(ctx):
    return Product.objects.filter(salon=ctx.salon).select_related("category", "supplier")


def _with_levels(qs):
    """Le righe per sede in una query sola (vuote con le giacenze per sede spente)."""
    return qs.prefetch_related(
        Prefetch("stock_levels", queryset=StockLevel.objects.select_related("location").order_by("location_id"))
    )


def _stock_location(ctx, location_id, what: str = "del movimento"):
    """La sede di un movimento a mano: obbligatoria con le giacenze per sede, ignorata senza.

    Spente (il caso di ogni salone che non le ha scelte) torna None e il
    movimento va come sempre. Accese, la sede deve essere del salone (404) e
    fra quelle di chi chiama (403): chi lavora a Mare muove solo la merce di Mare.
    """
    if not locations.stock_by_location(ctx.salon.id):
        return None
    if not location_id:
        raise HttpError(422, f"Scegli la sede {what}")
    location = open_location(ctx, location_id)
    require_location(ctx, location.id)
    return location


def _level_filters(qs, location_id):
    """Stato scorte e ordinamento sulla giacenza della sede `location_id`.

    Una sede senza riga ha zero; la sua scorta minima è quella della riga, se
    scritta, altrimenti quella del prodotto (`locations.effective_threshold`).
    """
    level = StockLevel.objects.filter(product=OuterRef("pk"), location_id=location_id)
    money = DecimalField(max_digits=10, decimal_places=2)
    return qs.annotate(
        level_qty=Coalesce(Subquery(level.values("qty")[:1]), Value(Decimal("0")), output_field=money),
        level_min=Coalesce(Subquery(level.values("min_threshold")[:1]), F("min_threshold"), output_field=money),
    )


def _apply_product_payload(product: Product, ctx, data: ProductIn) -> Product:
    payload = data.dict()
    supplier = salon_get(Supplier, ctx, payload.pop("supplier_id"))
    category_id = payload.pop("category_id")
    category = salon_get(ProductCategory, ctx, category_id) if category_id else None
    return save_product(product, ctx.salon, payload, supplier=supplier, category=category)


def _invoice_upload_name(upload: UploadedFile) -> str:
    """Valida la fattura e restituisce il nome con cui salvarla su disco.

    Si controllavano solo il tipo dichiarato (lo scrive il client) e la
    dimensione, e il file finiva su disco con nome ed estensione del client:
    un «fattura.html» dichiarato application/pdf restava un .html (10-16). Ora
    vale la regola unica di `common.media`, come per logo, allegati e foto:
    estensione coerente col tipo e nome generato dal server.
    """
    ctype = (upload.content_type or "").lower().split(";")[0].strip()
    if ctype not in INVOICE_TYPES:
        raise HttpError(400, f"Formato fattura non supportato: {upload.name} (PDF o immagine)")
    return stored_upload_name(upload, allowed_types=INVOICE_TYPES, max_bytes=INVOICE_MAX_BYTES)


# ---- Prodotti ----------------------------------------------------------------


@router.get("/products", auth=staff_auth, response=list[ProductOut])
@paginate(LimitOffsetPagination)
def list_products(
    request,
    q: str = "",
    category_id: Optional[int] = None,
    supplier_id: Optional[int] = None,
    brand: str = "",
    usage: str = "",
    stock_state: str = "",
    include_inactive: bool = False,
    location_id: Optional[int] = None,
):
    """I prodotti del magazzino, quelli sotto soglia per primi.

    `location_id` (con le giacenze per sede accese): `stock_state` e l'ordine
    guardano la giacenza di quella sede, con la sua scorta minima; spente non
    conta. Chi è limitato ad alcune sedi chiede solo le sue (403).
    """
    ctx = request.auth
    qs = _with_levels(_products_qs(ctx))
    by_level = False
    if location_id and locations.stock_by_location(ctx.salon.id):
        location = salon_get(Location, ctx, location_id)
        require_location(ctx, location.id)  # 403 se la sede non è fra quelle di chi chiama
        qs = _level_filters(qs, location.id)
        by_level = True
    stock, minimum = ("level_qty", "level_min") if by_level else ("stock_qty", "min_threshold")
    if not include_inactive:
        qs = qs.filter(active=True)
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(sku__icontains=q) | Q(brand__icontains=q))
    if category_id:
        qs = qs.filter(category_id=category_id)
    if supplier_id:
        qs = qs.filter(supplier_id=supplier_id)
    if brand:
        qs = qs.filter(brand__iexact=brand)
    if usage:
        qs = qs.filter(usage=usage)
    if stock_state == "low":
        qs = qs.filter(**{f"{stock}__lte": F(minimum)})
    elif stock_state == "warning":
        qs = qs.filter(**{
            f"{stock}__gt": F(minimum),
            f"{stock}__lte": F(minimum) * STOCK_WARNING_FACTOR,
        })
    elif stock_state == "ok":
        qs = qs.filter(**{f"{stock}__gt": F(minimum) * STOCK_WARNING_FACTOR})
    # default: prodotti sotto soglia prima. L'id in coda rende l'ordine univoco:
    # con due omonimi (marche diverse) a cavallo fra due pagine, LIMIT/OFFSET su
    # PostgreSQL poteva ripeterne uno e saltare l'altro (09-10).
    return qs.annotate(
        below_threshold=Case(
            When(**{f"{stock}__lte": F(minimum)}, then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        )
    ).order_by("below_threshold", "name", "id")


@router.post("/products", auth=staff_auth, response=ProductOut)
def create_product(request, data: ProductIn):
    ctx = request.auth
    require_scope(ctx, "inventory")
    product = _apply_product_payload(Product(), ctx, data)
    log_activity(
        ctx.salon,
        "product.created",
        f"Nuovo prodotto: {product.name}",
        actor=ctx.user,
        payload={"product_id": product.id},
    )
    return product


@router.get("/products/{int:product_id}", auth=staff_auth, response=ProductOut)
def get_product(request, product_id: int):
    return salon_get(Product, request.auth, product_id)


@router.put(
    "/products/{int:product_id}/stock-levels/{int:location_id}", auth=staff_auth, response=ProductOut
)
def set_stock_level_threshold(request, product_id: int, location_id: int, data: StockLevelThresholdIn):
    """La scorta minima del prodotto in una sede (null = quella del prodotto): da lì
    partono gli avvisi di sotto scorta della sede. Solo con le giacenze per sede
    accese (422); chi è limitato ad alcune sedi tocca solo le sue (403)."""
    ctx = request.auth
    require_scope(ctx, "inventory")
    product = salon_get(Product, ctx, product_id)
    location = salon_get(Location, ctx, location_id)
    require_location(ctx, location.id)
    locations.set_level_threshold(product, location, data.min_threshold, actor=ctx.user)
    return salon_get(Product, ctx, product_id)


@router.put("/products/{int:product_id}", auth=staff_auth, response=ProductOut)
def update_product(request, product_id: int, data: ProductIn):
    ctx = request.auth
    require_scope(ctx, "inventory")
    product = salon_get(Product, ctx, product_id)
    product = _apply_product_payload(product, ctx, data)
    log_activity(
        ctx.salon,
        "product.updated",
        f"Prodotto aggiornato: {product.name}",
        actor=ctx.user,
        payload={"product_id": product.id},
    )
    return product


@router.delete("/products/{int:product_id}", auth=staff_auth, response=OkOut)
def delete_product(request, product_id: int):
    """Soft delete: il prodotto resta in archivio (movimenti/storici intatti)."""
    ctx = request.auth
    require_scope(ctx, "inventory")
    product = salon_get(Product, ctx, product_id)
    product.active = False
    product.save(update_fields=["active", "updated_at"])
    log_activity(
        ctx.salon,
        "product.deleted",
        f"Prodotto disattivato: {product.name}",
        actor=ctx.user,
        payload={"product_id": product.id},
    )
    return OkOut()


# ---- Carichi e scarichi ------------------------------------------------------


@router.post("/products/{int:product_id}/load", auth=staff_auth, response=MovementOut)
def load_product(
    request,
    product_id: int,
    data: Form[ProductLoadIn],
    invoice: Optional[UploadedFile] = File(None),
):
    ctx = request.auth
    require_scope(ctx, "inventory")
    product = salon_get(Product, ctx, product_id)
    if data.qty <= 0:
        raise HttpError(422, "La quantità da caricare deve essere positiva")
    if data.qty > MAX_LOAD_QTY:
        raise HttpError(422, f"Quantità fuori scala: {data.qty}")
    location = _stock_location(ctx, data.location_id)
    if invoice is not None:
        invoice.name = _invoice_upload_name(invoice)
    movement = apply_movement(
        product,
        kind=StockMovement.Kind.LOAD,
        qty=data.qty,
        reason=data.reason,
        author=ctx.user,
        invoice=invoice,
        location=location,
    )
    _log_movement(ctx, "stock.loaded", f"Carico {product.name}: +{data.qty}", product, movement, data.qty)
    return movement


def _log_movement(ctx, kind: str, summary: str, product, movement, qty) -> None:
    """La riga del registro di un carico o scarico a mano; con la sede, se il movimento ne ha una."""
    where = movement.location
    log_activity(
        ctx.salon,
        kind,
        summary + (f" a {where.name}" if where is not None else ""),
        actor=ctx.user,
        location=where,
        payload={"product_id": product.id, "movement_id": movement.id, "qty": float(qty)},
    )


@router.post("/products/{int:product_id}/unload", auth=staff_auth, response=MovementOut)
def unload_product(request, product_id: int, data: ProductUnloadIn):
    """Scarico a mano (uso interno, rettifica, trasferimento). Con le giacenze per
    sede accese chiede la sede, e il trasferimento sposta la merce nella sede
    `to_location_id` senza cambiare il totale (ritorna il movimento in uscita)."""
    ctx = request.auth
    require_scope(ctx, "inventory")
    product = salon_get(Product, ctx, product_id)
    if data.qty <= 0:
        raise HttpError(422, "La quantità da scaricare deve essere positiva")
    if data.kind not in UNLOAD_KINDS:
        raise HttpError(400, "Causale di scarico non valida")
    operator = None
    if data.operator_id is not None:
        from apps.staff.models import Operator

        operator = salon_get(Operator, ctx, data.operator_id)
    location = _stock_location(ctx, data.location_id)
    if location is not None and data.kind == StockMovement.Kind.TRANSFER:
        # Con le giacenze per sede il trasferimento è fra due sedi: la merce non
        # esce dal salone. Chi è limitato ad alcune sedi trasferisce fra le sue.
        to_location = _stock_location(ctx, data.to_location_id, "di arrivo del trasferimento")
        return transfer_stock(
            product, location, to_location, data.qty, reason=data.reason, author=ctx.user, operator=operator,
        )
    movement = apply_movement(
        product,
        kind=data.kind,
        qty=-data.qty,
        reason=data.reason,
        author=ctx.user,
        operator=operator,
        location=location,
    )
    _log_movement(ctx, "stock.unloaded", f"Scarico {product.name}: -{data.qty} ({data.kind})", product, movement, data.qty)
    return movement


@router.post("/load-csv", auth=staff_auth, response=LoadCsvOut)
def load_csv(request, data: LoadCsvIn):
    """Carico multiplo da CSV: per `product_id`, altrimenti per SKU poi per nome
    fra i prodotti attivi; non sovrascrive, somma.

    Se il prodotto non esiste viene creato (serve supplier_id di riga o globale).
    Ogni riga è tutto-o-niente e ha il suo esito: un errore, anche del
    database, resta sulla sua riga. Prima un errore che non fosse HttpError
    chiudeva la richiesta con un 500 dopo aver già caricato le righe
    precedenti, e il nuovo tentativo le caricava due volte (09-06).
    """
    ctx = request.auth
    require_scope(ctx, "inventory")
    location = _stock_location(ctx, data.location_id, "in cui entra la merce")
    outcome = load_rows(ctx, data.rows, data.supplier_id, location=location)
    loaded, created, errors = outcome["loaded"], outcome["created"], outcome["errors"]
    log_activity(
        ctx.salon,
        "stock.csv_loaded",
        "Carico CSV: " + ", ".join([
            counted(loaded, "riga caricata", "righe caricate"),
            counted(created, "prodotto creato", "prodotti creati"),
            counted(errors, "errore", "errori"),
        ]),
        actor=ctx.user,
        location=location,
        payload={"loaded": loaded, "created": created, "errors": errors},
    )
    return outcome


# ---- Movimenti ---------------------------------------------------------------


def _filter_day(raw: str):
    """Giorno di un filtro dei movimenti; None se manca o non è nel formato YYYY-MM-DD.

    Una data ben scritta ma inesistente («2026-02-30») fa sollevare ValueError
    a `parse_date`: arrivava all'utente come 500. Ora è un 400, come nei KPI.
    """
    if not raw:
        return None
    try:
        return parse_date(raw)
    except ValueError:
        raise HttpError(400, "Data non valida: usa il formato YYYY-MM-DD")


def _filter_movements(qs, kind: str, date_from: str, date_to: str):
    if kind:
        qs = qs.filter(kind=kind)
    if d := _filter_day(date_from):
        qs = qs.filter(created_at__gte=day_bounds(d)[0])
    if d := _filter_day(date_to):
        qs = qs.filter(created_at__lt=day_bounds(d)[1])
    # Ordine univoco sotto la paginazione, come per i prodotti (09-10).
    return qs.order_by("-created_at", "-id")


def _movements_in_my_locations(ctx, qs, location_id):
    """Chi è limitato ad alcune sedi vede i movimenti delle sue e quelli senza sede
    (tutti, finché le giacenze per sede sono spente); `location_id` ne sceglie una."""
    return qs.filter(location_q(location_scope(ctx, location_id)))


@router.get("/products/{int:product_id}/movements", auth=staff_auth, response=list[MovementOut])
@paginate(LimitOffsetPagination)
def list_product_movements(
    request, product_id: int, kind: str = "", date_from: str = "", date_to: str = "",
    location_id: Optional[int] = None,
):
    """I movimenti di un prodotto, dal più recente (`kind`, `date_from`/`date_to` per filtrare).
    `location_id` (facoltativo, 403 se non è fra le sedi di chi chiama): i movimenti di
    quella sede e quelli senza sede; senza, chi vede solo alcune sedi vede le sue e quelli
    senza sede."""
    ctx = request.auth
    product = salon_get(Product, ctx, product_id)
    qs = product.movements.select_related("product", "author", "operator", "location")
    return _filter_movements(_movements_in_my_locations(ctx, qs, location_id), kind, date_from, date_to)


@router.get("/movements", auth=staff_auth, response=list[MovementOut])
@paginate(LimitOffsetPagination)
def list_movements(
    request,
    kind: str = "",
    date_from: str = "",
    date_to: str = "",
    product_id: Optional[int] = None,
    location_id: Optional[int] = None,
):
    """Lo storico dei movimenti di magazzino, dal più recente (`kind`, `date_from`/`date_to`,
    `product_id` per filtrare). `location_id` (facoltativo, 403 se non è fra le sedi di chi
    chiama): i movimenti di quella sede e quelli senza sede; senza, chi vede solo alcune
    sedi vede le sue e quelli senza sede."""
    ctx = request.auth
    qs = StockMovement.objects.filter(salon=ctx.salon).select_related("product", "author", "operator", "location")
    if product_id:
        qs = qs.filter(product_id=product_id)
    return _filter_movements(_movements_in_my_locations(ctx, qs, location_id), kind, date_from, date_to)


# ---- Fornitori ---------------------------------------------------------------


@router.get("/suppliers", auth=staff_auth, response=list[SupplierOut])
def list_suppliers(request):
    return Supplier.objects.filter(salon=request.auth.salon)


@router.post("/suppliers", auth=staff_auth, response=SupplierOut)
def create_supplier(request, data: SupplierIn):
    ctx = request.auth
    require_scope(ctx, "inventory")
    if data.order_method not in Supplier.OrderMethod.values:
        raise HttpError(400, "Metodo d'ordine non valido")
    supplier = Supplier.objects.create(salon=ctx.salon, **data.dict())
    log_activity(
        ctx.salon,
        "supplier.created",
        f"Nuovo fornitore: {supplier.name}",
        actor=ctx.user,
        payload={"supplier_id": supplier.id},
    )
    return supplier


@router.put("/suppliers/{int:supplier_id}", auth=staff_auth, response=SupplierOut)
def update_supplier(request, supplier_id: int, data: SupplierIn):
    ctx = request.auth
    require_scope(ctx, "inventory")
    if data.order_method not in Supplier.OrderMethod.values:
        raise HttpError(400, "Metodo d'ordine non valido")
    supplier = salon_get(Supplier, ctx, supplier_id)
    for name, value in data.dict().items():
        setattr(supplier, name, value)
    supplier.save()
    log_activity(
        ctx.salon,
        "supplier.updated",
        f"Fornitore aggiornato: {supplier.name}",
        actor=ctx.user,
        payload={"supplier_id": supplier.id},
    )
    return supplier


@router.delete("/suppliers/{int:supplier_id}", auth=staff_auth, response=OkOut)
def delete_supplier(request, supplier_id: int):
    ctx = request.auth
    require_scope(ctx, "inventory")
    supplier = salon_get(Supplier, ctx, supplier_id)
    name = supplier.name
    try:
        supplier.delete()
    except ProtectedError:
        raise HttpError(400, "Fornitore con prodotti o ordini associati: impossibile eliminarlo")
    log_activity(
        ctx.salon,
        "supplier.deleted",
        f"Fornitore eliminato: {name}",
        actor=ctx.user,
    )
    return OkOut()


# ---- Categorie prodotto ------------------------------------------------------


@router.get("/categories", auth=staff_auth, response=list[ProductCategoryOut])
def list_categories(request):
    return ProductCategory.objects.filter(salon=request.auth.salon)


@router.post("/categories", auth=staff_auth, response=ProductCategoryOut)
def create_category(request, data: ProductCategoryIn):
    ctx = request.auth
    require_scope(ctx, "inventory")
    validate_category_in(data, max_order=MAX_CATEGORY_ORDER)
    return ProductCategory.objects.create(
        salon=ctx.salon,
        name=data.name,
        order=data.order,
        color=(data.color or "#E0E7FF").strip(),
    )


@router.put("/categories/{int:category_id}", auth=staff_auth, response=ProductCategoryOut)
def update_category(request, category_id: int, data: ProductCategoryIn):
    ctx = request.auth
    require_scope(ctx, "inventory")
    validate_category_in(data, max_order=MAX_CATEGORY_ORDER)
    category = salon_get(ProductCategory, ctx, category_id)
    category.name = data.name
    category.order = data.order
    if data.color is not None:
        category.color = data.color.strip()
    category.save()
    return category


@router.delete("/categories/{int:category_id}", auth=staff_auth, response=OkOut)
def delete_category(request, category_id: int):
    ctx = request.auth
    require_scope(ctx, "inventory")
    salon_get(ProductCategory, ctx, category_id).delete()
    return OkOut()


# ---- Ordini fornitore ---------------------------------------------------------


def _orders_qs(ctx):
    return (
        PurchaseOrder.objects.filter(salon=ctx.salon)
        .select_related("supplier")
        .prefetch_related("lines__product")
    )


@router.get("/orders", auth=staff_auth, response=list[OrderOut])
@paginate(LimitOffsetPagination)
def list_orders(request, status: str = "", supplier_id: Optional[int] = None):
    qs = _orders_qs(request.auth)
    if status:
        qs = qs.filter(status=status)
    if supplier_id:
        qs = qs.filter(supplier_id=supplier_id)
    return qs


@router.post("/orders/generate", auth=staff_auth, response=list[OrderOut])
def generate_orders(request):
    """Genera bozze d'ordine per i prodotti sotto soglia, raggruppate per fornitore.

    Conta la giacenza totale del salone. Con le giacenze per sede, un prodotto
    che nel totale basta ma manca in una sede (`stock_levels`) non genera
    ordini: la merce c'è già e va trasferita. Restano fuori anche i prodotti
    già in una bozza o in un ordine inviato.
    """
    ctx = request.auth
    require_scope(ctx, "inventory")
    orders = generate_draft_orders(ctx.salon, author=ctx.user)
    # Niente da ordinare, niente nelle Attività: ogni controllo delle scorte
    # lasciava «Generate 0 bozze d'ordine».
    if orders:
        drafts = counted(len(orders), "bozza d'ordine", "bozze d'ordine")
        log_activity(
            ctx.salon,
            "order.generated",
            f"{'Generata' if len(orders) == 1 else 'Generate'} {drafts} da soglie di magazzino",
            actor=ctx.user,
            payload={"order_ids": [o.id for o in orders]},
        )
    return orders


@router.get("/orders/{int:order_id}", auth=staff_auth, response=OrderOut)
def get_order(request, order_id: int):
    return salon_get(PurchaseOrder, request.auth, order_id)


@router.put("/orders/{int:order_id}", auth=staff_auth, response=OrderOut)
def update_order(request, order_id: int, data: OrderUpdateIn):
    ctx = request.auth
    require_scope(ctx, "inventory")
    order = salon_get(PurchaseOrder, ctx, order_id)
    update_draft_order(order, data.lines)
    log_activity(
        ctx.salon,
        "order.updated",
        f"Ordine #{order.id} aggiornato ({order.supplier.name})",
        actor=ctx.user,
        payload={"order_id": order.id},
    )
    return order


@router.post("/orders/{int:order_id}/send", auth=staff_auth, response=OrderOut)
def send_order(request, order_id: int, data: OrderSendIn):
    ctx = request.auth
    require_scope(ctx, "inventory")
    order = salon_get(PurchaseOrder, ctx, order_id)
    method = data.method or order.supplier.order_method
    if method not in Supplier.OrderMethod.values:
        raise HttpError(400, "Metodo d'invio non valido")
    # Lo stato e l'evento insieme, o nessuno dei due. L'evento si accodava dopo la
    # transazione: con il processo fermato in mezzo (un deploy, il database che si
    # riavvia) l'ordine risultava «inviato», al fornitore non arrivava niente e un
    # secondo invio era rifiutato (nota dell'area 08, revisione del 22/12/2026).
    with transaction.atomic():
        order, lines = mark_order_sent(order, method)
        emit_event(ctx.salon, "supplier.order", supplier_order_payload(order, method, lines))
        log_activity(
            ctx.salon,
            "order.sent",
            f"Ordine #{order.id} inviato a {order.supplier.name} ({method})",
            actor=ctx.user,
            payload={"order_id": order.id, "method": method},
        )
    return order


@router.post("/orders/{int:order_id}/receive", auth=staff_auth, response=OrderReceiveOut)
def receive_order_view(request, order_id: int, data: OrderReceiveIn):
    ctx = request.auth
    require_scope(ctx, "inventory")
    order = salon_get(PurchaseOrder, ctx, order_id)
    location = _stock_location(ctx, data.location_id, "in cui entra la merce")
    order, discrepancies = receive_order(
        order, [row.dict() for row in data.lines], author=ctx.user, location=location
    )
    log_activity(
        ctx.salon,
        "order.received",
        f"Ordine #{order.id} ricevuto"
        + (f" — {counted(len(discrepancies), 'discrepanza', 'discrepanze')}" if discrepancies else ""),
        actor=ctx.user,
        location=location,
        payload={
            "order_id": order.id,
            "status": order.status,
            "discrepancies": [
                {
                    "line_id": d["line_id"],
                    "product_id": d["product_id"],
                    "qty_ordered": float(d["qty_ordered"]),
                    "qty_received": float(d["qty_received"]),
                }
                for d in discrepancies
            ],
        },
    )
    return {"order": order, "discrepancies": discrepancies}


# ---- Avvisi di sotto scorta (titolare) ------------------------------------------


@router.get("/alert-settings", auth=staff_auth, response=StockAlertSettingsOut)
def get_alert_settings(request):
    """Le impostazioni degli avvisi di sotto scorta (solo il titolare): l'email è
    spenta finché lui non la accende. Registro attività ed evento `stock.low`
    per Yourang partono comunque."""
    ctx = request.auth
    require_owner(ctx)
    return alerts.alert_settings_out(ctx.salon)


@router.put("/alert-settings", auth=staff_auth, response=StockAlertSettingsOut)
def update_alert_settings(request, data: StockAlertSettingsIn):
    """Accende o spegne l'email degli avvisi di sotto scorta e ne sceglie i destinatari
    (solo il titolare; al massimo 5, vuoto = i titolari). Indirizzo non valido → 422."""
    ctx = request.auth
    require_owner(ctx)
    return alerts.save_alert_settings(
        ctx.salon, email_enabled=data.email_enabled, recipients=data.recipients, actor=ctx.user
    )


# ---- Giacenze per sede (titolare) ------------------------------------------------


@router.get("/location-stock", auth=staff_auth, response=LocationStockSettingsOut)
def get_location_stock(request):
    """Le giacenze per sede sono accese? Lo legge chiunque entri nel magazzino: con
    l'interruttore acceso i movimenti a mano chiedono la sede."""
    return locations.settings_out(request.auth.salon)


@router.put("/location-stock", auth=staff_auth, response=LocationStockSettingsOut)
def update_location_stock(request, data: LocationStockSettingsIn):
    """Accende o spegne le giacenze per sede (solo il titolare). Accendendo, la
    giacenza di oggi di ogni prodotto va nella sede predefinita (422 con una sede
    sola); spegnendo resta il totale e si cancellano le righe per sede, con le loro
    scorte minime."""
    ctx = request.auth
    require_owner(ctx)
    if data.enabled:
        return locations.enable(ctx.salon, actor=ctx.user)
    return locations.disable(ctx.salon, actor=ctx.user)
