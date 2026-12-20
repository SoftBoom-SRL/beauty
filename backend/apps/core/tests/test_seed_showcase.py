"""Il salone dimostrativo per un potenziale cliente: `seed_showcase newconceptnails`.

Il comando gira in produzione, lanciato una volta dal terminale di Coolify:
deve creare un salone credibile (listino del sito, due sedi, accessi con il
profilo sede, oggi pieno, analisi e cassa coerenti con le vendite), senza
mandare messaggi e senza toccare i saloni veri.

L'orologio è fermo a un giovedì mattina (`TRAVEL`): «oggi» è un giorno di
apertura per tutte e due le sedi, qualunque sia il giorno in cui gira la
suite, e chi è «in corso» lo è ancora quando il test guarda. Lo storico è di pochi giorni (`--days`) per la velocità.
"""

import datetime as dt
import re
from decimal import Decimal
from io import StringIO
from zoneinfo import ZoneInfo

import time_machine
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models import Sum
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import Membership, User
from apps.agenda.models import Appointment
from apps.catalog.models import Service
from apps.clients.models import Client
from apps.inventory.models import StockLevel
from apps.marketing.models import GiftCard
from apps.sales.models import Payment, Sale
from apps.staff.models import Operator
from common.testing import bearer, post_json

from ..models import Location, OutboxEvent, Salon
from ..showcase.builder import ShowcaseResult
from .base import row_counts

# Giovedì 15 ottobre 2026, 11:30 a Roma: Prati e Africano aperte.
TRAVEL = dt.datetime(2026, 10, 15, 11, 30, tzinfo=ZoneInfo("Europe/Rome"))
DAYS = "3"
PASSWORD = "prova-demo-2026"
OWNER = "titolare@newconceptnails.demo"
DESK_PRATI = "reception.prati@newconceptnails.demo"
DESK_AFRICANO = "reception.africano@newconceptnails.demo"

# Il listino del sito (https://newconceptnails.com/), scritto qui a mano: il
# test confronta il salone con il sito, non con il profilo che l'ha creato.
LISTINO = {
    "Manicure flash con semipermanente": ("24.90", 30),
    "Manicure profonda Spa con semipermanente": ("45.90", 60),
    "Manicure con smalto o fortificante + trattamento idratante": ("21.90", 30),
    "Manicure Kids (-12)": ("10.00", 30),
    "Rimozione semi + Manicure + fortificante + crema idratante": ("23.90", 30),
    "Ricostruzione gel/acrilico": ("69.90", 90),
    "Ritocco gel/acrilico": ("51.90", 60),
    "Allungamento unghie in Softgel": ("59.90", 60),
    "Ritocco Softgel": ("47.90", 60),
    "Livellamento rinforzato gel/semipermanente": ("47.90", 60),
    "Rimozione gel/softgel/acrilico + Manicure flash + fortificante": ("28.90", 30),
    "Rimozione gel/softgel/acrilico + Manicure flash + semipermanente": ("40.90", 60),
    "Pedicure flash con semipermanente": ("31.90", 30),
    "Pedicure estetico con semipermanente + crema idratante": ("39.90", 30),
    "Pedicure profondo con semipermanente": ("53.90", 60),
    "Pedicure estetico con smalto o fortificante": ("26.90", 30),
    "Pedicure profondo con smalto o fortificante": ("36.90", 60),
    "Pedicure Kids (-14)": ("10.00", 30),
    "Rimozione semi + Pedicure flash + fortificante": ("30.90", 30),
    "Rimozione semi + Pedicure estetico + fortificante": ("35.90", 30),
    "Rimozione semi + Pedicure profondo + fortificante": ("46.90", 60),
}
# Aggiuntivi: prezzo e minuti che aggiungono alla visita (None = nessuno).
AGGIUNTIVI = {
    "French / punto / linea / 5 colori": ("5.00", None),
    "Baby Boomer / aura / blooming / carey / multilinea e colore": ("12.00", 30),
    "Effetto speciale (glazed / cromo / cat eye)": ("6.00", None),
    "Nail Art semplice (2 unghie)": ("2.00", None),
    "Nail Art intermedia (2 unghie)": ("5.00", None),
    "Nail Art premium (2 unghie)": ("11.00", 30),
    "Nail Art intermedia (10 unghie)": ("20.00", 30),
    "Nail Art premium (10 unghie)": ("40.00", 60),
    "Base PLUS semipermanente": ("2.00", None),
    "Taglio e rimozione delle cuticole": ("5.00", None),
    "Extra smalto": ("5.00", None),
    "Rimozione gel/softgel/acrilico": ("15.00", None),
    "Ricostruzione 1 unghia con semipermanente": ("3.00", None),
    "Ricostruzione 1 unghia in gel": ("5.50", None),
    "Allungamento 1 unghia in Softgel": ("4.50", None),
}


