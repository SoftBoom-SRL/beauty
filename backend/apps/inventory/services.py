"""Logica di magazzino. INTEGRITÀ: ogni variazione di stock passa da `apply_movement`.

`Product.stock_qty` è denormalizzata: nessun endpoint o servizio la scrive
direttamente; si crea sempre uno `StockMovement` e lo stock viene aggiornato
atomicamente con `F()` sotto `select_for_update`.

Gli ordini ai fornitori stanno in orders.py, il carico da CSV in csv_load.py:
entrambi passano da `apply_movement`. Le giacenze per sede (quando il titolare
le accende) stanno in locations.py: qui si scrive la riga della sede insieme al
totale, sotto lo stesso lock.
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import F
from ninja.errors import HttpError

from apps.core.models import Salon
from apps.core.services import log_activity

from . import locations
from .alerts import crossed_below, notify_low_stock
from .models import Product, StockLevel, StockMovement

# Causali ammesse per uno scarico a mano dal magazzino.
UNLOAD_KINDS = {
    StockMovement.Kind.INTERNAL_USE,
    StockMovement.Kind.ADJUSTMENT,
    StockMovement.Kind.TRANSFER,
}

# Tetto alla quantità di un carico. La colonna è numeric(10,2): oltre i cento
# milioni PostgreSQL risponde «numeric field overflow», cioè un 500 (su SQLite
# dei test passa e basta). Il caso vero è l'EAN di tredici cifre che il CSV
# della bolla mette nell'ultima colonna, letto come quantità (09-06). Nessun
# salone carica centomila confezioni in una volta.
MAX_LOAD_QTY = Decimal("100000")


def lock_salon(salon) -> None:
    """Serializza dentro la transazione corrente le scritture di magazzino del salone.

    Va chiamata DENTRO un `atomic()`. Su SQLite è un no-op.

    FOR NO KEY UPDATE come `agenda.services.locking.lock_salon` (18-08): con FOR UPDATE
    un checkout che scarica il magazzino teneva il salone in modo incompatibile
    con i controlli delle chiavi esterne (FOR KEY SHARE) che chi ha inserito
    righe legate al salone fa al COMMIT — deadlock, e un 500 a una delle due.
    Fra loro queste chiamate restano serializzate.
    """
    list(
        Salon.objects.select_for_update(no_key=True)
        .filter(pk=salon.pk)
        .values_list("id", flat=True)
    )


def _person(obj):
    return obj if (obj is not None and getattr(obj, "pk", None)) else None


def apply_movement(
    product,
    kind,
    qty,
    *,
    reason="",
    sale=None,
    order=None,
    author=None,
    operator=None,
    invoice=None,
    location=None,
):
    """UNICA porta di variazione dello stock.

    qty positiva = carico, negativa = scarico. Per gli scarichi vieta lo stock
    negativo (HttpError 422 "Giacenza insufficiente"). Ritorna lo StockMovement
    creato; `product.stock_qty` viene ricaricata dal DB. Lo scarico che porta un
    prodotto attivo da sopra la sua soglia a uguale o sotto manda l'avviso di
    sotto scorta (`alerts.notify_low_stock`).

    `location`: la sede del movimento, usata solo con le giacenze per sede
    accese (`locations.py`; senza, la predefinita). Allora cambiano insieme la
    riga della sede e il totale, e lo scarico non può portare sotto zero la
    sede. Spente, `location` non conta e tutto va come prima.
    """
    qty = Decimal(str(qty))
    if qty == 0:
        raise HttpError(422, "La quantità non può essere zero")
    with transaction.atomic():
        locked = Product.objects.select_for_update().get(pk=product.pk)
        # L'interruttore si legge DOPO il lock del prodotto (vedi locations.py):
        # l'accensione blocca il prodotto prima di copiarne la giacenza.
        level = None
        if locations.stock_by_location(locked.salon_id):
            level = locations.lock_level(locked, locations.resolve_location(locked.salon, location))
            if qty < 0 and level.qty + qty < 0:
                raise HttpError(
                    422,
                    f"Giacenza insufficiente a {level.location.name}: {locked.name} "
                    f"({format(level.qty.normalize(), 'f')} disponibili)",
                )
        if qty < 0 and locked.stock_qty + qty < 0:
            raise HttpError(422, "Giacenza insufficiente")
        movement = StockMovement.objects.create(
            salon_id=locked.salon_id,
            product=locked,
            kind=kind,
            qty=qty,
            reason=reason,
            sale=sale,
            order=order,
            author=_person(author),
            operator=_person(operator),
            invoice=invoice,
            location=level.location if level is not None else None,
        )
        Product.objects.filter(pk=locked.pk).update(stock_qty=F("stock_qty") + qty)
        if level is not None:
            StockLevel.objects.filter(pk=level.pk).update(qty=F("qty") + qty)
        # Sotto il lock del prodotto «prima» e «dopo» sono quelli veri: due
        # scarichi in parallelo non mandano due avvisi per la stessa discesa.
        _maybe_alert(locked, movement, qty, level)
    product.refresh_from_db(fields=["stock_qty"])
    return movement


def _maybe_alert(locked, movement, qty, level) -> None:
    """L'avviso di sotto scorta del movimento: della sede se la sede è scesa, se no sul totale."""
    if not locked.active:
        return
    if level is not None:
        threshold = locations.effective_threshold(level, locked)
        if crossed_below(level.qty, level.qty + qty, threshold):
            notify_low_stock(
                locked, level.qty + qty, movement,
                location=level.location, threshold=threshold, total_after=locked.stock_qty + qty,
            )
            return
    if crossed_below(locked.stock_qty, locked.stock_qty + qty, locked.min_threshold):
        notify_low_stock(locked, locked.stock_qty + qty, movement)


