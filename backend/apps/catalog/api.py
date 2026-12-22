"""Catalogo: categorie servizi, servizi (listino), pacchetti.

Letture base → solo `staff_auth`. Scritture → scope "pricing".
Endpoint pubblici (`/public/...`) senza auth: usati dalla web app cliente prima
del login per mostrare listino e pacchetti del salone (solo elementi attivi).
"""

from typing import Optional

from django.db import transaction
from django.db.models.deletion import ProtectedError
from ninja import Router
from ninja.errors import HttpError

from apps.core.services import get_salon_by_slug, log_activity
from common import ratelimit
from common.auth import staff_auth
from common.permissions import open_location, require_scope
from common.schemas import OkOut
from common.utils import salon_get
from common.validation import MAX_POSITIVE_INT, require_hex_color, validate_category_in

from .models import Cabin, Package, Service, ServiceCategory
from .schemas import (
    CabinIn,
    CabinOut,
    PackageIn,
    PackageOut,
    PublicCategoryOut,
    PublicPackageOut,
    ReorderIn,
    ServiceCategoryIn,
    ServiceCategoryOut,
    ServiceIn,
    ServiceOut,
)
from .services import (
    clean_addon_for,
    clean_location_prices,
    package_out,
    public_location,
    public_package_list,
    public_price_list,
    set_category_order,
    set_location_prices,
    set_service_archived,
    sync_package_items,
)

router = Router(tags=["catalog"])

DEFAULT_CATEGORY_COLOR = "#E0E7FF"
# PositiveIntegerField: oltre questo valore il database rifiuta la riga e al
# client arriva un 500 invece del 400 che gli dice cosa correggere.
MAX_CATEGORY_ORDER = MAX_POSITIVE_INT

# Endpoint pubblici senza auth: stesso tetto per IP della disponibilità in agenda.
PUBLIC_CATALOG_MAX_PER_WINDOW = 120
PUBLIC_CATALOG_WINDOW_SECONDS = 300


# ---- Cabine --------------------------------------------------------------------


def _cabin_location(ctx, location_id):
    """La sede aperta del salone con quell'id (404 se è di un altro salone), None = tutte le sedi."""
    return open_location(ctx, location_id) if location_id is not None else None


@router.get("/cabins", auth=staff_auth, response=list[CabinOut])
def list_cabins(request):
    """Le cabine del salone (cabina piedi, laser, solarium…) con le loro postazioni."""
    return Cabin.objects.filter(salon=request.auth.salon)


@router.post("/cabins", auth=staff_auth, response=CabinOut)
def create_cabin(request, data: CabinIn):
    """Crea una cabina. `quantity` = quante visite possono usarla insieme."""
    ctx = request.auth
    require_scope(ctx, "pricing")
    name = data.name.strip()
    if not name:
        raise HttpError(400, "Dai un nome alla cabina")
    payload = {**data.dict(), "name": name}
    payload["location"] = _cabin_location(ctx, payload.pop("location_id"))
    cabin = Cabin.objects.create(salon=ctx.salon, **payload)
    log_activity(
        ctx.salon, "cabin.created", f"Cabina creata: {cabin.name}",
        actor=ctx.user, location=cabin.location_id, payload={"cabin_id": cabin.id},
    )
    return cabin


@router.put("/cabins/{int:cabin_id}", auth=staff_auth, response=CabinOut)
def update_cabin(request, cabin_id: int, data: CabinIn):
    """Cambia nome, postazioni o stato di una cabina."""
    ctx = request.auth
    require_scope(ctx, "pricing")
    cabin = salon_get(Cabin, ctx, cabin_id)
    name = data.name.strip()
    if not name:
        raise HttpError(400, "Dai un nome alla cabina")
    payload = {**data.dict(), "name": name}
    location_id = payload.pop("location_id")
    if "location_id" in data.model_fields_set:  # assente = resta la sede di prima
        payload["location"] = _cabin_location(ctx, location_id)
        # Scelta come cabina di un'altra sede nei «Prezzi per sede»: spostata,
        # là non ci sarebbe più e il servizio resterebbe senza nessun vincolo.
        if payload["location"] is not None:
            elsewhere = (
                cabin.service_overrides.exclude(location=payload["location"])
                .select_related("location", "service").first()
            )
            if elsewhere is not None:
                raise HttpError(
                    400,
                    f"«{cabin.name}» è la cabina di {elsewhere.service.name_it} a {elsewhere.location.name} "
                    "(Prezzi per sede): cambiala lì prima di spostarla",
                )
    for field, value in payload.items():
        setattr(cabin, field, value)
    cabin.save()
    log_activity(
        ctx.salon, "cabin.updated", f"Cabina aggiornata: {cabin.name}",
        actor=ctx.user, location=cabin.location_id, payload={"cabin_id": cabin.id},
    )
    return cabin


