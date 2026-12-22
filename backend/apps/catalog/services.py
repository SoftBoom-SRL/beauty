"""Logica del catalogo: righe dei pacchetti, ordine delle categorie, archivio
dei servizi, listino per sede, listino pubblico.

api.py controlla permessi e tetti per IP e legge con `salon_get` la riga che
l'endpoint modifica (i test sostituiscono quella lettura per simulare la
sincronizzazione con Yourang che scrive nel frattempo); qui si scrivono le
righe dei pacchetti e l'ordine delle categorie, e si compone l'uscita pubblica.
"""

from decimal import Decimal
from typing import NamedTuple

from django.db import transaction
from django.db.models import Exists, OuterRef, Prefetch, prefetch_related_objects
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.services import default_location, open_locations
from common.permissions import open_location
from common.utils import salon_get

from .models import Cabin, Package, PackageItem, Service, ServiceCategory, ServiceLocationOverride


def packages_on_sale(salon):
    """I pacchetti che si vendono adesso: attivi e senza servizi in archivio.

    Archiviata la pedicure, «Mani e piedi» restava nel listino dell'app e in
    cassa, e si incassavano sedute di un trattamento che il salone non fa più
    (07-05 della revisione del 22/12/2026). Un servizio solo in pausa non ferma
    la vendita: torna. Per un pacchetto già letto: `archived_services`.
    """
    archived = PackageItem.objects.filter(package=OuterRef("pk"), service__archived_at__isnull=False)
    return Package.objects.filter(~Exists(archived), salon=salon, active=True)


def archived_services(package: Package) -> list[Service]:
    """I servizi del pacchetto finiti in archivio: finché ne ha, non si vende."""
    return [item.service for item in package.items.all() if item.service.archived_at]


def package_out(package: Package) -> dict:
    prefetch_related_objects([package], "items__service")
    return {
        "id": package.id,
        "name": package.name,
        "description": package.description,
        "price": package.price,
        "active": package.active,
        "on_sale": package.active and not archived_services(package),
        "validity_days": package.validity_days,
        "items": list(package.items.all()),
    }


def sync_package_items(ctx, package: Package, items: list[dict]) -> None:
    """Ricrea integralmente gli items del pacchetto (spec: ricreati a ogni update).

    Prima si risolvono TUTTI i servizi (404 se uno non è del salone), poi si
    cancella e ricrea: un id sbagliato non deve lasciare il pacchetto senza righe.
    """
    resolved = [
        (salon_get(Service, ctx, item["service_id"]), item.get("qty", 1)) for item in items
    ]
    package.items.all().delete()
    for service, qty in resolved:
        PackageItem.objects.create(package=package, service=service, qty=qty)


def set_category_order(salon, ids: list[int]) -> None:
    """Ordine delle categorie = posizione in `ids`; si ignorano gli id di altri saloni.

    Tutto in una transazione, con le categorie del salone bloccate e rilette.
    Ogni categoria si salvava per conto suo: due riordini insieme (due
    postazioni, un doppio invio) si mescolavano, e un errore a metà lasciava
    l'ordine in parte nuovo e in parte vecchio, anche nel listino dell'app
    (voce 27 dei bug sospetti del 24/09). Il lock prende tutte le categorie
    del salone, in ordine di id: due riordini si mettono in fila anche quando
    non elencano le stesse categorie.
    """
    with transaction.atomic():
        categories = {
            c.id: c
            for c in ServiceCategory.objects.select_for_update().filter(salon=salon).order_by("id")
        }
        for order, cat_id in enumerate(ids):
            category = categories.get(cat_id)
            if category is None:
                continue
            if category.order != order:
                category.order = order
                category.save(update_fields=["order"])


def set_service_archived(service: Service, archived: bool) -> None:
    """Archivia il servizio (`archived=True`) o lo toglie dall'archivio.

    Archiviandolo va anche in pausa: un servizio archiviato ma attivo sarebbe
    prenotabile dall'app cliente pur essendo sparito dalla lista. Togliendolo
    dall'archivio resta in pausa: torna fra i servizi del listino e si
    riattiva a mano, quando si vuole, come ogni servizio in pausa.
    """
    if archived:
        service.active = False
        service.archived_at = service.archived_at or timezone.now()
    else:
        service.archived_at = None
    # Solo queste due colonne: un save() completo riscriverebbe anche
    # `yourang_item_id` letto a inizio richiesta (vedi update_service).
    service.save(update_fields=["active", "archived_at"])


# ---- Listino per sede -----------------------------------------------------------


class LocationTerms(NamedTuple):
    """Le condizioni di un servizio in una sede: prezzo, durata attiva, se si prenota, cabina."""

    price: Decimal
    duration_min: int
    available: bool
    # la cabina che il servizio occupa lì (None = nessuna)
    cabin_id: int | None = None


def _location_id(location):
    """L'id della sede: accetta la sede, il suo id o None."""
    return getattr(location, "pk", location)


