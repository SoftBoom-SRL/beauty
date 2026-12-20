"""Costruttore di un salone dimostrativo da un profilo (`profile.ShowcaseProfile`).

Il salone nasce con `Salon.is_demo` (non manda messaggi, `--reset` lo può
cancellare) e con quello che serve perché chi lo prova lo trovi vivo:

- sedi con i loro orari, accessi (titolare e reception con il profilo sede),
  listino con gli aggiuntivi, operatrici con turni per sede e assenze;
- clienti inventate con abitudini (ogni quanto tornano, che cosa fanno, chi
  preferiscono), etichette, note, consensi, qualcuna in lista nera;
- lo storico dei giorni passati: visite nei turni delle operatrici, incassate
  con le funzioni della cassa (`sales.checkout.checkout_appointment`,
  `sales.services.finalize_sale`), con aggiuntivi, prodotti, buono di
  benvenuto, gift card e pacchetti; poche disdette e no-show;
- oggi: il mattino incassato, chi è in poltrona adesso, il pomeriggio
  prenotato (con `agenda.services.appointments.create_appointment`);
- i prossimi giorni sempre più radi, la lista d'attesa, il magazzino diviso
  fra le sedi con movimenti veri, fedeltà, automazioni.

Le funzioni di dominio scrivono «adesso»: ogni riga che nasce per una visita
del passato (vendita, pagamenti, registro attività, movimenti di magazzino,
premi fedeltà, eventi) viene riportata subito all'ora di quella visita
(`_Stamper`), così cassa, analisi e storico la contano nel suo giorno.

Tutto dipende da un `random.Random` con il seme del profilo e dalla data di
oggi nel fuso del salone: lanciato due volte lo stesso giorno dà lo stesso
salone (i codici di gift card e buoni no: li estrae la loro funzione).
"""

import datetime as dt
import random
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from types import SimpleNamespace

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Max, OuterRef, Q, Subquery, Sum
from django.utils import timezone
from ninja.errors import HttpError

from apps.accounts.models import Membership, Role, User
from apps.agenda.models import Appointment, AppointmentService, UndoEntry, WaitlistEntry
from apps.automations.models import Automation
from apps.catalog.models import Package, PackageItem, Service, ServiceCategory
from apps.clients.models import Client, ClientCategory, ClientNote
from apps.core.models import ActivityLog, Location, OutboxEvent, Salon, SalonSettings
from apps.inventory.models import (
    Product,
    ProductCategory,
    PurchaseOrder,
    PurchaseOrderLine,
    StockMovement,
    Supplier,
)
from apps.marketing.models import Communication, Coupon, GiftCard, LoyaltyAccount, LoyaltyProgram
from apps.sales.models import Payment, Sale
from apps.staff.models import Absence, LeaveAllowance, Operator, WeeklyShift
from common.auth import StaffContext
from common.money import CENT
from common.phone import canonical_phone, phone_key

from .profile import ShowcaseProfile

# Visite al giorno per operatrice nei giorni passati (estremi compresi); oggi
# di più, perché chi apre la demo trovi l'agenda piena.
VISITS_PER_DAY = (4, 6)
TODAY_VISITS = (6, 8)
# Fra due visite: multipli della griglia dell'agenda.
GRID_MIN = 15
# Quote degli esiti di una visita passata.
NO_SHOW_RATE = 0.02
CANCEL_RATE = 0.04
LATE_SHARE = 0.35
# Clienti arrivate durante il periodo (le altre sono storiche, importate).
NEW_SHARE = 0.33
MEN_SHARE = 0.04
# Prenotazioni dall'app sul totale.
APP_SHARE = 0.15
FUTURE_APP_SHARE = 0.22
# Vendite di soli prodotti al banco: probabilità al giorno per sede.
WALK_IN_RATE = 0.3
GIFT_CARDS = 12
# Le nuove di oggi per sede: il segno «Nuova» in agenda.
NEW_TODAY_PER_LOCATION = 2
WAITLIST_PER_LOCATION = 3
DEPOSIT = Decimal("20.00")


@dataclass
class ShowcaseResult:
    salon: Salon
    password: str
    counts: dict
    # Visite pianificate che l'agenda ha rifiutato (fuori turno, sovrapposte).
    rejected: int = 0
    # Oggi entrambe le sedi sono chiuse: niente agenda di oggi.
    closed_today: bool = False


def refusal(profile: ShowcaseProfile) -> str:
    """Perché il salone del profilo non si può creare qui ("" = si può).

    Lo slug di un salone vero (anche come slug di prima, i link vecchi delle
    sue clienti) non si tocca; un accesso del profilo che è già di un salone
    vero, o un account amministrativo, nemmeno: il seed gli cambierebbe la
    password e gli darebbe la porta della demo.
    """
    taken = Salon.objects.filter(Q(slug=profile.slug) | Q(previous_slug=profile.slug)).exclude(is_demo=True).first()
    if taken is not None:
        return (
            f"Lo slug «{profile.slug}» è già del salone «{taken.name}», che non è dimostrativo: "
            "non lo tocco (--reset cancella solo il salone dimostrativo del profilo)."
        )
    for spec in profile.accounts:
        user = User.objects.filter(email__iexact=spec.email).first()
        if user is None:
            continue
        if user.is_staff or user.is_superuser:
            return f"L'utente {user.email} è un account amministrativo: il seed non lo modifica."
        real = user.memberships.select_related("salon").exclude(salon__is_demo=True).first()
        if real is not None:
            return (
                f"L'utente {user.email} fa parte del salone «{real.salon.name}», che non è "
                "dimostrativo: il seed non lo modifica."
            )
    return ""


def build_showcase(profile: ShowcaseProfile, *, password: str, days: int = 90, future_days: int = 21):
    """Crea il salone dimostrativo di `profile` e ritorna un `ShowcaseResult`.

    Va chiamata dentro la transazione di chi la lancia (il comando
    `seed_showcase`), dopo `refusal` e dopo aver cancellato la demo di prima:
    qui c'è anche una transazione, che da sola tiene insieme la costruzione.
    """
    with transaction.atomic():
        return _Builder(profile, password=password, days=days, future_days=future_days).build()


# ---- Stato durante la costruzione -------------------------------------------------


@dataclass(eq=False)
class _Client:
    obj: Client
    habit: object
    home: str | None  # chiave della sede; None = va in tutte e due
    preferred: str | None
    active_from: dt.date
    next_due: dt.date
    addon_rate: float
    buy_rate: float
    new: bool
    student: bool = False
    no_shows_needed: int = 0
    blacklist_reason: str = ""
    blocked_from: dt.date | None = None
    last_no_show: dt.date | None = None
    wants_package: bool = False
    package_left: int = 0
    gift_from: dt.date | None = None
    welcome_used: bool = False
    first_booked: dt.datetime | None = None
    closed_visits: int = 0
    days: set = field(default_factory=set)
    # Codici veri, scritti mentre lo storico si costruisce.
    package_code: str = ""
    gift_code: str = ""


@dataclass(eq=False)
class _Visit:
    day: dt.date
    location: str
    operator: str
    client: _Client
    start: dt.datetime
    items: list  # [(servizio, durata nella visita, prezzo)]
    outcome: str  # closed / no_show / cancelled / in_progress / open
    booked_at: dt.datetime
    via: str = Appointment.CreatedVia.DASHBOARD
    requested: bool | None = None
    late: bool = False
    reason: str = ""
    note: str = ""
    client_note: str = ""
    products: list = field(default_factory=list)
    coupon: bool = False
    use_package: bool = False
    buy_package: bool = False
    use_gift: bool = False
    deposit: bool = False
    appointment: Appointment | None = None

    @property
    def minutes(self) -> int:
        return sum(duration for _service, duration, _price in self.items)

    @property
    def end(self) -> dt.datetime:
        return self.start + dt.timedelta(minutes=self.minutes)