@router.delete("/cabins/{int:cabin_id}", auth=staff_auth, response=OkOut)
def delete_cabin(request, cabin_id: int):
    """Elimina una cabina: i servizi che la usavano restano senza cabina, e le sedi
    che la usavano nei prezzi per sede tornano alla cabina del servizio."""
    ctx = request.auth
    require_scope(ctx, "pricing")
    cabin = salon_get(Cabin, ctx, cabin_id)
    name = cabin.name
    cabin.delete()
    log_activity(
        ctx.salon, "cabin.deleted", f"Cabina eliminata: {name}",
        actor=ctx.user, location=cabin.location_id, payload={"cabin_id": cabin_id},
    )
    return OkOut()


# ---- Categorie servizi -------------------------------------------------------


@router.get("/categories", auth=staff_auth, response=list[ServiceCategoryOut])
def list_categories(request):
    return request.auth.salon.service_categories.all()


@router.post("/categories", auth=staff_auth, response=ServiceCategoryOut)
def create_category(request, data: ServiceCategoryIn):
    ctx = request.auth
    require_scope(ctx, "pricing")
    validate_category_in(data, max_order=MAX_CATEGORY_ORDER)
    payload = data.dict()
    payload["color"] = (payload["color"] or DEFAULT_CATEGORY_COLOR).strip()
    category = ServiceCategory.objects.create(salon=ctx.salon, **payload)
    log_activity(
        ctx.salon,
        "category.created",
        f"Categoria creata: {category.name_it}",
        actor=ctx.user,
        payload={"category_id": category.id},
    )
    return category


@router.put("/categories/{int:category_id}", auth=staff_auth, response=ServiceCategoryOut)
def update_category(request, category_id: int, data: ServiceCategoryIn):
    ctx = request.auth
    require_scope(ctx, "pricing")
    validate_category_in(data, max_order=MAX_CATEGORY_ORDER)
    category = salon_get(ServiceCategory, ctx, category_id)
    payload = data.dict()
    # Colore assente = invariato: un modulo che manda solo nome e ordine non
    # deve riportare al grigio di fabbrica una categoria colorata a mano.
    color = payload.pop("color")
    if color is not None:
        category.color = color.strip()
    for name, value in payload.items():
        setattr(category, name, value)
    category.save()
    log_activity(
        ctx.salon,
        "category.updated",
        f"Categoria aggiornata: {category.name_it}",
        actor=ctx.user,
        payload={"category_id": category.id},
    )
    return category


@router.delete("/categories/{int:category_id}", auth=staff_auth, response=OkOut)
def delete_category(request, category_id: int):
    ctx = request.auth
    require_scope(ctx, "pricing")
    category = salon_get(ServiceCategory, ctx, category_id)
    name_it = category.name_it
    try:
        category.delete()
    except ProtectedError:
        # Anche i servizi archiviati tengono la categoria (le visite passate li
        # citano): «servizi collegati» su una categoria che nella lista sembra
        # vuota, perché i suoi servizi sono tutti in archivio, non si capiva.
        if not category.services.filter(archived_at__isnull=True).exists():
            raise HttpError(
                400,
                "Impossibile eliminare: la categoria ha servizi archiviati; "
                "spostali in un'altra categoria",
            )
        raise HttpError(400, "Impossibile eliminare: categoria con servizi collegati")
    log_activity(
        ctx.salon,
        "category.deleted",
        f"Categoria eliminata: {name_it}",
        actor=ctx.user,
        payload={"category_id": category_id},
    )
    return OkOut()