def transfer_stock(product, from_location, to_location, qty, *, reason="", author=None, operator=None):
    """Sposta `qty` di `product` da una sede all'altra: il totale del salone non cambia.

    Solo con le giacenze per sede (422 senza). Due movimenti «Trasferimento»,
    uno per sede (−qty nella partenza, +qty nell'arrivo); la sede di partenza
    non può andare sotto zero. Se la partenza scende alla sua scorta minima
    arriva l'avviso della sede. Ritorna il movimento in uscita.
    """
    qty = Decimal(str(qty))
    if qty <= 0:
        raise HttpError(422, "La quantità da trasferire deve essere positiva")
    if from_location.pk == to_location.pk:
        raise HttpError(422, "Scegli una sede di arrivo diversa da quella di partenza")
    with transaction.atomic():
        locked = Product.objects.select_for_update().get(pk=product.pk)
        if not locations.stock_by_location(locked.salon_id):
            raise HttpError(422, "Le giacenze per sede non sono attive: il trasferimento fra sedi non si può fare")
        source_loc = locations.resolve_location(locked.salon, from_location)
        dest_loc = locations.resolve_location(locked.salon, to_location)
        # Le due righe in ordine di sede, come ogni lock su più righe.
        first, second = sorted([source_loc, dest_loc], key=lambda loc: loc.pk)
        levels = {loc.pk: locations.lock_level(locked, loc) for loc in (first, second)}
        source, dest = levels[source_loc.pk], levels[dest_loc.pk]
        if source.qty - qty < 0:
            raise HttpError(
                422,
                f"Giacenza insufficiente a {source_loc.name}: {locked.name} "
                f"({format(source.qty.normalize(), 'f')} disponibili)",
            )
        text = reason or f"Da {source_loc.name} a {dest_loc.name}"
        common = {
            "salon_id": locked.salon_id, "product": locked, "kind": StockMovement.Kind.TRANSFER,
            "reason": text[:255], "author": _person(author), "operator": _person(operator),
        }
        out = StockMovement.objects.create(qty=-qty, location=source_loc, **common)
        StockMovement.objects.create(qty=qty, location=dest_loc, **common)
        StockLevel.objects.filter(pk=source.pk).update(qty=F("qty") - qty)
        StockLevel.objects.filter(pk=dest.pk).update(qty=F("qty") + qty)
        if locked.active:
            threshold = locations.effective_threshold(source, locked)
            if crossed_below(source.qty, source.qty - qty, threshold):
                notify_low_stock(
                    locked, source.qty - qty, out,
                    location=source_loc, threshold=threshold, total_after=locked.stock_qty,
                )
        log_activity(
            locked.salon,
            "stock.transferred",
            f"Trasferimento {locked.name}: {format(qty.normalize(), 'f')} da {source_loc.name} a {dest_loc.name}",
            actor=_person(author),
            location=source_loc,
            payload={
                "product_id": locked.id, "movement_id": out.id, "qty": float(qty),
                "from_location_id": source_loc.id, "to_location_id": dest_loc.id,
            },
        )
    product.refresh_from_db(fields=["stock_qty"])
    return out