def _seed(*args, **kwargs) -> str:
    out = StringIO()
    call_command("seed_showcase", "newconceptnails", *args, stdout=out, **kwargs)
    return out.getvalue()


@time_machine.travel(TRAVEL, tick=False)
@override_settings(DEBUG=True)
class ShowcaseSalonTests(TestCase):
    """Il salone creato dal comando, letto come lo leggerebbe chi lo prova."""

    @classmethod
    def setUpTestData(cls):
        cls.output = _seed("--days", DAYS, "--password", PASSWORD)
        cls.salon = Salon.objects.get(slug="newconceptnails")
        cls.prati = Location.objects.get(salon=cls.salon, name="Prati")
        cls.africano = Location.objects.get(salon=cls.salon, name="Africano")

    def _get(self, email, url):
        user = User.objects.get(email=email)
        return self.client.get(url, **bearer(user, self.salon))

    def test_a_demo_salon_with_two_locations_and_their_hours(self):
        self.assertTrue(self.salon.is_demo)
        self.assertEqual(self.salon.name, "New Concept Nails")
        self.assertTrue(self.prati.is_default)
        self.assertIn("Via Tacito 28/30, 00193 Roma", self.prati.address)
        self.assertIn("Via Eritrea 70G/70H, 00199 Roma", self.africano.address)
        self.assertEqual({self.prati.phone, self.africano.phone}, {"+39 379 105 6553"})
        self.assertTrue(self.prati.bookable_online and self.africano.bookable_online)
        week = self.salon.settings.opening_hours_week
        self.assertEqual(week["0"], [["09:30", "20:00"]])
        self.assertEqual(week["5"], [["09:30", "20:00"]])
        self.assertEqual(week["6"], [])
        own = self.salon.settings.location_opening_hours[str(self.africano.id)]
        self.assertEqual(own["3"], [["10:00", "19:30"]])
        self.assertEqual(own["6"], [])
        self.assertNotIn(str(self.prati.id), self.salon.settings.location_opening_hours)
        # La web app propone tutte e due le sedi.
        res = self.client.get("/api/agenda/public/locations?salon=newconceptnails")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual([row["name"] for row in res.json()], ["Prati", "Africano"])

    def test_the_price_list_is_the_one_of_the_website(self):
        services = {s.name_it: s for s in Service.objects.filter(salon=self.salon)}
        self.assertEqual(set(services), set(LISTINO) | set(AGGIUNTIVI))
        for name, (price, minutes) in LISTINO.items():
            service = services[name]
            self.assertFalse(service.is_addon, name)
            self.assertEqual((service.price, service.duration_min), (Decimal(price), minutes), name)
            self.assertGreater(service.product_cost, 0)
            self.assertLess(service.product_cost, service.price / 5)
        for name, (price, extra) in AGGIUNTIVI.items():
            service = services[name]
            self.assertTrue(service.is_addon, name)
            self.assertEqual(service.price, Decimal(price), name)
            self.assertEqual(service.addon_adds_time, extra is not None, name)
            if extra is not None:
                self.assertEqual(service.duration_min, extra, name)
        # Gli extra legati ai loro servizi: la Base PLUS solo dove c'è il semipermanente.
        base_plus = {s.name_it for s in services["Base PLUS semipermanente"].addon_for.all()}
        self.assertIn("Manicure flash con semipermanente", base_plus)
        self.assertNotIn("Manicure con smalto o fortificante + trattamento idratante", base_plus)
        # Ogni servizio ha qualcuno che lo sa fare, ma non tutte fanno tutto.
        for service in services.values():
            self.assertTrue(service.operators.exists(), service.name_it)
        pedicure = services["Pedicure profondo con semipermanente"].operators.count()
        self.assertLess(pedicure, Operator.objects.filter(salon=self.salon).count())

    def test_seven_operators_and_one_works_in_both_locations(self):
        operators = Operator.objects.filter(salon=self.salon)
        self.assertEqual(operators.filter(location=self.prati).count(), 3)
        self.assertEqual(operators.filter(location=self.africano).count(), 3)
        self.assertEqual(operators.filter(role_title__startswith="Responsabile di sede").count(), 2)
        roaming = operators.get(location__isnull=True)
        self.assertEqual(
            {(s.weekday, s.location_id) for s in roaming.shifts.all()},
            {(0, self.prati.id), (1, self.prati.id), (2, self.prati.id),
             (3, self.africano.id), (4, self.africano.id), (5, self.africano.id)},
        )
        for operator in operators:
            self.assertGreater(operator.hourly_cost, 0)
            for shift in operator.shifts.all():
                self.assertLess(shift.break_start_min, shift.break_end_min)
        self.assertEqual(len({op.color for op in operators}), 7)

    def test_the_three_accesses_and_the_location_profile_of_the_desks(self):
        self.assertRegex(self.output, rf"{re.escape(OWNER)}\s+{PASSWORD}")
        self.assertIn("https://", self.output.replace("http://", "https://"))  # gli indirizzi ci sono
        for email in (OWNER, DESK_PRATI, DESK_AFRICANO):
            user = User.objects.get(email=email)
            self.assertFalse(user.is_staff or user.is_superuser, email)
            self.assertTrue(user.check_password(PASSWORD), email)
            res = post_json(self.client, "/api/auth/staff/login", {"email": email, "password": PASSWORD})
            self.assertEqual(res.status_code, 200, res.content)
        owner = Membership.objects.get(user__email=OWNER, salon=self.salon)
        self.assertTrue(owner.is_owner)
        self.assertFalse(owner.locations.exists())
        for email, location in ((DESK_PRATI, self.prati), (DESK_AFRICANO, self.africano)):
            membership = Membership.objects.get(user__email=email, salon=self.salon)
            self.assertFalse(membership.is_owner)
            self.assertEqual(membership.role.name, "Front desk")
            self.assertTrue(membership.role.is_system)
            self.assertEqual(list(membership.locations.all()), [location])

        today = timezone.localdate().isoformat()
        # La reception di Prati non vede Africano, e senza filtro vede solo Prati.
        self.assertEqual(
            self._get(DESK_PRATI, f"/api/agenda/day?date={today}&location_id={self.africano.id}").status_code, 403
        )
        res = self._get(DESK_PRATI, f"/api/agenda/day?date={today}")
        self.assertEqual(res.status_code, 200, res.content)
        seen = {a["id"] for column in res.json() for a in column["appointments"]}
        mine = set(
            Appointment.objects.filter(salon=self.salon, location=self.prati, start__date=today).values_list("id", flat=True)
        )
        self.assertTrue(seen)
        self.assertEqual(seen, mine)
        self.assertEqual(
            self._get(DESK_AFRICANO, f"/api/agenda/day?date={today}&location_id={self.prati.id}").status_code, 403
        )

    def test_today_is_full_in_both_locations(self):
        today = timezone.localdate()
        now = timezone.now()
        visits = Appointment.objects.filter(salon=self.salon, start__date=today)
        for location in (self.prati, self.africano):
            here = visits.filter(location=location)
            self.assertGreaterEqual(here.count(), 8, location.name)
            # Il mattino è incassato, chi è in poltrona è «in corso», il pomeriggio è prenotato.
            closed = here.filter(status=Appointment.Status.CLOSED)
            self.assertTrue(closed.exists(), location.name)
            for visit in closed:
                self.assertLessEqual(visit.end, now)
                self.assertTrue(Sale.objects.filter(appointment=visit).exists())
            self.assertTrue(here.filter(status=Appointment.Status.CONFIRMED, start__gt=now).exists())
        self.assertTrue(visits.filter(status=Appointment.Status.IN_PROGRESS).exists())
        for visit in visits.filter(status=Appointment.Status.IN_PROGRESS):
            self.assertLessEqual(visit.start, now)
            self.assertGreater(visit.end, now)
        self.assertTrue(visits.filter(items__operator_requested=True).exists())
        self.assertTrue(visits.exclude(note="").exists())
        deposit = Appointment.objects.get(salon=self.salon, deposit_status=Appointment.DepositStatus.PAID)
        self.assertGreater(deposit.start, now)
        self.assertEqual(Sale.objects.get(deposit_appointment=deposit).total, Decimal("20.00"))
        # Qualcuna è nuova: in agenda ha il segno «Nuova».
        res = self._get(OWNER, f"/api/agenda/day?date={today.isoformat()}")
        appointments = [a for column in res.json() for a in column["appointments"]]
        self.assertTrue(any(a["client_is_new"] for a in appointments))

    def test_the_next_days_thin_out_and_the_waitlist_and_absences_are_there(self):
        today = timezone.localdate()
        visits = Appointment.objects.filter(salon=self.salon)
        week_one = visits.filter(start__date__gt=today, start__date__lte=today + dt.timedelta(days=7)).count()
        week_three = visits.filter(
            start__date__gt=today + dt.timedelta(days=14), start__date__lte=today + dt.timedelta(days=21)
        ).count()
        self.assertGreater(week_one, 2 * week_three)
        self.assertGreater(week_three, 0)
        self.assertTrue(visits.filter(start__date__gt=today, created_via=Appointment.CreatedVia.APP).exists())
        self.assertEqual(
            set(self.salon.waitlist_entries.values_list("location__name", flat=True)), {"Prati", "Africano"}
        )
        self.assertTrue(Operator.objects.filter(salon=self.salon, absences__date_from__gt=today).exists())
        # Nessuna visita prenotata nei giorni di ferie.
        for operator in Operator.objects.filter(salon=self.salon, absences__date_from__gt=today).distinct():
            for absence in operator.absences.filter(date_from__gt=today):
                self.assertFalse(visits.filter(
                    operator=operator, start__date__gte=absence.date_from, start__date__lte=absence.date_to
                ).exists())

    def test_clients_are_fictitious_and_complete(self):
        clients = Client.objects.filter(salon=self.salon)
        self.assertGreater(clients.count(), 300)
        for client in clients.exclude(phone=""):
            self.assertTrue(client.phone.startswith("+39300"), client.phone)
        self.assertFalse(clients.exclude(email="").exclude(email__endswith="@example.com").exists())
        self.assertTrue(clients.filter(contact_client__isnull=False, phone="").exists())  # le bambine
        self.assertTrue(clients.filter(gender=Client.Gender.MALE).exists())
        self.assertEqual(clients.exclude(blacklisted_at=None).exclude(blacklist_reason="").count(), 2)
        self.assertTrue(clients.filter(consents__marketing=True).exists())
        self.assertFalse(clients.filter(consents__privacy=False).exists())
        self.assertEqual(
            set(clients.values_list("categories__name", flat=True).exclude(categories__name=None)),
            {"VIP", "Fedele", "Nuova", "Sposa", "Studentessa"},
        )
        self.assertTrue(clients.filter(notes__text__icontains="mandorla").exists()
                        or clients.filter(notes__isnull=False).exists())

    def test_insights_and_cash_agree_with_the_sales(self):
        today = timezone.localdate()
        first = today - dt.timedelta(days=int(DAYS))
        query = f"period=month&date_from={first.isoformat()}&date_to={today.isoformat()}"
        res = self._get(OWNER, f"/api/insights/kpis?{query}")
        self.assertEqual(res.status_code, 200, res.content)
        kpis = res.json()
        sales = Sale.objects.filter(salon=self.salon, deposit_appointment__isnull=True)
        self.assertGreater(kpis["sales_count"], 50)
        self.assertEqual(kpis["sales_count"], sales.count())
        self.assertEqual(Decimal(kpis["revenue"]), sales.aggregate(t=Sum("total"))["t"])
        self.assertEqual(
            kpis["appointments_count"],
            Appointment.objects.filter(salon=self.salon, status=Appointment.Status.CLOSED).count(),
        )
        self.assertGreater(kpis["occupancy_pct"], 20)
        self.assertGreater(Decimal(kpis["avg_ticket"]), Decimal("20"))
        # Ogni visita chiusa ha la sua vendita, e ogni vendita il giorno della visita.
        for visit in Appointment.objects.filter(salon=self.salon, status=Appointment.Status.CLOSED):
            sale = Sale.objects.get(appointment=visit)
            self.assertEqual(timezone.localdate(sale.created_at), timezone.localdate(visit.start))
            self.assertGreaterEqual(sale.created_at, visit.end)
            self.assertEqual(sale.location_id, visit.location_id)
        payments = Payment.objects.filter(sale__salon=self.salon)
        self.assertFalse(payments.exclude(created_at__lte=timezone.now()).exists())
        methods = self._get(OWNER, f"/api/insights/payment-methods?{query}").json()
        # Il denaro arrivato nel periodo: la caparra di oggi può essere stata
        # versata prima, il giorno della prenotazione.
        since = timezone.make_aware(dt.datetime.combine(first, dt.time()))
        self.assertEqual(
            Decimal(methods["payments"]), payments.filter(created_at__gte=since).aggregate(t=Sum("amount"))["t"]
        )
        self.assertTrue({"cash", "card"} <= {row["method"] for row in methods["methods"] if Decimal(row["net"]) > 0})
        by_location = self._get(OWNER, f"/api/insights/by-location?{query}").json()
        self.assertEqual({row["name"] for row in by_location["locations"]}, {"Prati", "Africano"})
        self.assertEqual(
            sum(Decimal(row["revenue"]) for row in by_location["locations"]), Decimal(kpis["revenue"])
        )
        self.assertEqual(Decimal(by_location["unassigned"]["revenue"]), 0)
        services = self._get(OWNER, f"/api/insights/services?{query}").json()
        self.assertGreater(services["total"], 50)
        self.assertEqual(services["by_service"][0]["name_it"], "Manicure flash con semipermanente")
        register = self._get(OWNER, f"/api/sales/register?date={(today - dt.timedelta(days=1)).isoformat()}")
        self.assertEqual(register.status_code, 200, register.content)
        operator = Operator.objects.filter(salon=self.salon).first()
        performance = self._get(OWNER, f"/api/staff/{operator.id}/performance")
        self.assertEqual(performance.status_code, 200, performance.content)
        self.assertGreater(Decimal(performance.json()[-1]["revenue"]), 0)

    def test_past_visits_respect_the_shifts(self):
        from apps.staff.services import shift_windows

        today = timezone.localdate()
        rows = (
            Appointment.objects.filter(salon=self.salon, start__date__lt=today)
            .select_related("operator__salon__settings", "location")
            .prefetch_related("items")
        )
        busy = {}
        for visit in rows:
            local = timezone.localtime(visit.start)
            start = local.hour * 60 + local.minute
            end = start + visit.total_duration_min
            windows = shift_windows(visit.operator, local.date(), visit.location)
            self.assertTrue(any(a <= start and end <= b for a, b in windows), (visit, windows))
            if visit.status == Appointment.Status.CANCELLED:
                continue
            for other_start, other_end in busy.get((visit.operator_id, local.date()), []):
                self.assertTrue(end <= other_start or start >= other_end, visit)
            busy.setdefault((visit.operator_id, local.date()), []).append((start, end))

    def test_stock_by_location_with_real_movements(self):
        levels = StockLevel.objects.filter(salon=self.salon)
        self.assertEqual(set(levels.values_list("location__name", flat=True)), {"Prati", "Africano"})
        self.assertTrue(self.salon.inventory_settings.stock_by_location)
        movements = self.salon.stock_movements.all()
        self.assertTrue(movements.filter(kind="load").exists())
        self.assertTrue(movements.filter(kind="transfer", location=self.africano, qty__gt=0).exists())
        # La giacenza di ogni sede è la somma dei suoi movimenti, e qualcosa è sotto scorta.
        for level in levels.select_related("product"):
            moved = movements.filter(product=level.product, location=level.location).aggregate(t=Sum("qty"))["t"]
            self.assertEqual(level.qty, moved, level)
        self.assertTrue(any(level.qty <= level.product.min_threshold for level in levels.select_related("product")))
        res = self._get(OWNER, "/api/inventory/products?limit=50")
        self.assertEqual(res.status_code, 200, res.content)

    def test_loyalty_gift_cards_and_package(self):
        self.assertTrue(self.salon.loyalty_programs.filter(name="NCN Club").exists())
        self.assertTrue(self.salon.coupons.filter(code="BENVENUTA10").exists())
        self.assertTrue(self.salon.packages.filter(name="5 Manicure flash con semipermanente", active=True).exists())
        self.assertTrue(GiftCard.objects.filter(salon=self.salon, kind=GiftCard.Kind.GIFT).exists())
        self.assertEqual(
            set(self.salon.automations.values_list("event", flat=True)),
            {"appointment_upcoming", "visit_completed", "client_inactive"},
        )

    def test_no_message_can_leave(self):
        events = OutboxEvent.objects.filter(salon=self.salon)
        self.assertTrue(events.exists())
        self.assertFalse(events.exclude(status=OutboxEvent.Status.SKIPPED).exists())
        status = self._get(OWNER, "/api/core/outbox/status").json()
        self.assertEqual((status["demo"], status["pending"], status["failed"]), (True, 0, 0))


