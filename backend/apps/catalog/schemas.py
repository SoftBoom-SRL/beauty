from datetime import datetime
from decimal import Decimal
from typing import Optional

from ninja import Schema
from pydantic import Field

from common.money import MAX_MONEY
from common.validation import MAX_POSITIVE_INT


# ---- Categorie --------------------------------------------------------------


# Il prefisso dell'app serve: django-ninja chiama i componenti OpenAPI con il
# nome della classe, e le `CategoryIn`/`CategoryOut` di listino, etichette e
# magazzino si sovrascrivevano. Ne restava una sola, e il listino risultava
# documentato con `name` invece di `name_it` e `name_en` (voce 24 dei bug
# sospetti del 24/09).
class ServiceCategoryOut(Schema):
    id: int
    name_it: str
    name_en: str
    color: str
    order: int


class ServiceCategoryIn(Schema):
    # Lunghi quanto le colonne: più lunghi, su PostgreSQL erano un 500.
    name_it: str = Field(max_length=120)
    name_en: str = Field("", max_length=120)
    # Assente = «non toccare il colore». Con il default a "#E0E7FF" bastava
    # rinominare una categoria da un modulo che non manda il campo per
    # riportarne il colore al grigio di fabbrica.
    color: Optional[str] = None
    order: int = 0


class ReorderIn(Schema):
    ids: list[int]


# ---- Cabine -------------------------------------------------------------------


CABIN_LOCATION_DESCRIPTION = (
    "Sede in cui sta la cabina; null = vale per tutte le sedi (ogni visita del salone la "
    "occupa). Con una sede conta solo le visite di quella sede."
)


class CabinOut(Schema):
    """Una cabina (o risorsa) del salone, con quante postazioni ha."""

    id: int
    name: str
    quantity: int
    active: bool
    order: int
    location_id: Optional[int] = Field(None, description=CABIN_LOCATION_DESCRIPTION)


class CabinIn(Schema):
    name: str = Field(max_length=120)
    quantity: int = Field(1, ge=1, le=50)
    active: bool = True
    order: int = Field(0, ge=0, le=MAX_POSITIVE_INT)
    # Assente nel PUT = invariata: la finestra delle cabine di prima manda solo
    # nome, postazioni, stato e ordine, e non deve riportare a «tutte le sedi»
    # la cabina di una sede.
    location_id: Optional[int] = Field(
        None, description=CABIN_LOCATION_DESCRIPTION + " Assente nel PUT = invariata."
    )


# ---- Servizi ------------------------------------------------------------------


class ServiceLocationPriceOut(Schema):
    """Il listino del servizio in una sede: vuoto = quello del salone."""

    location_id: int
    price: Optional[Decimal] = Field(None, description="Prezzo in questa sede; null = quello del listino")
    duration_min: Optional[int] = Field(
        None, description="Durata attiva in questa sede; null = quella del listino"
    )
    available: bool = Field(True, description="Falso = in questa sede il servizio non si prenota")
    cabin_id: Optional[int] = Field(
        None, description="Cabina che il servizio occupa in questa sede; null = quella del servizio"
    )


class ServiceLocationPriceIn(Schema):
    location_id: int
    price: Optional[Decimal] = Field(None, ge=0, le=MAX_MONEY)
    duration_min: Optional[int] = Field(None, ge=1, le=24 * 60)
    available: bool = True
    # Assente = la sede tiene la cabina che aveva: la dashboard di prima non
    # manda il campo e non deve cancellare la cabina scelta per la sede.
    cabin_id: Optional[int] = Field(
        None,
        description=(
            "Cabina che il servizio occupa in questa sede, del salone e della sede (o di tutte "
            "le sedi); null = quella del servizio; assente = invariata"
        ),
    )