@router.post("/categories/reorder", auth=staff_auth, response=list[ServiceCategoryOut])
def reorder_categories(request, data: ReorderIn):
    ctx = request.auth
    require_scope(ctx, "pricing")
    set_category_order(ctx.salon, data.ids)
    log_activity(
        ctx.salon,
        "category.reordered",
        "Categorie riordinate",
        actor=ctx.user,
        payload={"ids": data.ids},
    )
    return ServiceCategory.objects.filter(salon=ctx.salon).order_by("order", "id")


# ---- Servizi ------------------------------------------------------------------


def _service_color(color: str) -> str:
    """Il colore del servizio da salvare: "" (quello della categoria) o #RRGGBB."""
    color = (color or "").strip().upper()
    if color:
        require_hex_color(color)
    return color


def _service_cabin(ctx, cabin_id):
    """La cabina del salone con quell'id (404 se è di un altro salone), None se vuoto."""
    return salon_get(Cabin, ctx, cabin_id) if cabin_id is not None else None


def _location_price_rows(data: ServiceIn):
    """Le righe del listino per sede con i soli campi arrivati (None = listino assente).

    Serve a distinguere `cabin_id` assente (la sede tiene la sua cabina) da
    `cabin_id: null` (torna quella del servizio): vedi `clean_location_prices`.
    """
    if data.location_prices is None:
        return None
    return [row.dict(exclude_unset=True) for row in data.location_prices]


@router.get("/services", auth=staff_auth, response=list[ServiceOut])
def list_services(request, category_id: Optional[int] = None, active: Optional[bool] = None):
    ctx = request.auth
    qs = Service.objects.filter(salon=ctx.salon)
    if category_id is not None:
        qs = qs.filter(category_id=category_id)
    if active is not None:
        qs = qs.filter(active=active)
    # il listino per sede e gli aggiuntivi di ogni servizio, in una query sola ciascuno
    return qs.prefetch_related("location_overrides", "addon_for").order_by("category__order", "order", "id")


@router.post("/services", auth=staff_auth, response=ServiceOut)
def create_service(request, data: ServiceIn):
    ctx = request.auth
    require_scope(ctx, "pricing")
    payload = data.dict()
    category = salon_get(ServiceCategory, ctx, payload.pop("category_id"))
    payload["color"] = _service_color(payload["color"])
    payload["is_addon"] = bool(payload["is_addon"])  # assente = un servizio normale
    payload["addon_adds_time"] = bool(payload["addon_adds_time"])
    payload["cabin"] = _service_cabin(ctx, payload.pop("cabin_id"))
    # validato prima di creare: una sede sbagliata non lascia un servizio a metà
    payload.pop("location_prices")
    location_prices = _location_price_rows(data)
    location_rows = clean_location_prices(ctx, location_prices) if location_prices else []
    addon_for = payload.pop("addon_for")
    addon_targets = clean_addon_for(ctx, addon_for) if addon_for else []
    with transaction.atomic():
        service = Service.objects.create(salon=ctx.salon, category=category, **payload)
        if location_rows:
            set_location_prices(service, location_rows)
        if addon_targets:
            service.addon_for.set(addon_targets)
    log_activity(
        ctx.salon,
        "service.created",
        f"Servizio creato: {service.name_it}",
        actor=ctx.user,
        payload={"service_id": service.id},
    )
    return service