@dataclass(eq=False)
class _Event:
    """Qualcosa che succede al banco in un momento del giorno (fuori dalle visite)."""

    at: dt.datetime
    kind: str  # walk_in / gift_card / internal_use
    location: str
    client: _Client | None = None
    recipient: _Client | None = None
    products: list = field(default_factory=list)  # [(prodotto, pezzi)]
    value: str = ""
    operator: str = ""


class _Stamper:
    """Riporta all'istante voluto le righe che le funzioni di dominio scrivono «adesso».

    Registro attività, eventi, movimenti di magazzino, buoni, gift card e
    iscrizioni alla fedeltà nascono con l'ora vera: si ricordano gli id già
    visti e dopo ogni operazione le righe nuove del salone prendono l'ora
    dell'operazione (la fine della visita, il carico di magazzino…). Vendita e
    pagamenti li riporta `_Builder._stamp_sale`, che sa quale vendita.
    """

    def __init__(self, salon):
        self.salon = salon
        # (modello, il filtro che porta al salone, i campi da riportare)
        self.tracked = (
            (ActivityLog, "salon", ("created_at",)),
            (OutboxEvent, "salon", ("created_at", "due_at")),
            (StockMovement, "salon", ("created_at",)),
            (Coupon, "salon", ("created_at",)),
            (GiftCard, "salon", ("created_at",)),
            (LoyaltyAccount, "program__salon", ("joined_at",)),
        )
        self.marks = {
            model: model.objects.aggregate(top=Max("id"))["top"] or 0 for model, _path, _fields in self.tracked
        }

    def _tops(self) -> dict:
        """L'ultimo id del salone per ogni modello seguito, in una query sola.

        Si chiama dopo ogni visita incassata dello storico: sei query per volta
        erano un quinto del tempo del comando.
        """
        tops = {
            f"top{index}": Subquery(
                model.objects.filter(**{path: OuterRef("pk")}).order_by("-id").values("id")[:1]
            )
            for index, (model, path, _fields) in enumerate(self.tracked)
        }
        row = Salon.objects.filter(pk=self.salon.pk).values(**tops).first()
        return {model: row[f"top{index}"] for index, (model, _path, _fields) in enumerate(self.tracked)}

    def stamp(self, at) -> None:
        for model, top in self._tops().items():
            mark = self.marks[model]
            if top is None or top <= mark:
                continue
            path, fields = next((p, f) for m, p, f in self.tracked if m is model)
            rows = model.objects.filter(**{path: self.salon}, id__gt=mark, id__lte=top)
            rows.update(**{name: at for name in fields})
            if model is GiftCard:
                rows.filter(paid_at__isnull=False).update(paid_at=at)
            self.marks[model] = top