def deduct_stock_for_sale(sale):
    """Scarica lo stock per ogni riga prodotto della vendita.

    Anche le righe omaggio (is_gift=True) scalano la giacenza: il prodotto
    esce comunque dal magazzino.
    """
    movements = []
    lines = list(sale.lines.filter(line_type="product", product__isnull=False).select_related("product"))
    with transaction.atomic(savepoint=False):
        if len({line.product_id for line in lines}) > 1:
            # I prodotti della vendita sotto lock in ordine di id, poi gli
            # scarichi nell'ordine delle righe: come l'accensione delle giacenze
            # per sede (`locations.enable`), che li blocca tutti in quell'ordine.
            # In ordini diversi le due transazioni si aspettavano a vicenda.
            list(
                Product.objects.select_for_update().filter(pk__in={line.product_id for line in lines})
                .order_by("id").values_list("id", flat=True)
            )
        for line in lines:
            movements.append(
                apply_movement(
                    line.product,
                    kind=StockMovement.Kind.SALE,
                    qty=-Decimal(line.qty),
                    reason="Vendita" + (" (omaggio)" if line.is_gift else ""),
                    sale=sale,
                    author=getattr(sale, "created_by", None),
                    # La sede della vendita (senza, la predefinita): conta solo
                    # con le giacenze per sede accese.
                    location=sale.location,
                )
            )
    if movements:
        # Carichi e scarichi a mano ridisegnano il magazzino sulle altre
        # postazioni (eventi `stock.*`), le vendite no: la vendita registra solo
        # `sale.created`, che il magazzino non ascolta e che a un ruolo di solo
        # magazzino non arriva nemmeno. Chi teneva aperto il magazzino vedeva
        # ancora la tinta a 3 pezzi dopo averne venduti 3 (09-08). Nessun
        # importo nell'evento: lo riceve chi ha il magazzino, non la cassa.
        author = getattr(sale, "created_by", None)
        # La sede c'è solo con le giacenze per sede: senza, la riga è quella di sempre.
        where = movements[0].location
        log_activity(
            sale.salon,
            "stock.sold",
            ("Scarico da vendita: " if where is None else f"Scarico da vendita a {where.name}: ")
            + ", ".join(f"{m.product.name} ×{format(-m.qty.normalize(), 'f')}" for m in movements),
            actor=author if (author is not None and getattr(author, "pk", None)) else None,
            location=where,
            payload={
                "sale_id": sale.id,
                "product_ids": sorted({m.product_id for m in movements}),
            },
        )
    return movements


def save_product(product, salon, payload: dict, *, supplier, category):
    """Scrive l'anagrafica del prodotto (nuovo o esistente), MAI la giacenza.

    `payload` sono i campi del corpo senza fornitore e categoria, che arrivano
    già letti fra quelli del salone.
    """
    if payload["usage"] not in Product.Usage.values:
        raise HttpError(400, "Tipo di utilizzo non valido")
    for name, value in payload.items():
        setattr(product, name, value)
    product.supplier = supplier
    product.category = category
    if product.pk is None:
        product.salon = salon
        product.save()
        return product
    # In modifica si scrivono SOLO i campi anagrafici arrivati nel payload.
    # `models.Product` dichiara che `stock_qty` non va mai scritta direttamente:
    # un save() pieno la riportava al valore letto a inizio richiesta, e i
    # movimenti registrati nel frattempo (una vendita al banco mentre si
    # correggeva il prezzo) sparivano dalla giacenza pur restando nello storico.
    product.save(update_fields=[*payload.keys(), "supplier", "category", "updated_at"])
    return product