class ServiceOut(Schema):
    id: int
    category_id: int
    name_it: str
    name_en: str
    description_it: str = ""
    description_en: str = ""
    duration_min: int
    soak_min: int = 0
    price: Decimal
    product_cost: Decimal
    supplier_cost: Decimal
    active: bool
    archived_at: Optional[datetime] = Field(
        None,
        description=(
            "Quando è stato archiviato (un servizio che il salone non fa più); null = non "
            "archiviato. Un servizio archiviato è anche in pausa (`active` falso)."
        ),
    )
    order: int
    cabin_id: Optional[int] = Field(
        None,
        description=(
            "Cabina che il servizio occupa per tutta la sua durata (posa compresa); "
            "null = nessuna. Disponibilità e prenotazioni non mettono due visite nella "
            "stessa cabina oltre le sue postazioni."
        ),
    )
    # "" = il colore della categoria; "#RRGGBB" = un colore suo, personalizzato.
    color: str = Field(
        "", description="Colore del servizio (#RRGGBB); vuoto = quello della categoria"
    )
    is_addon: bool = Field(
        False,
        description=(
            "Aggiuntivo: si fa durante un altro servizio (nail art durante la manicure). "
            "In agenda aggiunge il prezzo, non il tempo: la sua voce dura 0 minuti e va "
            "dopo il servizio a cui si appoggia. `duration_min` resta quella indicativa."
        ),
    )
    addon_adds_time: bool = Field(
        False,
        description=(
            "Solo per un aggiuntivo: vero = allunga la visita della sua durata (la variante "
            "«Capelli lunghi +15'»), fatto subito dopo il servizio a cui si appoggia e dalla "
            "stessa operatrice. Falso = l'aggiuntivo senza tempo."
        ),
    )
    location_prices: list[ServiceLocationPriceOut] = Field(
        default_factory=list,
        description=(
            "Listino per sede: solo le sedi con un prezzo, una durata o una disponibilità "
            "diversi; una sede che non c'è usa il listino del salone."
        ),
    )
    addon_for: list[int] = Field(
        default_factory=list,
        description=(
            "Solo per un aggiuntivo: gli id dei servizi a cui si applica (app e dashboard lo "
            "propongono solo sotto di loro, e la prenotazione lo rifiuta con 422 sotto un altro "
            "servizio). Vuoto = a tutti i servizi."
        ),
    )

    @staticmethod
    def resolve_location_prices(obj):
        return list(obj.location_overrides.all())

    @staticmethod
    def resolve_addon_for(obj):
        return sorted(service.id for service in obj.addon_for.all())


class ServiceIn(Schema):
    category_id: int
    # Nomi lunghi quanto le colonne (120) e ordine dentro PositiveIntegerField:
    # un nome più lungo su PostgreSQL e un ordine negativo anche su SQLite
    # erano un 500 invece di un errore che dice quale campo correggere (bug
    # sospetti del 24/09, voce 21). Lo stesso per prezzo e costi, in colonne
    # numeric(10,2): oltre i cento milioni PostgreSQL rifiuta la riga.
    name_it: str = Field(max_length=120)
    name_en: str = Field("", max_length=120)
    description_it: str = Field("", max_length=600)
    description_en: str = Field("", max_length=600)
    duration_min: int = Field(..., ge=1, le=24 * 60)  # un servizio da zero minuti non esiste
    soak_min: int = Field(0, ge=0, le=24 * 60)
    price: Decimal = Field(..., ge=0, le=MAX_MONEY)
    product_cost: Decimal = Field(Decimal("0"), ge=0, le=MAX_MONEY)
    supplier_cost: Decimal = Field(Decimal("0"), ge=0, le=MAX_MONEY)
    active: bool = True
    order: int = Field(0, ge=0, le=MAX_POSITIVE_INT)
    # Assente = invariata; null = toglie la cabina (vedi `ServiceOut.cabin_id`).
    cabin_id: Optional[int] = None
    # Assente = «non toccare il colore» (come per le categorie): riattivare un
    # servizio dalla lista manda il servizio senza colore, e non deve togliere
    # quello scelto a mano. "" = torna al colore della categoria.
    color: Optional[str] = Field(
        None,
        description="Colore del servizio (#RRGGBB); \"\" = quello della categoria; assente = invariato",
    )
    # Assente = invariato, come il colore: la riattivazione dalla lista manda il
    # servizio senza questo campo, e con un default a False avrebbe tolto in
    # silenzio il segno «aggiuntivo» alla nail art (che da lì in poi avrebbe
    # allungato ogni manicure del suo tempo di listino).
    is_addon: Optional[bool] = Field(
        None,
        description=(
            "Aggiuntivo: si fa durante un altro servizio e in agenda non aggiunge tempo; "
            "assente = invariato (falso per un servizio nuovo)"
        ),
    )
    # Assente = invariato, per lo stesso motivo di `is_addon`.
    addon_adds_time: Optional[bool] = Field(
        None,
        description=(
            "Aggiuntivo che allunga la visita della sua durata (vedi `ServiceOut`); assente = "
            "invariato (falso per un servizio nuovo)"
        ),
    )
    # Assente = invariato, come `is_addon`: la riattivazione dalla lista e la
    # dashboard di prima non lo mandano, e non devono slegare l'aggiuntivo.
    addon_for: Optional[list[int]] = Field(
        None,
        max_length=500,
        description=(
            "Solo per un aggiuntivo: gli id dei servizi del salone a cui si applica; [] = a tutti; "
            "assente = invariato"
        ),
    )
    # Assente = invariato: i moduli che non conoscono i prezzi per sede (la
    # riattivazione dalla lista) non li devono cancellare.
    location_prices: Optional[list[ServiceLocationPriceIn]] = Field(
        None,
        description=(
            "Listino per sede, completo: sostituisce quello di prima (una sede assente torna al "
            "listino del salone per prezzo, durata e prenotabilità, e tiene la sua cabina). "
            "Assente = invariato."
        ),
    )