class ShowcaseRefusalsTests(TestCase):
    """Il comando non parte dove non deve e non tocca i saloni veri."""

    def test_without_debug_it_needs_the_explicit_flag(self):
        with self.assertRaises(CommandError) as raised:
            _seed("--days", "0")
        self.assertIn("--allow-production", str(raised.exception))
        self.assertIn("potenziale cliente", str(raised.exception))
        self.assertFalse(Salon.objects.exists())
        self.assertFalse(User.objects.exists())

    @override_settings(DEBUG=True)
    def test_the_slug_of_a_real_salon_is_refused(self):
        real = Salon.objects.create(name="New Concept Nails vero", slug="newconceptnails")
        Client.objects.create(salon=real, first_name="Cliente", last_name="Vera", phone="+393331110000")
        for args in ((), ("--reset",)):
            with self.assertRaises(CommandError):
                _seed("--days", "0", *args)
        self.assertEqual(Client.objects.filter(salon=real).count(), 1)
        self.assertFalse(User.objects.filter(email=OWNER).exists())

    @override_settings(DEBUG=True)
    def test_an_access_of_a_real_salon_is_refused(self):
        real = Salon.objects.create(name="Salone vero", slug="vero")
        user = User.objects.create_user(email=DESK_PRATI, password="password-vera-1")
        Membership.objects.create(user=user, salon=real, is_owner=True)
        with self.assertRaises(CommandError):
            _seed("--days", "0")
        user.refresh_from_db()
        self.assertTrue(user.check_password("password-vera-1"))
        self.assertFalse(Salon.objects.filter(slug="newconceptnails").exists())

    @override_settings(DEBUG=True)
    def test_an_unknown_profile_is_refused(self):
        with self.assertRaises(CommandError):
            call_command("seed_showcase", "nessuno", stdout=StringIO())