@router.put("/services/{int:service_id}", auth=staff_auth, response=ServiceOut)
def update_service(request, service_id: int, data: ServiceIn):
    ctx = request.auth
    require_scope(ctx, "pricing")
    service = salon_get(Service, ctx, service_id)
    old_price = service.price
    payload = data.dict()
    service.category = salon_get(ServiceCategory, ctx, payload.pop("category_id"))
    # Assente = listino per sede invariato. Si valida prima di scrivere: una
    # sede di un altro salone non deve lasciare il servizio salvato a metà.
    payload.pop("location_prices")
    location_prices = _location_price_rows(data)
    location_rows = clean_location_prices(ctx, location_prices) if location_prices is not None else None
    cabin_id = payload.pop("cabin_id")
    if "cabin_id" in data.model_fields_set:  # assente = resta la cabina di prima
        payload["cabin"] = _service_cabin(ctx, cabin_id)
    addon_for = payload.pop("addon_for")  # assente (None) = invariato
    addon_targets = clean_addon_for(ctx, addon_for) if addon_for is not None else None
    if payload["color"] is None:
        del payload["color"]  # assente: resta quello di prima
    else:
        payload["color"] = _service_color(payload["color"])
    if payload["is_addon"] is None:
        # Assente: resta com'era. Le visite già in agenda non cambiano in
        # nessuno dei due versi: le loro voci tengono il tempo concordato.
        del payload["is_addon"]
    if payload["addon_adds_time"] is None:
        del payload["addon_adds_time"]  # assente: resta com'era, come `is_addon`
    for name, value in payload.items():
        setattr(service, name, value)
    fields = [*payload.keys(), "category"]
    if service.active and service.archived_at:
        # Riattivato dalla sua scheda: esce anche dall'archivio. Attivo e
        # archiviato insieme sarebbe prenotabile ma nascosto dalla lista.
        service.archived_at = None
        fields.append("archived_at")
    # Solo le colonne del modulo: il save() completo riscriveva anche
    # `yourang_item_id` con il valore letto a inizio richiesta, e la voce
    # collegata dalla sincronizzazione nel frattempo tornava vuota — al giro
    # dopo la sync ne creava una seconda su Yourang (18-07).
    with transaction.atomic():
        service.save(update_fields=fields)
        location_changed = location_rows is not None and set_location_prices(service, location_rows)
        if addon_targets is not None:
            service.addon_for.set(addon_targets)
    log_activity(
        ctx.salon,
        "service.updated",
        f"Servizio aggiornato: {service.name_it}",
        actor=ctx.user,
        payload={"service_id": service.id},
    )
    if location_changed:
        log_activity(
            ctx.salon,
            "service.location_prices_changed",
            f"Prezzi per sede aggiornati: {service.name_it}",
            actor=ctx.user,
            payload={"service_id": service.id},
        )
    if service.price != old_price:
        log_activity(
            ctx.salon,
            "service.price_changed",
            f"Prezzo aggiornato: {service.name_it}",
            actor=ctx.user,
            payload={"old": str(old_price), "new": str(service.price)},
        )
    return service


@router.delete("/services/{int:service_id}", auth=staff_auth, response=OkOut)
def delete_service(request, service_id: int):
    ctx = request.auth
    require_scope(ctx, "pricing")
    service = salon_get(Service, ctx, service_id)
    service.active = False
    service.save(update_fields=["active"])
    log_activity(
        ctx.salon,
        "service.deleted",
        f"Servizio disattivato: {service.name_it}",
        actor=ctx.user,
        payload={"service_id": service.id},
    )
    return OkOut()


@router.post("/services/{int:service_id}/archive", auth=staff_auth, response=ServiceOut)
def archive_service(request, service_id: int):
    """Archivia un servizio che il salone non fa più.

    Esce dalla lista dei servizi (la si ritrova col filtro «Archiviati») e,
    come uno in pausa, non si prenota più; le visite passate e i pacchetti
    che lo contengono lo tengono, con il suo nome e il suo colore. Un pacchetto
    con un servizio archiviato non si vende più (`on_sale` falso); le sedute già
    vendute lo staff le prenota lo stesso. Si ripristina con
    `POST /services/{id}/restore`."""
    ctx = request.auth
    require_scope(ctx, "pricing")
    service = salon_get(Service, ctx, service_id)
    set_service_archived(service, True)
    log_activity(
        ctx.salon,
        "service.archived",
        f"Servizio archiviato: {service.name_it}",
        actor=ctx.user,
        payload={"service_id": service.id},
    )
    return service


@router.post("/services/{int:service_id}/restore", auth=staff_auth, response=ServiceOut)
def restore_service(request, service_id: int):
    """Toglie un servizio dall'archivio: torna nella lista, in pausa, e si
    riattiva quando si vuole."""
    ctx = request.auth
    require_scope(ctx, "pricing")
    service = salon_get(Service, ctx, service_id)
    set_service_archived(service, False)
    log_activity(
        ctx.salon,
        "service.restored",
        f"Servizio ripristinato dall'archivio: {service.name_it}",
        actor=ctx.user,
        payload={"service_id": service.id},
    )
    return service