# ---- Pacchetti ------------------------------------------------------------------


class PackageItemIn(Schema):
    service_id: int
    qty: int = Field(1, ge=1, le=MAX_POSITIVE_INT)  # PositiveIntegerField


class PackageItemOut(Schema):
    id: int
    service_id: int
    qty: int


# Validità massima delle sedute di un pacchetto: dieci anni. Un numero di giorni
# battuto con uno zero in più (36500) è un errore da dire, non una scadenza.
MAX_PACKAGE_VALIDITY_DAYS = 3650


class PackageIn(Schema):
    # Nome e prezzo dentro le loro colonne (120 caratteri, numeric(10,2)): fuori,
    # su PostgreSQL erano un 500.
    name: str = Field(max_length=120)
    description: str = ""
    price: Decimal = Field(..., ge=0, le=MAX_MONEY)
    active: bool = True
    # Assente = «non toccare le righe». Con il default a [] un PUT che cambiava
    # solo il prezzo svuotava il pacchetto dei servizi inclusi.
    items: Optional[list[PackageItemIn]] = None
    # Giorni per usare le sedute dalla vendita; null = senza scadenza. Assente
    # nel PUT = invariata (come `items`): un modulo che non la conosce non deve
    # togliere la scadenza a un pacchetto.
    validity_days: Optional[int] = Field(
        None,
        ge=1,
        le=MAX_PACKAGE_VALIDITY_DAYS,
        description="Giorni di validità delle sedute dalla vendita; null = senza scadenza",
    )


class PackageOut(Schema):
    id: int
    name: str
    description: str
    price: Decimal
    active: bool
    on_sale: bool = Field(
        ...,
        description="Falso se è disattivato o se contiene un servizio archiviato: "
        "la cassa non lo vende e il listino pubblico non lo mostra",
    )
    validity_days: Optional[int] = None
    items: list[PackageItemOut]


# ---- Endpoint pubblici (web app cliente, no auth) ----------------------------


class PublicServiceOut(Schema):
    id: int
    name_it: str
    name_en: str
    description_it: str = ""
    description_en: str = ""
    duration_min: int
    # Minuti di posa dopo il lavoro attivo: la cliente resta in salone. Senza,
    # l'app chiamava «Durata» il solo lavoro — colore 60' + 40' di posa letto
    # «1 h», mentre l'agenda la tiene 1 h 40' (09-07, C4).
    soak_min: int = 0
    price: Decimal
    # Aggiuntivo (nail art, scrub): non si prenota da solo. L'app lo offre come
    # «Aggiungi» dopo il servizio principale, e non ne conta il tempo.
    is_addon: bool = False
    # Aggiuntivo che invece allunga la visita della sua durata («Capelli lunghi +15'»).
    addon_adds_time: bool = False
    # I servizi sotto cui l'app propone l'aggiuntivo; vuoto = sotto tutti.
    addon_for: list[int] = Field(
        default_factory=list,
        description="Solo per un aggiuntivo: gli id dei servizi a cui si applica; vuoto = a tutti",
    )

    @staticmethod
    def resolve_addon_for(obj):
        return sorted(service.id for service in obj.addon_for.all())


class PublicCategoryOut(Schema):
    id: int
    name_it: str
    name_en: str
    color: str
    services: list[PublicServiceOut]


class PublicPackageItemOut(Schema):
    service_id: int
    name_it: str
    name_en: str
    soak_min: int = 0  # come in PublicServiceOut (C4)
    qty: int


class PublicPackageOut(Schema):
    id: int
    name: str
    description: str
    price: Decimal
    # Entro quanti giorni dall'acquisto vanno fatte le sedute (null = nessun limite).
    validity_days: Optional[int] = None
    items: list[PublicPackageItemOut]
