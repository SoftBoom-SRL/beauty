"""La forma di un profilo di salone dimostrativo: i dati, senza logica.

Un profilo (es. `newconceptnails.py`) descrive un salone vero che si vuole
mostrare a un potenziale cliente: sedi, listino, operatrici e turni, accessi,
abitudini delle clienti, magazzino, fedeltà. Il costruttore (`builder.py`) lo
trasforma in un salone dimostrativo con lo storico, l'agenda di oggi e le
prenotazioni dei prossimi giorni. Un profilo nuovo è un modulo nuovo con un
`PROFILE` e una riga in `apps.core.showcase.PROFILES`.

Orari in «HH:MM», prezzi in stringa (diventano Decimal), giorni della
settimana 0 = lunedì come in `SalonSettings.opening_hours_week`.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class LocationSpec:
    key: str
    name: str
    address: str
    phone: str = ""
    # Orari propri della sede (formato di `opening_hours_week`); None = quelli del salone.
    hours: dict | None = None


@dataclass(frozen=True)
class AccountSpec:
    email: str
    first_name: str
    last_name: str
    owner: bool = False
    # Ruolo di sistema (accounts.services.DEFAULT_ROLES) per chi non è titolare.
    role: str = ""
    # Profilo sede: le chiavi delle sedi che vede; vuoto = tutte.
    locations: tuple = ()


@dataclass(frozen=True)
class ShiftSpec:
    weekdays: tuple
    start: str
    end: str
    break_start: str = ""
    break_end: str = ""
    # La sede del turno per chi gira fra le sedi; "" = la sede dell'operatrice.
    location: str = ""


@dataclass(frozen=True)
class OperatorSpec:
    key: str
    first_name: str
    last_name: str
    role_title: str
    color: str
    hourly_cost: str
    # La sede dell'operatrice; "" = gira fra le sedi (turni con la loro sede).
    location: str
    shifts: tuple
    # Chiavi dei servizi che sa fare (aggiuntivi compresi).
    skills: tuple


@dataclass(frozen=True)
class CategorySpec:
    key: str
    name_it: str
    name_en: str
    color: str


@dataclass(frozen=True)
class ServiceSpec:
    key: str
    category: str
    name_it: str
    name_en: str
    price: str
    # Minuti. Per un aggiuntivo senza tempo è la durata indicativa del listino:
    # nella visita la sua voce dura 0 (agenda.services.addons).
    duration: int
    product_cost: str
    addon: bool = False
    adds_time: bool = False
    # Aggiuntivo legato solo a questi servizi (`Service.addon_for`); vuoto = a tutti.
    addon_for: tuple = ()
    # Peso nella scelta di un aggiuntivo durante una visita (0 = mai a caso).
    weight: float = 0


@dataclass(frozen=True)
class HabitSpec:
    """Un tipo di cliente: quanto spesso torna e che cosa fa di solito."""

    key: str
    # Peso fra le clienti adulte (0 = solo per chi lo riceve esplicitamente).
    weight: float
    # Giorni fra una visita e la successiva (estremi compresi).
    cadence: tuple
    # (servizio, peso) del trattamento principale della visita.
    services: tuple
    # (servizio, probabilità) di un secondo trattamento nella stessa visita (mani + piedi).
    companions: tuple = ()


@dataclass(frozen=True)
class SupplierSpec:
    key: str
    name: str
    email: str
    phone: str = ""
    notes: str = ""


@dataclass(frozen=True)
class ProductSpec:
    key: str
    name: str
    category: str
    supplier: str
    usage: str  # internal / retail / mixed (inventory.Product.Usage)
    purchase_price: str
    sale_price: str
    # Scorta minima di ogni sede.
    threshold: int
    # Giacenza a fine costruzione per sede (chiave della sede → pezzi).
    stock: dict
    reorder_qty: int = 10
    unit: str = ""
    brand: str = ""
    # Peso nella scelta del prodotto comprato al banco (0 = non si vende).
    weight: float = 0
    # Pezzi usati in cabina ogni settimana per sede (solo uso interno).
    weekly_use: int = 0


@dataclass(frozen=True)
class AbsenceSpec:
    operator: str
    # Giorni da oggi (negativi = nel passato) e durata in giorni.
    offset: int
    days: int
    type: str  # staff.Absence.Type
    note: str = ""


@dataclass(frozen=True)
class AutomationSpec:
    name: str
    event: str  # automations.Automation.Event
    direction: str
    value: int
    unit: str
    preview: str = ""


@dataclass(frozen=True)
class ShowcaseProfile:
    slug: str
    name: str
    brand_color: str
    # Orari del salone (formato di `opening_hours_week`).
    hours: dict
    locations: tuple
    accounts: tuple
    categories: tuple
    services: tuple
    operators: tuple
    habits: tuple
    # Clienti (le bambine, intestate alla mamma, sono in più).
    clients: int
    kids: int
    first_names: tuple
    male_first_names: tuple
    kid_first_names: tuple
    last_names: tuple
    # (origine, peso) delle clienti storiche e di quelle arrivate nel periodo.
    origins_historic: tuple
    origins_new: tuple
    # (ruolo, nome, colore). I ruoli che il costruttore sa assegnare: «vip» (chi
    # ha speso di più), «loyal» (clienti di lunga data che tornano spesso),
    # «new» (arrivate nell'ultimo mese), «bride» (tre spose, con la loro nota),
    # «student» (fra i 19 e i 25 anni, con il 10 % sui trattamenti).
    labels: tuple
    notes: tuple
    blacklist_reasons: tuple
    cancel_reasons: tuple
    no_show_reasons: tuple
    visit_notes: tuple
    app_notes: tuple
    suppliers: tuple
    product_categories: tuple  # (chiave, nome, colore)
    products: tuple
    absences: tuple
    automations: tuple
    loyalty: dict
    package: dict
    welcome_coupon: dict
    gift_card_values: tuple
    communication: dict = field(default_factory=dict)
    privacy_holder: str = ""
    # Le abitudini (chiavi di `habits`) dei clienti uomini e delle bambine, e
    # quelle fra cui si scelgono le due clienti della lista nera.
    male_habit: str = ""
    kid_habit: str = ""
    blacklist_habits: tuple = ()
    bride_note: str = ""
    # Seme del generatore: stesso giorno, stesso salone.
    seed: int = 2026