def location_override(service: Service, location) -> ServiceLocationOverride | None:
    """La riga del listino di quella sede per il servizio; None senza sede o senza riga.

    Usa le righe già lette con `prefetch_related("location_overrides")` (listini e
    ricerca degli orari: una query per elenco, non una per servizio), altrimenti
    le legge.
    """
    location_id = _location_id(location)
    if location_id is None:
        return None
    cached = getattr(service, "_prefetched_objects_cache", {}).get("location_overrides")
    if cached is not None:
        return next((row for row in cached if row.location_id == location_id), None)
    return ServiceLocationOverride.objects.filter(service=service, location_id=location_id).first()


def terms_for(service: Service, location) -> LocationTerms:
    """Prezzo, durata, prenotabilità e cabina del servizio nella sede: l'aiuto unico.

    Senza sede, o senza una riga per quella sede, il listino del salone: è il
    comportamento di sempre, e quello di ogni salone che non configura niente.
    Prezzo, durata o cabina vuoti nella riga = quelli del listino. Lo usano la
    prenotazione (lo snapshot sulla voce della visita), la ricerca degli orari
    (la durata), le cabine (quale cabina occupa la voce di una visita in quella
    sede), il listino pubblico e l'assistente vocale: un solo posto che decide,
    perché l'orario proposto e il prezzo mostrato siano quelli che la conferma
    applica.
    """
    override = location_override(service, location)
    if override is None:
        return LocationTerms(service.price, service.duration_min, True, service.cabin_id)
    return LocationTerms(
        service.price if override.price is None else override.price,
        service.duration_min if override.duration_min is None else override.duration_min,
        override.available,
        service.cabin_id if override.cabin_id is None else override.cabin_id,
    )


def price_for(service: Service, location) -> Decimal:
    """Il prezzo del servizio nella sede (vedi `terms_for`)."""
    return terms_for(service, location).price


def duration_for(service: Service, location) -> int:
    """La durata attiva del servizio nella sede (vedi `terms_for`); la posa resta quella del listino."""
    return terms_for(service, location).duration_min


def available_at(service: Service, location) -> bool:
    """Falso se in quella sede il servizio non si prenota (vedi `terms_for`)."""
    return terms_for(service, location).available


def cabin_for(service: Service, location) -> int | None:
    """L'id della cabina che il servizio occupa nella sede (vedi `terms_for`); None = nessuna."""
    return terms_for(service, location).cabin_id


def overrides_for_location(location) -> Prefetch:
    """Il prefetch delle sole righe di quella sede, per `location_override` su un elenco."""
    return Prefetch(
        "location_overrides",
        queryset=ServiceLocationOverride.objects.filter(location_id=_location_id(location)),
    )


# La riga non dice niente della cabina (`cabin_id` assente): resta quella di prima.
KEEP_CABIN = object()

# I valori di una riga che non cambia niente: «nessuna riga» vuol dire già
# «listino del salone».
_PLAIN_ROW = {"price": None, "duration_min": None, "available": True, "cabin_id": None}


def clean_location_prices(ctx, rows: list[dict]) -> list[dict]:
    """Le righe del listino per sede da scrivere, validate PRIMA di toccare il servizio.

    `rows` sono i dizionari delle righe con i soli campi arrivati (si distingue
    `cabin_id` assente da `cabin_id: null`). Ogni sede deve essere del salone
    (404 altrimenti, con `salon_get`) e comparire una volta sola (400); la
    cabina deve essere del salone (404) e stare in quella sede o in tutte (400:
    una cabina di un'altra sede lì non c'è, e la sede resterebbe senza nessun
    vincolo). Un id sbagliato non deve lasciare il servizio salvato a metà.

    Cabina: con `cabin_id` la riga la cambia (null = quella del servizio);
    senza, la sede tiene la cabina che aveva. La dashboard di prima, rimasta
    aperta durante l'aggiornamento, manda le righe senza `cabin_id` e non deve
    cancellare la cabina scelta da quella nuova.
    """
    cleaned, seen = [], set()
    for row in rows:
        location = open_location(ctx, row["location_id"])
        if location.id in seen:
            raise HttpError(400, "Una sede compare due volte nei prezzi per sede")
        seen.add(location.id)
        cabin = KEEP_CABIN
        if "cabin_id" in row:
            cabin = salon_get(Cabin, ctx, row["cabin_id"]) if row["cabin_id"] is not None else None
            if cabin is not None and cabin.location_id not in (None, location.id):
                raise HttpError(400, f"La cabina «{cabin.name}» è di un'altra sede: a {location.name} non c'è")
        cleaned.append({
            "location": location,
            "price": row.get("price"),
            "duration_min": row.get("duration_min"),
            "available": row.get("available", True),
            "cabin": cabin,
        })
    return cleaned


