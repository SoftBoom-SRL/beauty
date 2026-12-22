"""Giacenze per sede: quanta merce c'è in ciascuna sede, quando il titolare le accende.

Di serie il magazzino ha una giacenza sola per prodotto (`Product.stock_qty`):
con più sedi non si sapeva quante tinte c'erano a Mare, una vendita a Mare
scalava la giacenza unica e il «Trasferimento» non spostava niente (rilievo 12).
L'interruttore «Giacenze per sede» (`InventorySettings.stock_by_location`) è
spento di serie: lo accende solo il titolare, e solo con più di una sede.
Spento, il magazzino è quello di sempre e qui non si scrive niente.

Acceso:
- ogni prodotto ha una riga per sede (`StockLevel`); una sede senza riga ha
  zero. `Product.stock_qty` resta il TOTALE del salone, sempre uguale alla
  somma delle righe: è la cifra che leggono gli ordini ai fornitori, l'avviso
  sul totale e le schermate di sempre;
- all'accensione la giacenza di oggi va tutta nella sede predefinita: righe
  nuove, nessun dato vecchio riscritto (`enable`);
- ogni movimento ha la sua sede (`StockMovement.location`): quelli a mano la
  chiedono, la vendita scarica dalla sua sede (o dalla predefinita), il
  negozio online dalla sede di ritiro (`shop_stock_qty`);
- il trasferimento sposta merce fra due sedi senza cambiare il totale
  (`services.transfer_stock`);
- l'avviso di sotto scorta guarda anche la sede, con la scorta minima della
  sede se c'è, altrimenti quella del prodotto (`effective_threshold`);
- spegnendo si tiene il totale e si cancellano solo le righe per sede (`disable`).

Lock, sempre in quest'ordine: salone → prodotti (per id) → righe per sede (per
sede). L'interruttore si legge DOPO il lock del prodotto: l'accensione blocca
tutti i prodotti del salone prima di copiarne la giacenza e accende nella
stessa transazione, quindi un movimento o è già nella giacenza copiata (ha
preso il prodotto prima) o vede l'interruttore acceso (l'ha preso dopo). Mai
un movimento perso fra il totale e le righe.
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import F, Sum
from ninja.errors import HttpError

from apps.core.models import Location
from apps.core.services import default_location, log_activity, open_locations

from .models import STOCK_WARNING_FACTOR, InventorySettings, Product, StockLevel


def stock_by_location(salon_id) -> bool:
    """Vero se il salone tiene le giacenze per sede (spento senza la riga delle impostazioni)."""
    return InventorySettings.objects.filter(salon_id=salon_id, stock_by_location=True).exists()


def settings_out(salon) -> dict:
    """L'interruttore come lo restituisce l'API, con quante sedi ha il salone."""
    return {
        "enabled": stock_by_location(salon.id),
        "locations_count": open_locations(salon).count(),
        "default_location_id": getattr(default_location(salon), "id", None),
    }


def _lock_salon(salon) -> None:
    from .services import lock_salon  # services importa questo modulo

    lock_salon(salon)


def _lock_products(salon) -> list[Product]:
    """Tutti i prodotti del salone sotto lock, in ordine di id (vedi l'ordine dei lock in testa).

    FOR NO KEY UPDATE: ferma i movimenti (che bloccano il prodotto FOR UPDATE)
    ma non chi intanto scrive una riga di vendita che lo cita (il controllo della
    chiave esterna prende FOR KEY SHARE): con FOR UPDATE una vendita al banco di
    due prodotti e l'accensione si aspettavano a vicenda.
    """
    return list(Product.objects.select_for_update(no_key=True).filter(salon=salon).order_by("id"))


def enable(salon, *, actor=None) -> dict:
    """Accende le giacenze per sede: la giacenza di oggi di ogni prodotto va nella sede predefinita.

    Solo con più di una sede (422). Già accese: non cambia niente. Nessun dato
    vecchio si riscrive: nascono le righe per sede, e il totale resta quello.
    """
    with transaction.atomic():
        _lock_salon(salon)
        row, _ = InventorySettings.objects.select_for_update().get_or_create(salon=salon)
        if row.stock_by_location:
            return settings_out(salon)
        if open_locations(salon).count() < 2:
            raise HttpError(422, "Le giacenze per sede servono quando il salone ha più di una sede")
        target = default_location(salon)
        products = _lock_products(salon)
        # Righe rimaste da un'accensione di prima non ce ne sono (lo spegnimento
        # le cancella); se ce ne fossero, la somma non tornerebbe più col totale.
        StockLevel.objects.filter(salon=salon).delete()
        StockLevel.objects.bulk_create([
            StockLevel(salon=salon, product=product, location=target, qty=product.stock_qty)
            for product in products
            if product.stock_qty != 0
        ])
        row.stock_by_location = True
        row.save(update_fields=["stock_by_location", "updated_at"])
        log_activity(
            salon,
            "stock.by_location_enabled",
            f"Giacenze per sede attivate: la merce di oggi è tutta in {target.name}",
            actor=actor,
            payload={"location_id": target.id},
        )
    return settings_out(salon)


def disable(salon, *, actor=None) -> dict:
    """Spegne le giacenze per sede: resta il totale, si cancellano le righe per sede (e le loro soglie).

    I movimenti tengono la sede su cui sono stati fatti: lo storico non cambia.
    """
    with transaction.atomic():
        _lock_salon(salon)
        row = InventorySettings.objects.select_for_update().filter(salon=salon).first()
        if row is None or not row.stock_by_location:
            return settings_out(salon)
        _lock_products(salon)
        StockLevel.objects.filter(salon=salon).delete()
        row.stock_by_location = False
        row.save(update_fields=["stock_by_location", "updated_at"])
        log_activity(
            salon,
            "stock.by_location_disabled",
            "Giacenze per sede spente: resta la giacenza totale di ogni prodotto",
            actor=actor,
        )
    return settings_out(salon)


def resolve_location(salon, location) -> Location:
    """La sede di un movimento con le giacenze per sede: quella data, o la predefinita.

    Anche per una sede chiusa vale la predefinita: la sua merce è passata lì, e
    un conto chiuso tardi o il reso di una vecchia vendita di quella sede
    muoverebbe uno scaffale che non c'è più.
    """
    if location is None or (location.salon_id == salon.id and location.closed_at is not None):
        location = default_location(salon)
        if location is None:
            raise HttpError(422, "Il salone non ha sedi")
    elif location.salon_id != salon.id:
        raise HttpError(400, "Sede non valida")
    return location


def lock_level(product, location) -> StockLevel:
    """La riga della sede, bloccata (creata a zero se manca). Va chiamata col prodotto già bloccato.

    La creazione non può doppiarsi: ogni scrittura delle righe di un prodotto
    passa dal lock del prodotto, e il vincolo unico (prodotto, sede) fa da rete.
    Il lock è solo sulla riga (`of=("self",)`): la sede letta insieme non si
    blocca, se no ogni movimento la terrebbe ferma ai controlli delle chiavi
    esterne degli altri movimenti della stessa sede.
    """
    level = (
        StockLevel.objects.select_for_update(of=("self",))
        .select_related("location")
        .filter(product=product, location=location)
        .first()
    )
    if level is None:
        level = StockLevel.objects.create(
            salon_id=product.salon_id, product=product, location=location, qty=Decimal("0")
        )
    return level


def effective_threshold(level, product) -> Decimal:
    """La scorta minima della sede: la sua se scritta, altrimenti quella del prodotto."""
    return product.min_threshold if level.min_threshold is None else level.min_threshold


def level_state(qty, threshold) -> str:
    """low / warning / ok, con la stessa regola di `Product.stock_state`."""
    if qty <= threshold:
        return "low"
    if qty <= threshold * STOCK_WARNING_FACTOR:
        return "warning"
    return "ok"


def set_level_threshold(product, location, min_threshold, *, actor=None) -> None:
    """Scrive la scorta minima della sede (None = quella del prodotto)."""
    if not stock_by_location(product.salon_id):
        raise HttpError(422, "Le giacenze per sede non sono attive")
    with transaction.atomic():
        locked = Product.objects.select_for_update().get(pk=product.pk)
        level = lock_level(locked, location)
        level.min_threshold = min_threshold
        level.save(update_fields=["min_threshold", "updated_at"])
        shown = "quella del prodotto" if min_threshold is None else format(Decimal(min_threshold).normalize(), "f")
        log_activity(
            locked.salon,
            "product.updated",
            f"Scorta minima di {locked.name} a {location.name}: {shown}",
            actor=actor,
            location=location,
            payload={"product_id": locked.id, "location_id": location.id},
        )


def shop_stock_qty(product, location=None) -> Decimal:
    """La giacenza che vende il negozio online: il totale, o quella della sede di ritiro.

    Con le giacenze per sede il negozio vende la merce della sua sede (quella
    dell'ordine, di serie la predefinita): il totale comprende scaffali di
    altre sedi, che l'ordine non scarica.
    """
    if not stock_by_location(product.salon_id):
        return product.stock_qty
    if location is None:
        location = default_location(product.salon)
    if location is None:
        return product.stock_qty
    level = StockLevel.objects.filter(product_id=product.id, location_id=location.id).values_list("qty", flat=True).first()
    return level if level is not None else Decimal("0")


def shop_stock_map(salon, product_ids) -> dict[int, Decimal] | None:
    """`shop_stock_qty` per molti prodotti in una query; None se le giacenze per sede sono spente."""
    if not stock_by_location(salon.id):
        return None
    location = default_location(salon)
    if location is None:
        return None
    rows = StockLevel.objects.filter(salon=salon, location=location, product_id__in=list(product_ids))
    found = dict(rows.values_list("product_id", "qty"))
    return {pid: found.get(pid, Decimal("0")) for pid in product_ids}


def totals_match(salon) -> list[int]:
    """Gli id dei prodotti la cui somma per sede non torna col totale (diagnostica e test)."""
    sums = dict(
        StockLevel.objects.filter(salon=salon).values("product_id").annotate(s=Sum("qty")).values_list("product_id", "s")
    )
    return [
        p.id for p in Product.objects.filter(salon=salon).order_by("id")
        if sums.get(p.id, Decimal("0")) != p.stock_qty
    ]


# ---- una sede che si elimina o si chiude -----------------------------------------


def move_out_of_deleted_location(location, *, deleting=(), what: str = "eliminata", actor=None) -> None:
    """Prima che `location` si elimini o si chiuda, la sua merce passa alla sede che resta predefinita.

    La riga della sede se ne andrebbe con la sede (CASCADE) e il totale del
    prodotto non tornerebbe più con la somma delle sedi. La merce non sparisce:
    passa con un trasferimento (due movimenti, come quello a mano) alla sede
    predefinita fra quelle che restano (`deleting`: le altre sedi eliminate
    insieme dall'admin), e il registro lo dice. Il movimento in uscita di una
    sede eliminata resta senza sede (SET_NULL); quello di una sede chiusa la
    tiene, come il resto della sua storia. `what`: che cosa succede alla sede,
    nelle parole del motivo e del registro.
    """
    from .models import StockMovement

    salon = location.salon
    others = open_locations(salon).exclude(pk__in={location.pk, *deleting})
    target = others.filter(is_default=True).order_by("id").first() or others.order_by("id").first()
    if target is None:
        return
    with transaction.atomic():
        ids = list(
            StockLevel.objects.filter(location=location).exclude(qty=0).order_by("product_id")
            .values_list("product_id", flat=True)
        )
        moved = []
        for product in Product.objects.select_for_update().filter(pk__in=ids).order_by("id"):
            source = lock_level(product, location)
            if source.qty == 0:
                continue
            dest = lock_level(product, target)
            reason = f"Sede «{location.name}» {what}: merce spostata a «{target.name}»"
            StockMovement.objects.bulk_create([
                StockMovement(salon_id=product.salon_id, product=product, kind=StockMovement.Kind.TRANSFER,
                              qty=-source.qty, reason=reason, location=location),
                StockMovement(salon_id=product.salon_id, product=product, kind=StockMovement.Kind.TRANSFER,
                              qty=source.qty, reason=reason, location=target),
            ])
            StockLevel.objects.filter(pk=dest.pk).update(qty=F("qty") + source.qty)
            StockLevel.objects.filter(pk=source.pk).update(qty=Decimal("0"))
            moved.append(product.name)
        if moved:
            log_activity(
                salon,
                "stock.transferred",
                f"Sede {location.name} {what}: giacenze spostate a {target.name} ({', '.join(moved)})",
                actor=actor,
                location=target,
                payload={"from_location_id": location.id, "location_id": target.id, "products": moved},
            )