def _ascii(text: str) -> str:
    """Testo senza accenti né segni, per gli indirizzi email inventati."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return "".join(ch for ch in plain.lower() if ch.isalnum())


# ---- Il costruttore -------------------------------------------------------------


class _Builder:
    def __init__(self, profile: ShowcaseProfile, *, password: str, days: int, future_days: int):
        self.p = profile
        self.password = password
        self.days = max(0, int(days))
        self.future_days = max(0, int(future_days))
        self.rng = random.Random(profile.seed)
        self.now = timezone.now()
        self.today = timezone.localdate(self.now)
        self.first_day = self.today - dt.timedelta(days=self.days)
        # Il salone «esiste» da qualche giorno prima dello storico.
        self.setup_at = self._at(self.first_day - dt.timedelta(days=3), 9 * 60)
        self.rejected = 0
        self.serves = {}

    # -- tempo -----------------------------------------------------------------------

    def _at(self, day: dt.date, minute: int) -> dt.datetime:
        """L'istante del giorno `day` a `minute` minuti dalla mezzanotte, nel fuso del salone."""
        return timezone.make_aware(dt.datetime.combine(day, dt.time(minute // 60, minute % 60)))

    # -- costruzione -----------------------------------------------------------------

    def build(self) -> ShowcaseResult:
        self._foundation()
        self.stamper = _Stamper(self.salon)
        self._catalog()
        self._staff()
        self._clients()
        self._marketing()
        self._products()
        self.stamper.stamp(self.setup_at)

        self._plan()
        self._stock_in()
        for day in sorted(self.past_visits):
            self._run_past_day(day)
        self._run_today()
        self._run_future()
        self._waitlist()
        self._after_history()
        UndoEntry.objects.filter(salon=self.salon).delete()
        return ShowcaseResult(
            salon=self.salon,
            password=self.password,
            counts=self._counts(),
            rejected=self.rejected,
            closed_today=not self.today_visits,
        )

    # -- salone, sedi, accessi ------------------------------------------------------

    def _foundation(self):
        from apps.accounts.provisioning import create_salon_foundation  # lazy
        from apps.core.services import (  # lazy
            normalize_opening_hours_week,
            opening_hours_text,
            set_location_opening_hours,
        )

        p = self.p
        main, *others = p.locations
        self.salon, first = create_salon_foundation(
            p.name, p.slug, location_name=main.name, address=main.address, phone=main.phone, is_demo=True,
        )
        Location.objects.filter(pk=first.pk).update(bookable_online=True)
        self.locations = {main.key: first}
        for spec in others:
            self.locations[spec.key] = Location.objects.create(
                salon=self.salon, name=spec.name, address=spec.address, phone=spec.phone, bookable_online=True,
            )
        week = normalize_opening_hours_week(p.hours)
        SalonSettings.objects.filter(salon=self.salon).update(
            brand_color=p.brand_color,
            opening_hours_week=week,
            opening_hours=opening_hours_text(week),
            # Lo storico qui è tutto in Youty: il segno «Nuova» è affidabile.
            new_client_badge=True,
            privacy_holder=p.privacy_holder,
        )
        for spec in p.locations:
            if spec.hours:
                set_location_opening_hours(self.locations[spec.key], spec.hours)
        self.salon.refresh_from_db()

        roles = {role.name: role for role in Role.objects.filter(salon=self.salon)}
        self.users = {}
        for spec in p.accounts:
            user = User.objects.filter(email__iexact=spec.email).first()
            if user is None:
                user = User.objects.create_user(
                    email=spec.email, password=self.password, first_name=spec.first_name,
                    last_name=spec.last_name,
                )
            else:
                user.set_password(self.password)
                user.first_name, user.last_name, user.is_active = spec.first_name, spec.last_name, True
                user.save()
            membership = Membership.objects.create(
                user=user, salon=self.salon, is_owner=spec.owner,
                role=None if spec.owner else roles[spec.role],
            )
            if spec.locations:
                membership.locations.set([self.locations[key] for key in spec.locations])
            key = "owner" if spec.owner else spec.locations[0] if len(spec.locations) == 1 else spec.email
            self.users.setdefault(key, user)
        self.owner = self.users["owner"]

    def _desk(self, location_key: str):
        """Chi sta alla cassa di quella sede: la sua reception, o il titolare."""
        return self.users.get(location_key, self.owner)

    # -- listino -------------------------------------------------------------------

    def _catalog(self):
        p = self.p
        categories = {}
        for order, spec in enumerate(p.categories):
            categories[spec.key] = ServiceCategory.objects.create(
                salon=self.salon, name_it=spec.name_it, name_en=spec.name_en, color=spec.color, order=order,
            )
        self.services = {}
        self.service_specs = {}
        for order, spec in enumerate(p.services):
            self.services[spec.key] = Service.objects.create(
                salon=self.salon, category=categories[spec.category], name_it=spec.name_it,
                name_en=spec.name_en, duration_min=spec.duration, price=Decimal(spec.price),
                product_cost=Decimal(spec.product_cost), is_addon=spec.addon, addon_adds_time=spec.adds_time,
                order=order,
            )
            self.service_specs[spec.key] = spec
        for spec in p.services:
            if spec.addon_for:
                self.services[spec.key].addon_for.set([self.services[key] for key in spec.addon_for])
        package = p.package
        self.package = Package.objects.create(
            salon=self.salon, name=package["name"], description=package["description"],
            price=Decimal(package["price"]), validity_days=package["validity_days"],
        )
        PackageItem.objects.create(package=self.package, service=self.services[package["service"]], qty=package["qty"])

    # -- operatrici ----------------------------------------------------------------

    def _staff(self):
        p = self.p

        def minutes(hhmm: str):
            if not hhmm:
                return None
            hours, mins = hhmm.split(":")
            return int(hours) * 60 + int(mins)

        self.operators = {}
        self.skills = {}
        for order, spec in enumerate(p.operators):
            operator = Operator.objects.create(
                salon=self.salon, location=self.locations.get(spec.location), first_name=spec.first_name,
                last_name=spec.last_name, color=spec.color, role_title=spec.role_title,
                hourly_cost=Decimal(spec.hourly_cost), order=order,
                employed_from=self.first_day - dt.timedelta(days=400 + 90 * order),
            )
            operator.services.set([self.services[key] for key in spec.skills])
            for shift in spec.shifts:
                for weekday in shift.weekdays:
                    WeeklyShift.objects.create(
                        operator=operator, week_index=0, weekday=weekday, start_min=minutes(shift.start),
                        end_min=minutes(shift.end), break_start_min=minutes(shift.break_start),
                        break_end_min=minutes(shift.break_end),
                        location=self.locations.get(shift.location) if shift.location else None,
                    )
            LeaveAllowance.objects.create(
                operator=operator, year=self.today.year, vacation_days=Decimal("26.0"), permit_hours=Decimal("32.0"),
            )
            self.operators[spec.key] = operator
            self.skills[spec.key] = set(spec.skills)
        for spec in p.absences:
            start = self.today + dt.timedelta(days=spec.offset)
            Absence.objects.create(
                operator=self.operators[spec.operator], date_from=start,
                date_to=start + dt.timedelta(days=spec.days - 1), type=spec.type, note=spec.note,
            )
        # Turni, assenze e impostazioni letti una volta: `shift_windows` li legge
        # per ogni operatrice e ogni giorno dello storico.
        self.operator_rows = {
            op.id: op
            for op in Operator.objects.filter(salon=self.salon)
            .select_related("salon__settings")
            .prefetch_related("shifts", "absences", "shift_overrides")
        }

    # -- clienti ---------------------------------------------------------------------

    def _clients(self):
        p, rng = self.p, self.rng
        habits = {habit.key: habit for habit in p.habits}
        adult = [habit for habit in p.habits if habit.weight > 0]
        # Per ruolo (vedi `ShowcaseProfile.labels`): il nome è quello del profilo.
        self.labels = {
            role: ClientCategory.objects.create(salon=self.salon, name=name, color=color, order=order)
            for order, (role, name, color) in enumerate(p.labels)
        }
        pairs = [(first, last) for first in p.first_names for last in p.last_names]
        rng.shuffle(pairs)
        male_pairs = [(first, last) for first in p.male_first_names for last in p.last_names]
        rng.shuffle(male_pairs)
        men = round(p.clients * MEN_SHARE) if p.male_habit else 0
        new_count = round(p.clients * NEW_SHARE)
        new_flags = [True] * new_count + [False] * (p.clients - new_count)
        rng.shuffle(new_flags)
        location_keys = [spec.key for spec in p.locations]
        rows, states = [], []
        for index in range(p.clients):
            male = index < men
            first, last = (male_pairs if male else pairs)[index]
            habit = habits[p.male_habit] if male else rng.choices(adult, [h.weight for h in adult])[0]
            home = rng.choices(location_keys + [None], [94 / len(location_keys)] * len(location_keys) + [6])[0]
            new = new_flags[index] and self.days > 0
            born = dt.date(rng.randint(1962, 2005), rng.randint(1, 12), rng.randint(1, 28))
            known_year = rng.random() > 0.12
            if new:
                active = self.first_day + dt.timedelta(days=rng.randint(1, max(1, self.days)))
                since = active
                origin = rng.choices([o for o, _w in p.origins_new], [w for _o, w in p.origins_new])[0]
            else:
                active = self.first_day
                span = max(30, (self.first_day - dt.date(2018, 3, 1)).days - 150)
                since = dt.date(2018, 3, 1) + dt.timedelta(days=rng.randint(0, span))
                origin = rng.choices([o for o, _w in p.origins_historic], [w for _o, w in p.origins_historic])[0]
            low, high = habit.cadence
            next_due = active if new else self.first_day + dt.timedelta(days=rng.randint(0, high))
            email = f"{_ascii(first)}.{_ascii(last)}{index % 97}@example.com" if rng.random() < 0.75 else ""
            client = Client(
                salon=self.salon, first_name=first, last_name=last,
                phone=canonical_phone(f"+39 300 0{index + 1:06d}"),
                email=email, lang="en" if rng.random() < 0.04 else "it",
                gender=Client.Gender.MALE if male else Client.Gender.FEMALE,
                birthday=born if known_year else born.replace(year=Client.BIRTHDAY_YEAR_UNKNOWN),
                birthday_year_known=known_year, since=since, origin=origin,
                consents={"privacy": True, "marketing": rng.random() < 0.62, "card_charge": False},
            )
            client.phone_key = phone_key(client.phone)
            rows.append(client)
            age = self.today.year - born.year
            states.append(_Client(
                obj=client, habit=habit, home=home,
                preferred=None, active_from=active, next_due=next_due,
                addon_rate=rng.uniform(0.05, 0.55), buy_rate=rng.uniform(0.02, 0.12), new=new,
                student="student" in self.labels and not male and 19 <= age <= 25 and rng.random() < 0.45,
            ))
        Client.objects.bulk_create(rows)

        # Le bambine: schede senza telefono, intestate alla mamma.
        mothers = [c for c in states if c.obj.gender == Client.Gender.FEMALE and c.home and not c.new]
        kids = []
        for index, mother in enumerate(rng.sample(mothers, min(p.kids if p.kid_habit else 0, len(mothers)))):
            born = dt.date(self.today.year - rng.randint(6, 12), rng.randint(1, 12), rng.randint(1, 28))
            kid = Client(
                salon=self.salon, first_name=p.kid_first_names[index % len(p.kid_first_names)],
                last_name=mother.obj.last_name, contact_client=mother.obj, gender=Client.Gender.FEMALE,
                birthday=born, since=mother.obj.since, origin="Passaparola",
                consents={"privacy": True, "marketing": False, "card_charge": False},
            )
            kids.append(kid)
            states.append(_Client(
                obj=kid, habit=habits[p.kid_habit], home=mother.home, preferred=None, active_from=self.first_day,
                next_due=self.first_day + dt.timedelta(days=rng.randint(0, 60)), addon_rate=0.1, buy_rate=0,
                new=False,
            ))
        Client.objects.bulk_create(kids)
        self.clients = states

        # La preferita, fra chi lavora nella sua sede e sa fare quello che fa di solito.
        for state in states:
            if rng.random() < 0.55:
                fit = [key for key in self.operators if self._serves(key, state) and self._works_at(key, state.home)]
                state.preferred = rng.choice(fit) if fit else None

        # Le nuove di oggi, per il segno «Nuova» in agenda.
        if self.days > 0:
            for key in self.locations:
                fresh = [c for c in states if c.new and c.home == key and c.obj.gender == Client.Gender.FEMALE]
                for state in rng.sample(fresh, min(NEW_TODAY_PER_LOCATION, len(fresh))):
                    state.active_from = state.next_due = self.today

        # Lista nera: chi ha saltato più appuntamenti senza avvisare (nello storico).
        historic = [c for c in states if not c.new and c.obj.phone and c.habit.key in p.blacklist_habits]
        for state, reason in zip(rng.sample(historic, min(len(p.blacklist_reasons), len(historic))),
                                 p.blacklist_reasons):
            state.no_shows_needed, state.blacklist_reason = 3, reason
        # Il pacchetto prepagato: clienti affezionate al trattamento del pacchetto.
        flash = [
            c for c in states
            if not c.new and c.habit.services[0][0] == p.package["service"] and c.home and not c.no_shows_needed
        ]
        for state in rng.sample(flash, min(p.package["buyers"], len(flash))):
            state.wants_package = True

        through = Client.categories.through
        links = []
        if "student" in self.labels:
            links += [through(client_id=c.obj.id, clientcategory_id=self.labels["student"].id) for c in states if c.student]
        brides = []
        if "bride" in self.labels:
            women = [c for c in states if c.obj.gender == Client.Gender.FEMALE and not c.obj.contact_client_id]
            brides = rng.sample(women, min(3, len(women)))
            links += [through(client_id=c.obj.id, clientcategory_id=self.labels["bride"].id) for c in brides]
        through.objects.bulk_create(links)

        notes = []
        for state in rng.sample(states, round(len(states) * 0.09)):
            notes.append(ClientNote(client=state.obj, text=rng.choice(p.notes), author=self.owner))
        if p.bride_note:
            notes += [ClientNote(client=state.obj, text=p.bride_note, author=self.owner) for state in brides]
        ClientNote.objects.bulk_create(notes)
        ClientNote.objects.filter(client__salon=self.salon).update(created_at=self.setup_at, updated_at=self.setup_at)

    def _serves(self, operator_key: str, client: _Client) -> bool:
        key = (operator_key, client.habit.key)
        if key not in self.serves:
            skills = self.skills[operator_key]
            self.serves[key] = any(service in skills for service, _weight in client.habit.services)
        return self.serves[key]

    def _works_at(self, operator_key: str, location_key: str | None) -> bool:
        spec = next(s for s in self.p.operators if s.key == operator_key)
        if location_key is None:
            return True
        if spec.location:
            return spec.location == location_key
        return any(shift.location == location_key for shift in spec.shifts)

    # -- fedeltà, buoni, automazioni ------------------------------------------------

    def _marketing(self):
        from apps.automations.services import definition, publish_definition  # lazy

        p = self.p
        loyalty = p.loyalty
        LoyaltyProgram.objects.create(
            salon=self.salon, name=loyalty["name"], type=LoyaltyProgram.Type.POINTS,
            earn_metric=LoyaltyProgram.EarnMetric.PER_EURO, earn_ratio=Decimal(loyalty["earn_ratio"]),
            reward_type=LoyaltyProgram.RewardType.COUPON_AMOUNT, reward_value=Decimal(loyalty["reward_value"]),
            threshold=loyalty["threshold"], points_expiry_months=loyalty["points_expiry_months"],
            color=p.brand_color,
        )
        welcome = p.welcome_coupon
        self.welcome = Coupon.objects.create(
            salon=self.salon, code=welcome["code"], kind=Coupon.Kind.PERCENT, value=Decimal(welcome["percent"]),
            origin=Coupon.Origin.MANUAL, max_uses=None,
            expires_at=self.now + dt.timedelta(days=welcome["valid_days"]),
        )
        for spec in p.automations:
            automation = Automation.objects.create(
                salon=self.salon, name=spec.name, event=spec.event, offset_direction=spec.direction,
                offset_value=spec.value, offset_unit=spec.unit, message_preview=spec.preview,
            )
            publish_definition(self.salon, definition(automation))
        if p.communication:
            Communication.objects.create(
                salon=self.salon, title=p.communication["title"], body=p.communication["body"],
                audience_type=Communication.AudienceType.LABELS,
                audience=[self.labels[name].id for name in p.communication["labels"]],
            )

    # -- magazzino (anagrafica) ----------------------------------------------------

    def _products(self):
        from apps.inventory import locations as stock_locations  # lazy

        p = self.p
        suppliers = {
            spec.key: Supplier.objects.create(
                salon=self.salon, name=spec.name, email=spec.email, phone=spec.phone, notes=spec.notes,
            )
            for spec in p.suppliers
        }
        categories = {
            key: ProductCategory.objects.create(salon=self.salon, name=name, color=color, order=order)
            for order, (key, name, color) in enumerate(p.product_categories)
        }
        self.products = {}
        self.product_specs = {}
        for spec in p.products:
            self.products[spec.key] = Product.objects.create(
                salon=self.salon, name=spec.name, brand=spec.brand,
                category=categories[spec.category], usage=spec.usage, package_unit=spec.unit,
                supplier=suppliers[spec.supplier], purchase_price=Decimal(spec.purchase_price),
                sale_price=Decimal(spec.sale_price), min_threshold=spec.threshold, reorder_qty=spec.reorder_qty,
            )
            self.product_specs[spec.key] = spec
        # Le giacenze per sede, accese con la funzione del magazzino (merce ancora a zero).
        if len(self.locations) > 1:
            stock_locations.enable(self.salon, actor=self.owner)

    # -- pianificazione ----------------------------------------------------------------

    def _plan(self):
        """Decide tutto (visite, esiti, acquisti) prima di scrivere: il magazzino deve sapere quanto serve."""
        from apps.staff.services import shift_windows  # lazy

        rng = self.rng
        self.past_visits = defaultdict(list)
        self.past_events = defaultdict(list)
        self.today_visits = []
        self.future_visits = []
        self._plan_gift_cards()
        for offset in range(-self.days, self.future_days + 1):
            day = self.today + dt.timedelta(days=offset)
            for location_key, location in self.locations.items():
                for operator_key, operator in self.operators.items():
                    # Le righe di turno senza sede valgono in ogni sede cercata:
                    # l'operatrice di Prati lavora solo a Prati (come in agenda).
                    if operator.location_id not in (None, location.id):
                        continue
                    windows = shift_windows(self.operator_rows[operator.id], day, location)
                    if not windows:
                        continue
                    if offset < 0:
                        wanted = rng.randint(*VISITS_PER_DAY)
                    elif offset == 0:
                        wanted = rng.randint(*TODAY_VISITS)
                    else:
                        density = max(0.08, 1 - (offset - 1) / 16)
                        wanted = round(rng.uniform(*VISITS_PER_DAY) * density)
                    self._plan_operator_day(day, offset, location_key, operator_key, windows, wanted)
                if offset < 0 and rng.random() < WALK_IN_RATE:
                    self._plan_walk_in(day, location_key)
            if offset < 0 and day.weekday() == 5:
                self._plan_internal_use(day)

    def _plan_operator_day(self, day, offset, location_key, operator_key, windows, wanted):
        rng = self.rng
        picks = []
        for _ in range(wanted):
            client = self._pick_client(day, location_key, operator_key, ahead=0 if offset <= 0 else 4,
                                       fallback=offset <= 0)
            if client is None:
                break
            client.days.add(day)
            picks.append((client, self._compose(client, operator_key)))
        free = sum(end - start for start, end in windows) - sum(self._minutes(items) for _c, items in picks)
        while picks and free < 0:
            client, items = picks.pop()
            client.days.discard(day)
            free += self._minutes(items)
        weights = [rng.uniform(0.3, 1.5) for _ in range(len(picks) + 1)]
        gaps = [int(free * w / sum(weights)) // GRID_MIN * GRID_MIN for w in weights]
        index, cursor = 0, windows[0][0]
        for (client, items), gap in zip(picks, gaps):
            length = self._minutes(items)
            cursor += gap
            cursor = -(-cursor // GRID_MIN) * GRID_MIN
            while index < len(windows) and (cursor < windows[index][0] or cursor + length > windows[index][1]):
                if cursor + length > windows[index][1]:
                    index += 1
                    if index < len(windows):
                        cursor = max(cursor, windows[index][0])
                else:
                    cursor = windows[index][0]
            if index >= len(windows):
                client.days.discard(day)
                continue
            start = self._at(day, cursor)
            cursor += length
            self._add_visit(day, offset, location_key, operator_key, client, items, start)

    def _minutes(self, items) -> int:
        return sum(duration for _s, duration, _p in items)

    def _pick_client(self, day, location_key, operator_key, *, ahead: int, fallback: bool):
        rng = self.rng
        horizon = day + dt.timedelta(days=ahead)
        candidates, weights, late = [], [], []
        for client in self.clients:
            if client.home not in (location_key, None) or client.active_from > day or day in client.days:
                continue
            if client.blocked_from is not None and day >= client.blocked_from:
                continue
            if client.blacklist_reason and day >= self.today:
                continue
            if not self._serves(operator_key, client):
                continue
            if client.next_due > horizon:
                late.append(client)
                continue
            weight = 1.0
            if client.preferred == operator_key:
                weight *= 6
            elif client.preferred:
                weight *= 0.4
            overdue = (day - client.next_due).days
            if overdue > 0:
                weight *= 1 + min(overdue, 21) / 7
            if client.new and client.active_from == day:
                weight *= 40
            candidates.append(client)
            weights.append(weight)
        if candidates:
            return rng.choices(candidates, weights)[0]
        if fallback and late:
            # Nessuna «in scadenza»: viene prima chi è più vicina al suo giro.
            return min(late, key=lambda c: (c.next_due, c.obj.id))
        return None

    def _compose(self, client: _Client, operator_key: str) -> list:
        """I servizi della visita: il principale, gli aggiuntivi, a volte un secondo trattamento."""
        rng = self.rng
        skills = self.skills[operator_key]
        package_service = self.p.package["service"]
        if client.package_left > 0 and package_service in skills:
            main = package_service
        else:
            options = [(service, weight) for service, weight in client.habit.services if service in skills]
            main = rng.choices([s for s, _w in options], [w for _s, w in options])[0]
        keys = [main]
        if rng.random() < client.addon_rate:
            keys += self._addons(main, skills, 2 if rng.random() < 0.06 else 1)
        for companion, chance in client.habit.companions:
            if companion in skills and companion != main and rng.random() < chance:
                keys.append(companion)
                break
        items = []
        for key in keys:
            spec = self.service_specs[key]
            timeless = spec.addon and not spec.adds_time
            items.append((self.services[key], 0 if timeless else spec.duration, Decimal(spec.price)))
        return items

    def _addons(self, parent: str, skills: set, count: int) -> list:
        allowed = [
            spec for spec in self.p.services
            if spec.addon and spec.weight and spec.key in skills and (not spec.addon_for or parent in spec.addon_for)
        ]
        chosen = []
        for _ in range(count):
            pool = [spec for spec in allowed if spec.key not in chosen]
            if not pool:
                break
            chosen.append(self.rng.choices([s.key for s in pool], [s.weight for s in pool])[0])
        return chosen

    def _add_visit(self, day, offset, location_key, operator_key, client, items, start):
        rng = self.rng
        visit = _Visit(day=day, location=location_key, operator=operator_key, client=client, start=start,
                       items=items, outcome="open", booked_at=start)
        if offset < 0:
            visit.outcome = self._past_outcome(visit)
        elif offset == 0:
            if visit.end <= self.now:
                visit.outcome = "closed"
            elif visit.start <= self.now:
                visit.outcome = "in_progress"
        # Quando è stata prenotata: alla visita prima, al telefono, dall'app.
        if offset <= 0:
            back = rng.choice([0, 1, 2, 3, 4, 6, 8, 10, 14, 20])
            minute = rng.randint(9 * 60, 19 * 60)
            booked = self._at(day - dt.timedelta(days=back), minute)
            if booked >= start - dt.timedelta(minutes=30):
                booked = start - dt.timedelta(hours=rng.randint(2, 5))
            if offset == 0 and booked >= self.now:
                booked = self.now - dt.timedelta(hours=rng.randint(20, 60))
        else:
            back = rng.randint(0, 12)
            booked = self.now - dt.timedelta(days=back, minutes=rng.randint(5, 600))
        visit.booked_at = booked
        app_share = FUTURE_APP_SHARE if offset > 0 else APP_SHARE
        # L'app non prenota nel passato: oggi solo le visite che devono ancora cominciare.
        bookable = offset != 0 or start > self.now + dt.timedelta(minutes=10)
        if bookable and client.obj.phone and rng.random() < app_share:
            visit.via = Appointment.CreatedVia.APP
            visit.requested = client.preferred == operator_key or rng.random() < 0.3
            if rng.random() < 0.2:
                visit.client_note = rng.choice(self.p.app_notes)
        elif client.preferred == operator_key and rng.random() < 0.3:
            visit.requested = True
        if rng.random() < 0.04:
            visit.note = rng.choice(self.p.visit_notes[1:])
        if client.first_booked is None or booked < client.first_booked:
            client.first_booked = booked
        self._settle_client(visit)
        if offset < 0:
            self.past_visits[day].append(visit)
        elif offset == 0:
            self.today_visits.append(visit)
        else:
            self.future_visits.append(visit)

    def _past_outcome(self, visit: _Visit) -> str:
        rng, client = self.rng, visit.client
        if client.no_shows_needed:
            client.no_shows_needed -= 1
            client.last_no_show = visit.day
            visit.reason = self.p.no_show_reasons[0]
            if client.no_shows_needed == 0:
                client.blocked_from = visit.day + dt.timedelta(days=1)
            return "no_show"
        roll = rng.random()
        if roll < NO_SHOW_RATE:
            visit.reason = rng.choice(self.p.no_show_reasons)
            client.last_no_show = visit.day
            return "no_show"
        if roll < NO_SHOW_RATE + CANCEL_RATE:
            visit.late = rng.random() < LATE_SHARE
            visit.reason = rng.choice(self.p.cancel_reasons)
            return "cancelled"
        return "closed"

    def _settle_client(self, visit: _Visit):
        """Dopo la visita: quando torna, il pacchetto, il buono, la gift card, i prodotti."""
        rng, client = self.rng, visit.client
        low, high = client.habit.cadence
        if visit.outcome in ("closed", "in_progress", "open"):
            client.next_due = visit.day + dt.timedelta(days=rng.randint(low, high))
        else:
            client.next_due = visit.day + dt.timedelta(days=rng.randint(2, 7))
        if visit.outcome != "closed":
            return
        client.closed_visits += 1
        main = visit.items[0][0]
        if client.package_left > 0 and main.id == self.services[self.p.package["service"]].id:
            visit.use_package = True
            client.package_left -= 1
        elif client.wants_package and visit.day <= self.today - dt.timedelta(days=min(30, self.days // 2)):
            visit.buy_package = True
            client.wants_package = False
            client.package_left = self.p.package["qty"]
        if client.gift_from is not None and visit.day > client.gift_from:
            visit.use_gift = True
            client.gift_from = None
        if client.new and not client.welcome_used and client.closed_visits == 1:
            client.welcome_used = True
            visit.coupon = rng.random() < self.p.welcome_coupon["use_rate"]
        if client.buy_rate and rng.random() < client.buy_rate:
            visit.products = [self._pick_product()]

    def _pick_product(self) -> str:
        retail = [spec for spec in self.p.products if spec.weight]
        return self.rng.choices([spec.key for spec in retail], [spec.weight for spec in retail])[0]

    def _plan_walk_in(self, day, location_key):
        rng = self.rng
        workers = [
            key for key in self.operators
            if any(v.operator == key for v in self.past_visits.get(day, []) if v.location == location_key)
        ]
        if not workers:
            return
        products = [(self._pick_product(), 1)]
        if rng.random() < 0.3:
            products.append((self._pick_product(), 1))
        pool = [c for c in self.clients if c.home == location_key and c.active_from <= day and c.obj.phone]
        buyer = rng.choice(pool) if pool and rng.random() < 0.5 else None
        start, end = self._opening(day, location_key)
        at = self._at(day, rng.randint(start + 30, end - 30))
        self.past_events[day].append(_Event(at=at, kind="walk_in", location=location_key, client=buyer,
                                            products=products, operator=rng.choice(workers)))

    def _plan_internal_use(self, day):
        for location_key in self.locations:
            products = [(spec.key, spec.weekly_use) for spec in self.p.products if spec.weekly_use]
            start, end = self._opening(day, location_key)
            self.past_events[day].append(_Event(at=self._at(day, end - 15), kind="internal_use",
                                                location=location_key, products=products))

    def _plan_gift_cards(self):
        """Gift card vendute nel periodo (di più a dicembre), regalate a clienti che poi le usano."""
        rng = self.rng
        if self.days < 2:
            return
        for _ in range(GIFT_CARDS):
            back = min(self.days - 1, int(rng.triangular(1, self.days, 1)))
            day = self.today - dt.timedelta(days=back)
            if day.weekday() == 6:
                day -= dt.timedelta(days=1)
            if day < self.first_day:
                continue
            location_key = rng.choice(list(self.locations))
            pool = [c for c in self.clients if c.home == location_key and not c.new and c.obj.phone]
            if len(pool) < 2:
                continue
            buyer, recipient = rng.sample(pool, 2)
            if recipient.gift_from is not None:
                continue
            recipient.gift_from = day
            start, end = self._opening(day, location_key)
            self.past_events[day].append(_Event(
                at=self._at(day, rng.randint(start + 30, end - 30)), kind="gift_card", location=location_key,
                client=buyer, recipient=recipient, value=rng.choice(self.p.gift_card_values),
            ))

    def _opening(self, day, location_key) -> tuple[int, int]:
        """Apertura e chiusura della sede quel giorno, in minuti (quelle del salone se la sede non ne ha)."""
        from apps.staff.services import opening_windows  # lazy

        windows = opening_windows(self.salon, day, self.locations[location_key]) or [(9 * 60, 19 * 60)]
        return windows[0][0], windows[-1][1]

    # -- magazzino (merce) -----------------------------------------------------------

    def _stock_in(self):
        """Carico iniziale nella sede predefinita e trasferimento all'altra: quanto basta per lo storico."""
        from apps.inventory.services import apply_movement, transfer_stock  # lazy

        needs = defaultdict(int)
        for visits in self.past_visits.values():
            for visit in visits:
                if visit.outcome == "closed":
                    for key in visit.products:
                        needs[(key, visit.location)] += 1
        for visit in self.today_visits:
            if visit.outcome == "closed":
                for key in visit.products:
                    needs[(key, visit.location)] += 1
        for events in self.past_events.values():
            for event in events:
                for key, qty in event.products:
                    needs[(key, event.location)] += qty
        main, *others = self.locations
        for key, spec in self.product_specs.items():
            for location_key in self.locations:
                needs[(key, location_key)] += spec.stock.get(location_key, 0)
            total = sum(needs[(key, location_key)] for location_key in self.locations)
            if total <= 0:
                continue
            product = self.products[key]
            apply_movement(product, StockMovement.Kind.LOAD, total, reason="Carico iniziale da fattura fornitore",
                           author=self.owner, location=self.locations[main])
            for other in others:
                if needs[(key, other)] > 0:
                    transfer_stock(product, self.locations[main], self.locations[other], needs[(key, other)],
                                   reason=f"Merce per la sede di {self.locations[other].name}", author=self.owner)
        self.stamper.stamp(self.setup_at + dt.timedelta(hours=2))

    # -- esecuzione: lo storico ------------------------------------------------------

    def _run_past_day(self, day):
        visits = self.past_visits[day]
        appointments = [
            Appointment(
                salon=self.salon, location=self.locations[v.location], client=v.client.obj,
                operator=self.operators[v.operator], start=v.start, created_via=v.via, note=v.note,
                client_note=v.client_note,
                status={"no_show": Appointment.Status.NO_SHOW, "cancelled": Appointment.Status.CANCELLED}.get(
                    v.outcome, Appointment.Status.CONFIRMED),
                cancel_reason=v.reason, cancelled_late=v.late,
            )
            for v in visits
        ]
        Appointment.objects.bulk_create(appointments)
        items = []
        for visit, appointment in zip(visits, appointments):
            visit.appointment = appointment
            for order, (service, duration, price) in enumerate(visit.items):
                items.append(AppointmentService(
                    appointment=appointment, service=service, operator=self.operators[visit.operator],
                    duration_min=duration, price=price, order=order,
                    operator_requested=visit.requested if order == 0 or service.is_addon else None,
                ))
            appointment.created_at = visit.booked_at
            appointment.updated_at = visit.end if visit.outcome != "cancelled" else visit.start - dt.timedelta(hours=3)
        AppointmentService.objects.bulk_create(items)
        Appointment.objects.bulk_update(appointments, ["created_at", "updated_at"])

        # Il conto qualche minuto dopo la fine della visita; nel mezzo, in ordine
        # di tempo, le vendite al banco e l'uso in cabina della giornata.
        steps = [(v.end + dt.timedelta(minutes=self.rng.randint(3, 12)), 0, v) for v in visits if v.outcome == "closed"]
        steps += [(e.at, 1, e) for e in self.past_events.get(day, [])]
        for at, _kind, step in sorted(steps, key=lambda row: (row[0], row[1])):
            if isinstance(step, _Visit):
                self._cash_visit(step, at)
            else:
                self._run_event(step)

    def _cash_visit(self, visit: _Visit, at: dt.datetime):
        """Il conto della visita con la funzione della cassa, poi tutto riportato a `at`."""
        from apps.marketing.coupons import coupon_discount  # lazy
        from apps.sales.checkout import checkout_appointment  # lazy
        from apps.sales.services import line_amount  # lazy

        rng, client = self.rng, visit.client
        operator = self.operators[visit.operator]
        lines, base = [], Decimal("0.00")
        for service, _duration, price in visit.items:
            discount = 10 if client.student and not service.is_addon and not visit.use_package else 0
            lines.append({"line_type": "service", "service_id": service.id, "qty": 1,
                          "unit_price": str(price), "discount_pct": discount})
            base += line_amount(1, price, discount)
        for key in visit.products:
            product = self.products[key]
            lines.append({"line_type": "product", "product_id": product.id, "qty": 1,
                          "unit_price": str(product.sale_price)})
            base += product.sale_price
        code = self.welcome.code if visit.coupon else ""
        due = base - (coupon_discount(self.welcome, base) if code else Decimal("0.00"))
        if visit.appointment.deposit_status == Appointment.DepositStatus.PAID:
            due -= visit.appointment.deposit_credit
        payments = []
        if visit.use_package and client.package_code:
            card = GiftCard.objects.get(salon=self.salon, code=client.package_code)
            if card.sessions_left > 0:
                amount = min(card.session_value, due)
                payments.append({"method": "gift_card", "amount": str(amount), "gift_card_code": card.code})
                due -= amount
        if visit.use_gift and client.gift_code:
            card = GiftCard.objects.get(salon=self.salon, code=client.gift_code)
            amount = min(card.balance, due)
            if amount > 0 and card.status == GiftCard.Status.ACTIVE:
                payments.append({"method": "gift_card", "amount": str(amount), "gift_card_code": card.code})
                due -= amount
        payments += self._money(due)
        sale = checkout_appointment(
            self.salon, visit.appointment.id,
            {"blocks": [{"operator_id": operator.id, "lines": lines}], "payments": payments, "coupon_code": code,
             "leave_due": False, "write_off": False, "receipt_issued": True, "extra_appointment_ids": []},
            actor=self._desk(visit.location),
        )
        self._stamp_sale(sale, at)
        if code:
            Coupon.objects.filter(pk=self.welcome.pk).update(redeemed_at=at)
        if visit.buy_package:
            # Il pacchetto delle prossime sedute, comprato subito dopo il conto.
            later = at + dt.timedelta(minutes=rng.randint(1, 4))
            line = {"line_type": "package", "package_id": self.package.id, "qty": 1}
            package_sale = self._pos(visit.location, client.obj, [line], self.package.price, later, operator=operator)
            client.package_code = (
                GiftCard.objects.filter(package_line__sale=package_sale).values_list("code", flat=True).first() or ""
            )

    def _money(self, due: Decimal) -> list:
        """Come paga il resto: carta, contanti, a volte metà e metà, a volte un altro metodo."""
        due = due.quantize(CENT)
        if due <= 0:
            return []
        roll = self.rng.random()
        if roll < 0.05 and due >= 10:
            half = (due / 2).quantize(CENT)
            return [{"method": "cash", "amount": str(half)}, {"method": "card", "amount": str(due - half)}]
        method = "card" if roll < 0.60 else "cash" if roll < 0.94 else "other"
        return [{"method": method, "amount": str(due)}]

    def _pos(self, location_key, client, lines, total, at, *, operator=None):
        """Una vendita al banco con la funzione della cassa, riportata a `at`."""
        from apps.sales.services import finalize_sale  # lazy

        sale = finalize_sale(
            self.salon, kind=Sale.Kind.POS, location=self.locations[location_key],
            blocks=[{"operator_id": operator.id if operator else None, "lines": lines}],
            payments=self._money(Decimal(total)), client=client, actor=self._desk(location_key),
        )
        self._stamp_sale(sale, at)
        return sale

    def _stamp_sale(self, sale, at):
        Sale.objects.filter(pk=sale.pk).update(created_at=at)
        Payment.objects.filter(sale=sale).update(created_at=at)
        self.stamper.stamp(at)

    def _run_event(self, event: _Event):
        from apps.inventory.services import apply_movement  # lazy

        if event.kind == "internal_use":
            for key, qty in event.products:
                apply_movement(self.products[key], StockMovement.Kind.INTERNAL_USE, -qty, reason="Uso in cabina",
                               author=self._desk(event.location), location=self.locations[event.location])
            self.stamper.stamp(event.at)
        elif event.kind == "walk_in":
            lines, total = [], Decimal("0.00")
            for key, qty in event.products:
                product = self.products[key]
                lines.append({"line_type": "product", "product_id": product.id, "qty": qty,
                              "unit_price": str(product.sale_price)})
                total += product.sale_price * qty
            self._pos(event.location, event.client.obj if event.client else None, lines, total, event.at,
                      operator=self.operators[event.operator])
        elif event.kind == "gift_card":
            sale = self._pos(event.location, event.client.obj, [{
                "line_type": "gift_card", "value": event.value, "unit_price": event.value,
                "recipient_name": event.recipient.obj.full_name,
            }], event.value, event.at)
            event.recipient.gift_code = (
                sale.lines.filter(gift_card__isnull=False).values_list("gift_card__code", flat=True).first() or ""
            )

    # -- esecuzione: oggi e i prossimi giorni ---------------------------------------

    def _book(self, visit: _Visit, *, deposit=None):
        """La prenotazione con la funzione dell'agenda: None se l'agenda la rifiuta (409, 400)."""
        from apps.agenda.services.appointments import create_appointment  # lazy

        operator = self.operators[visit.operator]
        items = []
        for index, (service, _duration, _price) in enumerate(visit.items):
            row = {"service_id": service.id, "operator_id": operator.id}
            if visit.via == Appointment.CreatedVia.DASHBOARD and index == 0:
                row["operator_requested"] = visit.requested
            elif visit.via == Appointment.CreatedVia.APP and index == 0 and not visit.requested:
                row["operator_requested"] = False
            items.append(row)
        app = visit.via == Appointment.CreatedVia.APP
        try:
            with transaction.atomic():
                appointment = create_appointment(
                    self.salon, visit.client.obj, items, visit.start, via=visit.via,
                    actor=None if app else self._desk(visit.location), note=visit.note,
                    client_note=visit.client_note, location=self.locations[visit.location],
                    allow_past=not app, allow_soak=not app, deposit_paid=deposit,
                )
        except HttpError:
            self.rejected += 1
            return None
        Appointment.objects.filter(pk=appointment.pk).update(created_at=visit.booked_at)
        deposit_sale = Sale.objects.filter(deposit_appointment=appointment).first()
        if deposit_sale is not None:
            self._stamp_sale(deposit_sale, visit.booked_at)
        self.stamper.stamp(visit.booked_at)
        visit.appointment = appointment
        return appointment

    def _run_today(self):
        """Oggi: chi ha finito ha pagato, chi è in poltrona è «in corso», il resto è prenotato."""
        from apps.agenda.services.transitions import check_in  # lazy

        visits = sorted(self.today_visits, key=lambda v: (v.start, v.operator))
        self._mark_today(visits)
        for visit in visits:
            deposit = SimpleNamespace(amount=DEPOSIT, method="transfer") if visit.deposit else None
            if self._book(visit, deposit=deposit) is None:
                continue
            if visit.outcome == "closed":
                at = min(visit.end + dt.timedelta(minutes=self.rng.randint(3, 10)), self.now)
                self._cash_visit(visit, at)
            elif visit.outcome == "in_progress":
                check_in(visit.appointment, actor=self._desk(visit.location), start=True)
                self.stamper.stamp(visit.start + dt.timedelta(minutes=2))

    def _mark_today(self, visits):
        """Una cliente che ha chiesto la sua operatrice, una nota, una caparra (sul pomeriggio)."""
        later = [v for v in visits if v.outcome == "open"]
        pool = later or [v for v in self.future_visits if v.day == self.today + dt.timedelta(days=1)]
        if not pool:
            pool = self.future_visits
        if pool:
            target = max(pool[:12], key=lambda v: (sum(p for _s, _d, p in v.items), -v.start.timestamp()))
            target.deposit = True
            target.via = Appointment.CreatedVia.DASHBOARD
            target.note = target.note or "Caparra versata con bonifico alla prenotazione."
        dashboard = [v for v in later if v.via == Appointment.CreatedVia.DASHBOARD and not v.deposit]
        if dashboard:
            dashboard[0].requested = True
            noted = next((v for v in dashboard if v.client.new), dashboard[-1])
            noted.note = noted.note or self.p.visit_notes[0]

    def _run_future(self):
        for visit in sorted(self.future_visits, key=lambda v: (v.start, v.operator)):
            deposit = SimpleNamespace(amount=DEPOSIT, method="transfer") if visit.deposit else None
            self._book(visit, deposit=deposit)

    def _waitlist(self):
        from apps.agenda.services.waitlist import join_waitlist  # lazy

        rng = self.rng
        booked = {v.client.obj.id for v in self.future_visits}
        for location_key, location in self.locations.items():
            pool = [
                c for c in self.clients
                if c.home == location_key and c.obj.phone and c.blocked_from is None and c.obj.id not in booked
            ]
            for client in rng.sample(pool, min(WAITLIST_PER_LOCATION, len(pool))):
                service = self.services[client.habit.services[0][0]]
                operator = self.operators.get(client.preferred) if rng.random() < 0.5 else None
                if operator is not None and not self._works_at(client.preferred, location_key):
                    operator = None
                join_waitlist(
                    self.salon, client.obj, service, operator,
                    preference=rng.choice(["morning", "afternoon", "any", "weekend"]), exact_days=[], exact_time=None,
                    location=location,
                )
                at = self.now - dt.timedelta(days=rng.randint(1, 6), minutes=rng.randint(0, 600))
                WaitlistEntry.objects.filter(salon=self.salon, client=client.obj).update(created_at=at)
                self.stamper.stamp(at)

    # -- dopo lo storico --------------------------------------------------------------

    def _after_history(self):
        from apps.clients.blacklist import set_blacklist  # lazy
        from apps.clients.services import recompute_reliability  # lazy

        # Cliente dal: le nuove dal giorno in cui hanno prenotato la prima volta.
        fresh = []
        for client in self.clients:
            if client.new and client.first_booked is not None:
                client.obj.since = timezone.localdate(client.first_booked)
                fresh.append(client.obj)
        Client.objects.bulk_update(fresh, ["since"])

        ctx = StaffContext(user=self.owner, salon=self.salon, membership=None, is_owner=True)
        for client in self.clients:
            if client.blacklist_reason:
                set_blacklist(ctx, client.obj, client.blacklist_reason)
                when = client.blocked_from or (
                    client.last_no_show + dt.timedelta(days=1) if client.last_no_show
                    else self.first_day - dt.timedelta(days=7)
                )
                at = self._at(when, 10 * 60)
                Client.objects.filter(pk=client.obj.pk).update(blacklisted_at=at)
                self.stamper.stamp(at)
        penalised = Appointment.objects.filter(salon=self.salon).filter(
            Q(status=Appointment.Status.NO_SHOW) | Q(status=Appointment.Status.CANCELLED, cancelled_late=True)
        ).values_list("client_id", flat=True).distinct()
        for client in Client.objects.filter(pk__in=list(penalised)):
            recompute_reliability(client, log=False)

        # Etichette che dipendono dallo storico: le nuove dell'ultimo mese, le
        # fedeli (clienti da più di due anni che tornano più spesso delle altre:
        # sei visite in novanta giorni), le VIP (chi ha speso di più).
        through = Client.categories.through
        recent = self.today - dt.timedelta(days=30)
        links = [
            through(client_id=c.obj.id, clientcategory_id=self.labels["new"].id)
            for c in self.clients if "new" in self.labels and c.new and c.active_from >= recent
        ]
        closed = dict(
            Appointment.objects.filter(salon=self.salon, status=Appointment.Status.CLOSED)
            .values_list("client_id").annotate(n=Count("id"))
        )
        often = max(1, round(self.days / 15))
        long_ago = self.today - dt.timedelta(days=730)
        links += [
            through(client_id=c.obj.id, clientcategory_id=self.labels["loyal"].id)
            for c in self.clients
            if "loyal" in self.labels and not c.new and c.obj.since and c.obj.since < long_ago
            and closed.get(c.obj.id, 0) >= often
        ]
        spend = (
            Sale.objects.filter(salon=self.salon, client__isnull=False, deposit_appointment__isnull=True)
            .values("client_id").annotate(total=Sum("total")).order_by("-total", "client_id")
        )
        top = [row["client_id"] for row in spend[: max(1, round(len(self.clients) * 0.04))]]
        if "vip" in self.labels:
            links += [through(client_id=cid, clientcategory_id=self.labels["vip"].id) for cid in top]
        through.objects.bulk_create(links, ignore_conflicts=True)

        # Un ordine al fornitore in bozza per ciò che è sotto scorta.
        low = defaultdict(list)
        for key, spec in self.product_specs.items():
            if any(qty <= spec.threshold for qty in spec.stock.values()):
                low[self.products[key].supplier_id].append((self.products[key], spec.reorder_qty))
        for supplier_id, rows in low.items():
            order = PurchaseOrder.objects.create(salon=self.salon, supplier_id=supplier_id)
            PurchaseOrderLine.objects.bulk_create(
                [PurchaseOrderLine(order=order, product=product, qty_ordered=qty) for product, qty in rows]
            )
        Communication.objects.filter(salon=self.salon).update(created_at=self.now - dt.timedelta(days=2))

    # -- riepilogo -------------------------------------------------------------------

    def _counts(self) -> dict:
        salon = self.salon
        visits = Appointment.objects.filter(salon=salon)
        start_today = self._at(self.today, 0)
        start_tomorrow = self._at(self.today + dt.timedelta(days=1), 0)
        sales = Sale.objects.filter(salon=salon)
        return {
            "locations": Location.objects.filter(salon=salon).count(),
            "operators": Operator.objects.filter(salon=salon).count(),
            "services": Service.objects.filter(salon=salon, is_addon=False).count(),
            "addons": Service.objects.filter(salon=salon, is_addon=True).count(),
            "clients": Client.objects.filter(salon=salon).count(),
            "visits_past": visits.filter(start__lt=start_today).count(),
            "visits_closed": visits.filter(status=Appointment.Status.CLOSED).count(),
            "no_shows": visits.filter(status=Appointment.Status.NO_SHOW).count(),
            "cancelled": visits.filter(status=Appointment.Status.CANCELLED).count(),
            "visits_today": visits.filter(start__gte=start_today, start__lt=start_tomorrow).count(),
            "visits_future": visits.filter(start__gte=start_tomorrow).count(),
            "sales": sales.count(),
            "revenue": (
                sales.filter(deposit_appointment__isnull=True).aggregate(t=Sum("total"))["t"] or Decimal("0")
            ).quantize(CENT),
            "products": Product.objects.filter(salon=salon).count(),
            "stock_movements": StockMovement.objects.filter(salon=salon).count(),
            "gift_cards": GiftCard.objects.filter(salon=salon, kind=GiftCard.Kind.GIFT).count(),
            "packages_sold": GiftCard.objects.filter(salon=salon, kind=GiftCard.Kind.PACKAGE).count(),
            "waitlist": WaitlistEntry.objects.filter(salon=salon).count(),
            "loyalty_members": LoyaltyAccount.objects.filter(program__salon=salon).count(),
            "outbox_skipped": OutboxEvent.objects.filter(salon=salon, status=OutboxEvent.Status.SKIPPED).count(),
        }


def dashboard_urls(profile: ShowcaseProfile) -> tuple[str, str]:
    """(dashboard, web app delle clienti) del salone, dagli indirizzi del server."""
    dashboard = settings.FRONTEND_ORIGIN.rstrip("/")
    clients = (settings.CLIENT_APP_ORIGIN or settings.FRONTEND_ORIGIN).rstrip("/")
    return dashboard, f"{clients}/{profile.slug}"