def set_location_prices(service: Service, rows: list[dict]) -> bool:
    """Sostituisce il listino per sede del servizio con `rows` (da `clean_location_prices`).

    Le sedi assenti tornano al listino del salone per prezzo, durata e
    prenotabilità; la cabina scelta per la sede resta (la cambia solo una riga
    con `cabin_id`, vedi `clean_location_prices`). Una riga che non cambia più
    niente si toglie. Tutto in una transazione: a metà, una sede avrebbe il
    prezzo nuovo e un'altra quello vecchio. Ritorna vero se qualcosa è cambiato
    (per il registro attività). Le visite già prenotate non cambiano: la loro
    voce tiene il prezzo concordato.
    """
    with transaction.atomic():
        current = {
            row.location_id: row
            # le sedi chiuse no: chi salva non le vede, e se riaprono ritrovano il loro listino
            for row in ServiceLocationOverride.objects.select_for_update(of=("self",)).filter(
                service=service, location__closed_at__isnull=True
            )
        }
        wanted = {row["location"].id: row for row in rows}
        changed = False
        for loc_id, existing in current.items():
            if loc_id not in wanted:
                # assente: tiene solo la cabina, se ne ha una
                wanted[loc_id] = {"location": existing.location_id, "price": None, "duration_min": None,
                                  "available": True, "cabin": KEEP_CABIN}
        for loc_id, row in wanted.items():
            existing = current.get(loc_id)
            values = {key: row[key] for key in ("price", "duration_min", "available")}
            cabin = row["cabin"]
            values["cabin_id"] = (
                (existing.cabin_id if existing is not None else None) if cabin is KEEP_CABIN
                else getattr(cabin, "pk", None)
            )
            if values == _PLAIN_ROW:
                if existing is not None:
                    existing.delete()
                    changed = True
            elif existing is None:
                ServiceLocationOverride.objects.create(service=service, location=row["location"], **values)
                changed = True
            elif any(getattr(existing, key) != value for key, value in values.items()):
                for key, value in values.items():
                    setattr(existing, key, value)
                existing.save(update_fields=list(values))
                changed = True
    return changed


def clean_addon_for(ctx, ids) -> list[Service]:
    """I servizi a cui si applica un aggiuntivo (`Service.addon_for`), validati prima di salvare.

    Devono essere del salone (404 altrimenti, come `salon_get`): un id
    sbagliato non deve lasciare il servizio salvato a metà.
    """
    wanted = set(ids)
    found = list(Service.objects.filter(salon=ctx.salon, id__in=wanted))
    if len(found) != len(wanted):
        raise HttpError(404, "Servizio non trovato")
    return found


def public_location(salon, location_id):
    """La sede chiesta da un endpoint pubblico: None se non indicata, 404 se non è una sede aperta del salone."""
    if location_id is None:
        return None
    location = open_locations(salon).filter(id=location_id).first()
    if location is None:
        raise HttpError(404, "Sede non trovata")
    return location


def public_price_list(salon, location=None) -> list[dict]:
    """Listino pubblico: categorie in ordine, ciascuna con i suoi servizi attivi.

    Con i prezzi e le durate della sede (`terms_for`) e senza i servizi che lì
    non si prenotano. Senza sede, quella su cui prenotano l'app cliente e
    l'assistente vocale (`core.services.default_location`): il listino che la
    cliente legge è quello che la prenotazione le applica. Un salone senza
    listino per sede vede il listino di sempre.

    I servizi restano gli oggetti del modello (l'assistente vocale ne legge gli
    attributi); prezzo e durata della sede si scrivono sull'oggetto appena
    letto, che serve solo per la risposta e non si salva mai.
    """
    location = location if location is not None else default_location(salon)
    # i servizi a cui si applica ogni aggiuntivo, in una query per tutto il listino
    services = Service.objects.filter(active=True).order_by("order", "id").prefetch_related("addon_for")
    if location is not None:
        services = services.prefetch_related(overrides_for_location(location))
    categories = ServiceCategory.objects.filter(salon=salon).order_by("order", "id").prefetch_related(
        Prefetch("services", queryset=services)
    )
    out = []
    for c in categories:
        listed = []
        for service in c.services.all():
            terms = terms_for(service, location)
            if not terms.available:
                continue
            service.price, service.duration_min = terms.price, terms.duration_min
            listed.append(service)
        out.append({
            "id": c.id,
            "name_it": c.name_it,
            "name_en": c.name_en,
            "color": c.color,
            "services": listed,
        })
    return out


def public_package_list(salon) -> list[dict]:
    """Pacchetti in vendita, con la validità e i servizi inclusi (nome, posa, quantità)."""
    packages = packages_on_sale(salon).prefetch_related("items__service")
    return [
        {
            "id": p.id,
            "name": p.name,
            "description": p.description,
            "price": p.price,
            "validity_days": p.validity_days,
            "items": [
                {
                    "service_id": item.service_id,
                    "name_it": item.service.name_it,
                    "name_en": item.service.name_en,
                    "soak_min": item.service.soak_min,
                    "qty": item.qty,
                }
                for item in p.items.all()
            ],
        }
        for p in packages
    ]
