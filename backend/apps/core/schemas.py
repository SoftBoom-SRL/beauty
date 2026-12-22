from datetime import datetime
from decimal import Decimal
from typing import Optional

from ninja import Schema
from pydantic import Field

from .services import location_opening_week


class LocationOut(Schema):
    id: int
    name: str
    address: str
    phone: str
    is_default: bool
    # Prenotabile dalla web app delle clienti (la predefinita lo è sempre).
    bookable_online: bool = False
    opening_hours_week: Optional[dict] = Field(
        None,
        description=(
            "Orari di apertura propri della sede, nel formato di `opening_hours_week` "
            "delle impostazioni; null = segue quelli del salone"
        ),
    )

    closed_at: Optional[datetime] = Field(
        None,
        description=(
            "Quando la sede è stata chiusa (null = aperta). Una sede chiusa non si prenota, non si "
            "incassa e non si sceglie più; la sua storia resta sua"
        ),
    )

    @staticmethod
    def resolve_opening_hours_week(obj):
        return location_opening_week(obj) if hasattr(obj, "salon_id") else None


class LocationRemovedOut(Schema):
    """Com'è finita: `closed` vero se la sede aveva una storia ed è stata chiusa,
    falso se era vuota ed è stata eliminata."""

    ok: bool = True
    closed: bool = False


class LocationIn(Schema):
    name: str = Field(max_length=120)
    address: str = Field("", max_length=255)
    phone: str = Field("", max_length=40)
    is_default: bool = False
    # Facoltativo: senza (la dashboard di prima) resta com'era.
    bookable_online: Optional[bool] = None
    opening_hours_week: Optional[dict] = Field(
        None,
        description=(
            "Orari propri della sede ({\"0\": [[\"09:00\",\"13:00\"]], …}); null o {} = come il "
            "salone. Se manca restano com'erano"
        ),
    )


class GiftCardBonusRule(Schema):
    """Una soglia del bonus della carta VIP: chi carica almeno `min_amount` €
    riceve `bonus` € di credito in più."""

    min_amount: Decimal
    bonus: Decimal


class ExclusiveCardSettings(Schema):
    """La «Exclusive Card», iscrizione annuale a pagamento: `price` per chi si
    iscrive (o torna dopo la scadenza), `renewal_price` per chi rinnova prima
    della scadenza, `product_discount_pct` lo sconto sui prodotti in cassa
    finché è attiva."""

    enabled: bool = False
    price: Decimal = Decimal("0")
    renewal_price: Decimal = Decimal("0")
    product_discount_pct: int = 0


class SettingsOut(Schema):
    logo_url: Optional[str] = None
    brand_color: str
    opening_hours: str = ""
    # {"0": [["09:00","13:00"],["14:00","19:00"]], …, "6": []} — 0 = lunedì
    opening_hours_week: dict = {}
    agenda_fill: str
    slot_recovery: str
    slot_interval_min: int
    # Un bottone solo per check-in e inizio del trattamento (dettaglio appuntamento).
    checkin_starts_treatment: bool = False
    # Il segno «Nuova» sulle clienti mai venute (spento di serie).
    new_client_badge: bool = False
    lastminute_discount_cap: int
    lastminute_monthly_budget: Decimal
    flexible_enabled: bool
    flexible_window_min: int
    flexible_reward_pct: int
    # Informativa privacy del salone, mostrata nel form pubblico /<slug>/hook.
    privacy_policy_url: str = ""
    privacy_holder: str = ""
    # Soglia (ore) sotto la quale una cancellazione è "tardiva" → caparra trattenuta.
    # Derivata da settings.CLIENT_MOVE_CANCEL_MIN_HOURS, sola lettura.
    cancel_min_hours: int
    # Fuso in cui il server calcola gli orari del salone (sola lettura). Serve
    # alle due app per mostrare l'ora della reception e non quella del
    # dispositivo di chi guarda.
    timezone: str = "Europe/Rome"
    # Caparra con scadenza (0 = disattiva) e sollecito (0 = nessuno), in minuti.
    deposit_hold_minutes: int = 0
    deposit_reminder_minutes: int = 0
    # Secondi di attesa prima che un'automazione dell'agenda parta davvero
    # (0 = subito). Serve a non mandare due messaggi quando si corregge
    # l'appuntamento appena inserito.
    automation_delay_seconds: int = 30
    # Motivazioni personalizzate (vuote = predefinite della dashboard).
    cancel_reasons: list[str] = []
    no_show_reasons: list[str] = []
    # Bonus della carta VIP: [{min_amount, bonus}] per soglia crescente; chi
    # carica almeno `min_amount` riceve `bonus` di credito in più (in cassa
    # entra solo quello che paga). Vuota = nessun bonus.
    gift_card_bonus_rules: list[GiftCardBonusRule] = []
    # Exclusive Card (vuota = non attiva).
    exclusive_card: ExclusiveCardSettings = ExclusiveCardSettings()
    # Pagamenti online: Stripe Connect del salone (sola lettura, si gestisce da /api/sales/stripe/connect).
    stripe_connected: bool = False
    # none | incomplete | pending | active (vedi sales.stripe_service.account_state)
    stripe_state: str = "none"
    stripe_connect_available: bool = False
    stripe_account_id: str = ""