@time_machine.travel(TRAVEL, tick=True)
@override_settings(DEBUG=True)
class ShowcaseResetTests(TestCase):
    def test_reset_recreates_only_the_demo_and_cleans_up_everything(self):
        real = Salon.objects.create(name="Salone vero", slug="vero")
        Client.objects.create(salon=real, first_name="Cliente", last_name="Vera", phone="+393331110000")
        before = row_counts()

        output = _seed("--days", "1", "--allow-production")
        self.assertIn("newconceptnails", output)
        first = Salon.objects.get(slug="newconceptnails")
        self.assertIn("c'è già", _seed("--days", "1"))
        self.assertTrue(Salon.objects.filter(pk=first.pk).exists())

        password = re.search(rf"{re.escape(OWNER)}\s+(\S+)", _seed("--days", "1", "--reset")).group(1)
        self.assertFalse(Salon.objects.filter(pk=first.pk).exists())
        again = Salon.objects.get(slug="newconceptnails")
        self.assertTrue(again.is_demo)
        self.assertTrue(User.objects.get(email=OWNER).check_password(password))
        self.assertTrue(Appointment.objects.filter(salon=again).exists())
        # Il salone vero è intatto.
        self.assertEqual(Client.objects.filter(salon=real).count(), 1)

        from ..demo import delete_demo_salon

        delete_demo_salon(again)
        after = row_counts()
        self.assertEqual({k: (before[k], after[k]) for k in before if before[k] != after[k]}, {})

    def test_the_result_counts_what_was_built(self):
        from ..showcase import PROFILES
        from ..showcase.builder import build_showcase

        result = build_showcase(PROFILES["newconceptnails"], password=PASSWORD, days=1, future_days=2)
        self.assertIsInstance(result, ShowcaseResult)
        self.assertFalse(result.closed_today)
        self.assertEqual(result.rejected, 0)
        self.assertEqual(result.counts["locations"], 2)
        self.assertEqual(result.counts["visits_today"], Appointment.objects.filter(
            salon=result.salon, start__date=timezone.localdate()).count())