# ---- Pacchetti ------------------------------------------------------------------


@router.get("/packages", auth=staff_auth, response=list[PackageOut])
def list_packages(request):
    ctx = request.auth
    qs = Package.objects.filter(salon=ctx.salon).prefetch_related("items__service")
    return [package_out(p) for p in qs]


@router.post("/packages", auth=staff_auth, response=PackageOut)
@transaction.atomic
def create_package(request, data: PackageIn):
    ctx = request.auth
    require_scope(ctx, "pricing")
    payload = data.dict()
    items = payload.pop("items") or []
    package = Package.objects.create(salon=ctx.salon, **payload)
    sync_package_items(ctx, package, items)
    log_activity(
        ctx.salon,
        "package.created",
        f"Pacchetto creato: {package.name}",
        actor=ctx.user,
        payload={"package_id": package.id},
    )
    return package_out(package)


@router.put("/packages/{int:package_id}", auth=staff_auth, response=PackageOut)
@transaction.atomic
def update_package(request, package_id: int, data: PackageIn):
    """Tutto o niente: se un servizio non esiste il pacchetto resta com'era
    (righe e prezzo compresi), invece di restare svuotato a metà."""
    ctx = request.auth
    require_scope(ctx, "pricing")
    package = salon_get(Package, ctx, package_id)
    payload = data.dict()
    items = payload.pop("items")
    # `validity_days` assente = invariata; null = senza scadenza. Il null da
    # solo non distingue i due casi: un modulo che non conosce il campo
    # toglierebbe la scadenza al pacchetto a ogni salvataggio.
    if "validity_days" not in data.dict(exclude_unset=True):
        payload.pop("validity_days")
    # `items` assente = righe invariate. Prima il default era la lista vuota:
    # un PUT che cambiava solo nome o prezzo cancellava i servizi del pacchetto,
    # e il pacchetto continuava a essere venduto senza contenere più nulla.
    if items is not None:
        sync_package_items(ctx, package, items)
    for name, value in payload.items():
        setattr(package, name, value)
    # Come per i servizi: il save() completo riportava indietro il
    # `yourang_item_id` scritto dalla sincronizzazione nel frattempo (18-07).
    package.save(update_fields=list(payload.keys()))
    log_activity(
        ctx.salon,
        "package.updated",
        f"Pacchetto aggiornato: {package.name}",
        actor=ctx.user,
        payload={"package_id": package.id},
    )
    return package_out(package)


@router.delete("/packages/{int:package_id}", auth=staff_auth, response=OkOut)
def delete_package(request, package_id: int):
    ctx = request.auth
    require_scope(ctx, "pricing")
    package = salon_get(Package, ctx, package_id)
    package.active = False
    package.save(update_fields=["active"])
    log_activity(
        ctx.salon,
        "package.deleted",
        f"Pacchetto disattivato: {package.name}",
        actor=ctx.user,
        payload={"package_id": package.id},
    )
    return OkOut()


# ---- Endpoint pubblici (web app cliente, no auth) ----------------------------


@router.get("/public/services", response=list[PublicCategoryOut])
def public_services(request, salon: str, location_id: Optional[int] = None):
    """Listino pubblico raggruppato per categoria (ordinata), solo servizi attivi.

    Prezzi e durate sono quelli della sede `location_id`, senza i servizi che lì non
    si prenotano; senza `location_id`, quelli della sede su cui prenota l'app (la
    predefinita). Un salone senza listino per sede ha ovunque il suo listino."""
    s = get_salon_by_slug(salon)
    ratelimit.enforce_public(
        request, s, "services", PUBLIC_CATALOG_MAX_PER_WINDOW, PUBLIC_CATALOG_WINDOW_SECONDS
    )
    return public_price_list(s, public_location(s, location_id))


@router.get("/public/packages", response=list[PublicPackageOut])
def public_packages(request, salon: str):
    """Pacchetti in vendita, con dettaglio dei servizi inclusi."""
    s = get_salon_by_slug(salon)
    ratelimit.enforce_public(
        request, s, "packages", PUBLIC_CATALOG_MAX_PER_WINDOW, PUBLIC_CATALOG_WINDOW_SECONDS
    )
    return public_package_list(s)