# Non `SettingsIn`: django-ninja chiama i componenti OpenAPI con il nome della
# classe, e Treatwell ha il suo `SettingsIn`; in /api/docs ne restava uno solo
# e PUT /api/core/settings risultava accettare il solo `writes_enabled`.
class SalonSettingsIn(Schema):
    default_lang: Optional[str] = None
    brand_color: Optional[str] = None
    opening_hours: Optional[str] = None
    opening_hours_week: Optional[dict] = None
    agenda_fill: Optional[str] = None
    slot_recovery: Optional[str] = None
    slot_interval_min: Optional[int] = None
    checkin_starts_treatment: Optional[bool] = None
    new_client_badge: Optional[bool] = None
    lastminute_discount_cap: Optional[int] = None
    lastminute_monthly_budget: Optional[Decimal] = None
    flexible_enabled: Optional[bool] = None
    flexible_window_min: Optional[int] = None
    flexible_reward_pct: Optional[int] = None
    privacy_policy_url: Optional[str] = None
    privacy_holder: Optional[str] = None
    deposit_hold_minutes: Optional[int] = None
    deposit_reminder_minutes: Optional[int] = None
    automation_delay_seconds: Optional[int] = None
    cancel_reasons: Optional[list[str]] = None
    no_show_reasons: Optional[list[str]] = None
    gift_card_bonus_rules: Optional[list[GiftCardBonusRule]] = None
    exclusive_card: Optional[ExclusiveCardSettings] = None


class SalonOut(Schema):
    id: int
    name: str
    slug: str
    default_lang: str
    currency: str
    locations: list[LocationOut]
    # Le sedi chiuse, per guardarne lo storico (Cassa, Analisi): non si scelgono
    # per niente di nuovo.
    closed_locations: list[LocationOut] = []
    settings: SettingsOut


class DepositRuleOut(Schema):
    id: int
    name: str
    conditions: dict
    amount_type: str
    amount: Decimal
    priority: int
    active: bool


class DepositRuleIn(Schema):
    name: str = Field(max_length=120)
    conditions: dict = {}
    amount_type: str
    amount: Decimal
    priority: int = 0
    active: bool = True


class ActivityLogOut(Schema):
    id: int
    type: str
    summary: str
    actor_name: str
    payload: dict
    created_at: datetime


class ActivityFeedEventOut(Schema):
    """Voce del feed live (sottoinsieme del registro, con l'id dell'autore per
    distinguere le proprie azioni da quelle degli altri)."""

    id: int
    type: str
    summary: str
    actor_id: Optional[int] = None
    actor_name: str
    payload: dict
    created_at: datetime


class OutboxStatusOut(Schema):
    """Stato della consegna dei messaggi (OTP, conferme, promemoria) verso Yourang."""

    configured: bool            # YOURANG_API_URL impostato: senza, nulla parte
    demo: bool = False          # salone dimostrativo: nessun messaggio esce
    skipped: int = 0            # non inviati perché il salone è dimostrativo
    pending: int                # da consegnare adesso (o in ritentativo)
    scheduled: int = 0          # trattenuti fino a un istante futuro (programmati)
    failed: int
    expired: int = 0            # scaduti prima di partire
    sent_24h: int
    oldest_pending_at: Optional[datetime] = None
    last_sent_at: Optional[datetime] = None
    pending_types: list[str] = []


class ActivityFeedOut(Schema):
    cursor: int  # ultimo id noto: da ripassare come `after` alla prossima chiamata
    events: list[ActivityFeedEventOut]


class PublicBrandingOut(Schema):
    name: str
    slug: str
    default_lang: str
    logo_url: Optional[str] = None
    brand_color: str
    address: str = ""
    phone: str = ""
    opening_hours: str = ""
    opening_hours_week: dict = {}
    privacy_policy_url: str = ""
    privacy_holder: str = ""
    timezone: str = "Europe/Rome"
    # Ore minime di preavviso per spostare o annullare: l'app cliente scriveva
    # «24h» a codice fisso, e un salone con una soglia diversa prometteva alle
    # clienti una regola che il server poi non applicava.
    cancel_min_hours: int = 24
    # Più di una sede prenotabile dall'app (`/api/agenda/public/locations`). L'app
    # lo sa così anche quando l'elenco delle sedi non arriva: prima prenotava
    # nella principale senza dirlo (12-04 della revisione del 22/12/2026).
    multi_location: bool = False
