"""Rendimento delle operatrici: la serie mensile, incassi e costo orario solo
a chi ha il permesso, le clienti di oggi e quelle servite.

Caccia del 22/09:
- 09-01 / 10-09 (C6): incassi, spesa delle clienti e costo orario solo a chi ha
  il permesso; agli altri null (mai 0) con `cash_hidden`;
- 09-04: chi fa un servizio secondario conta la visita.
"""

import datetime as dt
import json
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.agenda.models import Appointment
from apps.catalog.models import Service
from apps.clients.models import Client
from apps.core.models import Salon
from apps.sales.models import Sale, SaleLine
from common.testing import aware

from ..models import Operator
from ..stats import served_clients, today_clients_by_operator
from .base import _StaffSetup


class PerformanceSeriesTests(TestCase):
    """La serie di rendimento non deve poter essere allungata a piacere."""

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.operator = Operator.objects.create(
            salon=self.salon, first_name="Giulia", last_name="Rossi"
        )

    def test_months_are_capped(self):
        from ..stats import MAX_PERFORMANCE_MONTHS, performance_series

        series = performance_series(self.operator, months=5_000_000)
        self.assertEqual(len(series), MAX_PERFORMANCE_MONTHS)

    def test_months_below_one_fall_back_to_one(self):
        from ..stats import performance_series

        self.assertEqual(len(performance_series(self.operator, months=0)), 1)

    def test_series_is_built_with_a_bounded_number_of_queries(self):
        from ..stats import performance_series

        # una query per l'incasso, una per i servizi svolti, una per le clienti: mai una per mese
        with self.assertNumQueries(3):
            series = performance_series(self.operator, months=24)
        self.assertEqual(len(series), 24)
        self.assertEqual(series[-1]["month"], timezone.localdate().strftime("%Y-%m"))

    def test_revenue_is_split_between_services_and_products(self):
        """Il salone voleva servizi e prodotti separati, non un totale unico."""
        from ..stats import performance_series

        sale = Sale.objects.create(salon=self.salon, kind="pos", total=Decimal("100"))
        for line_type, amount in (("service", "60"), ("product", "25"), ("gift_card", "15")):
            SaleLine.objects.create(
                sale=sale, operator=self.operator, line_type=line_type, qty=1,
                unit_price=Decimal(amount), amount=Decimal(amount),
            )
        row = performance_series(self.operator, months=1)[-1]
        self.assertEqual(row["revenue"], Decimal("100"))
        self.assertEqual(row["services_revenue"], Decimal("60"))
        self.assertEqual(row["products_revenue"], Decimal("25"))


class CashDataVisibilityTests(_StaffSetup):
    """C6: il ruolo «Operatrice» è dato proprio perché non veda gli incassi."""

    def setUp(self):
        super().setUp()
        self._visit(timezone.now() - dt.timedelta(days=1), [(self.cut, self.bea)])
        sale = Sale.objects.create(salon=self.salon, kind="pos", client=self.xenia, total=Decimal("250"))
        SaleLine.objects.create(
            sale=sale, operator=self.bea, line_type="service", qty=1,
            unit_price=Decimal("250"), amount=Decimal("250"),
        )

    def _bea_row(self, auth):
        res = self.client.get("/api/staff/", **auth)
        self.assertEqual(res.status_code, 200, res.content)
        return next(o for o in res.json() if o["id"] == self.bea.id)

    def test_operatrice_role_sees_no_cash_nor_salary(self):
        auth = self._member("junior@parlour.it", ["agenda", "clients"])
        row = self._bea_row(auth)
        self.assertIsNone(row["month_revenue"])
        self.assertIsNone(row["hourly_cost"])
        self.assertIs(row["cash_hidden"], True)
        self.assertEqual(row["today_clients"], 0)  # non è un dato di cassa: resta

        perf = self.client.get(f"/api/staff/{self.bea.id}/performance?months=36", **auth).json()
        self.assertEqual(len(perf), 36)
        self.assertTrue(all(m["revenue"] is None and m["cash_hidden"] for m in perf))

        served = self.client.get(f"/api/staff/{self.bea.id}/clients", **auth).json()
        self.assertEqual(len(served), 1)
        self.assertEqual(served[0]["first_name"], "Xenia")
        for key in ("total_spent", "visits", "last_visit"):
            self.assertIsNone(served[0][key], key)
        self.assertIs(served[0]["cash_hidden"], True)

        detail = self.client.get(f"/api/staff/{self.bea.id}", **auth).json()
        self.assertIsNone(detail["hourly_cost"])
        self.assertIs(detail["cash_hidden"], True)

    def test_sales_scope_sees_the_cash_but_not_the_salary(self):
        auth = self._member("cassa@parlour.it", ["agenda", "clients", "sales"])
        row = self._bea_row(auth)
        self.assertEqual(Decimal(row["month_revenue"]), Decimal("250"))
        self.assertIsNone(row["hourly_cost"])
        self.assertIs(row["cash_hidden"], True)
        served = self.client.get(f"/api/staff/{self.bea.id}/clients", **auth).json()
        self.assertEqual(Decimal(served[0]["total_spent"]), Decimal("250"))
        self.assertEqual(served[0]["visits"], 1)
        self.assertIs(served[0]["cash_hidden"], False)
        perf = self.client.get(f"/api/staff/{self.bea.id}/performance", **auth).json()
        self.assertEqual(Decimal(perf[-1]["revenue"]), Decimal("250"))

    def test_team_scope_sees_the_salary_but_not_the_cash(self):
        auth = self._member("hr@parlour.it", ["team"])
        row = self._bea_row(auth)
        self.assertEqual(Decimal(row["hourly_cost"]), Decimal("18.50"))
        self.assertIsNone(row["month_revenue"])
        self.assertIs(row["cash_hidden"], True)

    def test_the_owner_sees_everything(self):
        auth = self._member("titolare@parlour.it", owner=True)
        row = self._bea_row(auth)
        self.assertEqual(Decimal(row["month_revenue"]), Decimal("250"))
        self.assertEqual(Decimal(row["hourly_cost"]), Decimal("18.50"))
        self.assertIs(row["cash_hidden"], False)

    def test_the_agenda_colour_patch_does_not_leak_the_salary(self):
        auth = self._member("junior@parlour.it", ["agenda", "clients"])
        res = self.client.patch(
            f"/api/staff/{self.bea.id}/color", data=json.dumps({"color": "#112233"}),
            content_type="application/json", **auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIsNone(res.json()["hourly_cost"])


class SecondaryOperatorTests(_StaffSetup):
    """09-04: Bea fa i tagli dopo i colori di Anna."""

    def test_the_second_operator_counts_today(self):
        today = timezone.localdate()
        noon = timezone.make_aware(dt.datetime.combine(today, dt.time(12, 0)))
        self._visit(noon, [(self.color, self.anna), (self.cut, self.bea)])
        counts = today_clients_by_operator([self.anna, self.bea], today)
        self.assertEqual(counts, {self.anna.id: 1, self.bea.id: 1})

    def test_two_services_of_the_same_visit_count_once(self):
        today = timezone.localdate()
        noon = timezone.make_aware(dt.datetime.combine(today, dt.time(12, 0)))
        self._visit(noon, [(self.color, self.anna), (self.cut, self.bea), (self.color, self.bea)])
        self.assertEqual(today_clients_by_operator([self.bea], today), {self.bea.id: 1})

    def test_served_clients_include_the_secondary_visits(self):
        past = timezone.now() - dt.timedelta(days=3)
        self._visit(past, [(self.color, self.anna), (self.cut, self.bea), (self.cut, self.bea)])
        rows = served_clients(self.bea)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["client_id"], self.xenia.id)
        self.assertEqual(rows[0]["visits"], 1)
        # E per la principale nulla cambia.
        self.assertEqual(served_clients(self.anna)[0]["visits"], 1)

    def test_served_clients_are_searched_by_full_name_and_phone(self):
        """03-10 della revisione del 22/12/2026: con nome e cognome insieme l'elenco restava vuoto."""
        self._visit(timezone.now() - dt.timedelta(days=3), [(self.cut, self.bea)])
        self.xenia.first_name, self.xenia.last_name, self.xenia.phone = "Xenia", "De Luca", "+393331234567"
        self.xenia.save()
        for q, found in (("xenia de luca", 1), ("333 1234", 1), ("Xenia Rossi", 0)):
            self.assertEqual(len(served_clients(self.bea, q)), found, q)

    def test_the_same_client_twice_in_a_day_is_one_client(self):
        """Mattina e pomeriggio, o due servizi prenotati come due appuntamenti:
        la cliente della giornata è una (le visite si contano per giorno)."""
        today = timezone.localdate()
        morning = timezone.make_aware(dt.datetime.combine(today, dt.time(10, 0)))
        afternoon = timezone.make_aware(dt.datetime.combine(today, dt.time(16, 0)))
        self._visit(morning, [(self.cut, self.bea)])
        self._visit(afternoon, [(self.color, self.bea)])
        self.assertEqual(today_clients_by_operator([self.bea], today), {self.bea.id: 1})

    def test_served_visits_are_days(self):
        day = timezone.localdate() - dt.timedelta(days=4)
        self._visit(aware(day, 10), [(self.cut, self.bea)])
        self._visit(aware(day, 10), [(self.color, self.anna), (self.cut, self.bea)])
        self._visit(aware(day - dt.timedelta(days=7), 11), [(self.cut, self.bea)])
        self.assertEqual(served_clients(self.bea)[0]["visits"], 2)

    def test_the_list_shows_the_secondary_operator_clients(self):
        auth = self._member("titolare@parlour.it", owner=True)
        today = timezone.localdate()
        noon = timezone.make_aware(dt.datetime.combine(today, dt.time(12, 0)))
        self._visit(noon, [(self.color, self.anna), (self.cut, self.bea)])
        rows = {o["id"]: o for o in self.client.get("/api/staff/", **auth).json()}
        self.assertEqual(rows[self.bea.id]["today_clients"], 1)


class ClientsServedTests(_StaffSetup):
    """11-15 della revisione del 22/12/2026: fra i numeri del mese «Clienti serviti» era il
    totale di sempre, e cambiava con la ricerca scritta nell'elenco delle clienti."""

    def setUp(self):
        super().setUp()
        self.last_month = (timezone.localdate().replace(day=1) - dt.timedelta(days=1)).replace(day=1)
        self.month_before = (self.last_month - dt.timedelta(days=1)).replace(day=1)

    def _count(self, month, **kw):
        from ..stats import performance_series

        rows = performance_series(self.anna, months=3, **kw)
        return next(r["clients_count"] for r in rows if r["month"] == month.strftime("%Y-%m"))

    def test_each_client_counts_once_a_month(self):
        self._visit(aware(self.last_month, 9), [(self.cut, self.anna)])
        # ancora lei, dentro la visita di Bea
        self._visit(aware(self.last_month + dt.timedelta(days=7), 9), [(self.color, self.bea), (self.cut, self.anna)])
        other = self._visit(aware(self.last_month, 11), [(self.color, self.anna)])
        vera = Client.objects.create(salon=self.salon, first_name="Vera", phone="+393339998877")
        Appointment.objects.filter(pk=other.pk).update(client=vera)
        for status in ("cancelled", "no_show"):
            gone = self._visit(aware(self.last_month, 15), [(self.color, self.anna)])
            nina = Client.objects.create(salon=self.salon, first_name=f"Nina {status}")
            Appointment.objects.filter(pk=gone.pk).update(client=nina, status=status)
        self._visit(aware(self.month_before, 9), [(self.cut, self.anna)])
        self.assertEqual(self._count(self.last_month), 2)
        self.assertEqual(self._count(self.month_before), 1)
        # fra un'ora: non è ancora una cliente servita
        self._visit(timezone.now() + dt.timedelta(hours=1), [(self.cut, self.anna)])
        self.assertEqual(self._count(timezone.localdate()), 0)

    def test_by_location(self):
        from apps.core.models import Location

        north = Location.objects.create(salon=self.salon, name="Nord", is_default=True)
        centre = Location.objects.create(salon=self.salon, name="Centro")
        visit = self._visit(aware(self.last_month, 9), [(self.cut, self.anna)])
        Appointment.objects.filter(pk=visit.pk).update(location=north)
        self.assertEqual(self._count(self.last_month, location_ids=frozenset({north.id})), 1)
        self.assertEqual(self._count(self.last_month, location_ids=frozenset({centre.id})), 0)


class OperatorOccupancyTests(_StaffSetup):
    """Occupazione dell'operatrice nel pannello Performance: minuti dei suoi
    servizi / minuti delle sue finestre di turno, la regola di Analisi."""

    def setUp(self):
        from ..models import WeeklyShift

        super().setUp()
        for weekday in range(5):  # lunedì–venerdì 9–17
            WeeklyShift.objects.create(operator=self.anna, week_index=0, weekday=weekday, start_min=540, end_min=1020)
        today = timezone.localdate()
        # il primo del mese di due mesi fa: tutto il mese è passato e fermo
        y, m = today.year, today.month - 2
        if m <= 0:
            m, y = m + 12, y - 1
        self.first = dt.date(y, m, 1)
        nxt = dt.date(y + (m == 12), m % 12 + 1, 1)
        self.weekdays = sum(1 for n in range((nxt - self.first).days) if (self.first + dt.timedelta(days=n)).weekday() < 5)
        self.monday = next(self.first + dt.timedelta(days=n) for n in range(7) if (self.first + dt.timedelta(days=n)).weekday() == 0)

    def _row(self, months=3, auth=None):
        from ..models import Operator
        from ..stats import occupancy_series

        if auth is not None:
            rows = self.client.get(f"/api/staff/{self.anna.id}/performance", {"months": months}, **auth).json()
        else:
            op = Operator.objects.prefetch_related("shifts", "absences", "shift_overrides").get(pk=self.anna.pk)
            rows = occupancy_series(op, months=months)
        return next(r for r in rows if r["month"] == self.first.strftime("%Y-%m"))

    def test_booked_over_shift_minutes(self):
        self._visit(aware(self.monday, 10), [(self.color, self.anna)])            # 60 minuti
        self._visit(aware(self.monday, 11), [(self.cut, self.bea), (self.cut, self.anna)])  # 30 suoi dentro la visita di Bea
        cancelled = self._visit(aware(self.monday, 14), [(self.color, self.anna)])
        cancelled.status = "cancelled"
        cancelled.save(update_fields=["status"])
        row = self._row()
        self.assertEqual(row["booked_min"], 90)
        self.assertEqual(row["shift_min"], self.weekdays * 480)
        self.assertEqual(row["occupancy_pct"], round(90 / (self.weekdays * 480) * 100, 1))

    def test_a_month_without_shifts_has_no_value_not_zero(self):
        self.anna.employed_from = dt.date(self.first.year + (self.first.month == 12), self.first.month % 12 + 1, 1)
        self.anna.save(update_fields=["employed_from"])
        row = self._row()
        self.assertEqual(row["shift_min"], 0)
        self.assertIsNone(row["occupancy_pct"])

    def test_the_performance_endpoint_adds_it_for_everyone_and_keeps_the_rest(self):
        self._visit(aware(self.monday, 10), [(self.color, self.anna)])
        operatrice = self._member("op@theparlour.it", scopes=["agenda", "clients"])
        row = self._row(auth=operatrice)
        self.assertEqual(row["booked_min"], 60)
        self.assertIsNotNone(row["occupancy_pct"])
        # il resto della riga è quello di prima: incassi nascosti senza permesso vendite
        self.assertIsNone(row["revenue"])
        self.assertTrue(row["cash_hidden"])
        self.assertEqual(row["sales_count"], 0)

    def test_by_location_with_her_shifts_of_that_location(self):
        """Anna gira fra le sedi: lunedì–mercoledì al Centro, giovedì–venerdì a
        Mare. Con la sede Mare, incassi e servizi erano di Mare ma l'occupazione
        restava quella di tutte e due le sedi; Analisi per sede invece conta solo
        i turni di Mare. Ora la Performance fa lo stesso: i suoi turni di Mare al
        denominatore, le sue visite di Mare (e quelle senza sede) al numeratore."""
        from apps.core.models import Location

        from ..models import WeeklyShift

        centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        mare = Location.objects.create(salon=self.salon, name="Mare")
        WeeklyShift.objects.filter(operator=self.anna, weekday__gte=3).update(location=mare)
        WeeklyShift.objects.filter(operator=self.anna, weekday__lt=3).update(location=centro)
        thursday = self.monday + dt.timedelta(days=3)
        at_centro = self._visit(aware(self.monday, 10), [(self.color, self.anna)])    # 60 al Centro
        at_mare = self._visit(aware(thursday, 10), [(self.cut, self.anna)])           # 30 a Mare
        Appointment.objects.filter(pk=at_centro.pk).update(location=centro)
        Appointment.objects.filter(pk=at_mare.pk).update(location=mare)
        nxt = dt.date(self.first.year + (self.first.month == 12), self.first.month % 12 + 1, 1)
        days = [self.first + dt.timedelta(days=n) for n in range((nxt - self.first).days)]
        at_mare_days = sum(1 for d in days if d.weekday() in (3, 4))
        owner = self._member("titolare@theparlour.it", owner=True)

        def row(**params):
            rows = self.client.get(f"/api/staff/{self.anna.id}/performance", {"months": 3, **params}, **owner).json()
            return next(r for r in rows if r["month"] == self.first.strftime("%Y-%m"))

        mare_row = row(location_id=mare.id)
        self.assertEqual((mare_row["booked_min"], mare_row["shift_min"]), (30, at_mare_days * 480))
        self.assertEqual(mare_row["occupancy_pct"], round(30 / (at_mare_days * 480) * 100, 1))
        # tutte le sedi: come prima
        self.assertEqual((row()["booked_min"], row()["shift_min"]), (90, self.weekdays * 480))

    def test_same_statuses_as_insights(self):
        from apps.insights.services import _OCCUPIED_STATUSES

        self.assertIn("checked_in", _OCCUPIED_STATUSES)
        for status in ("confirmed", "checked_in", "in_progress", "closed", "no_show"):
            appt = self._visit(aware(self.monday, 9), [(self.cut, self.anna)])
            appt.status = status
            appt.save(update_fields=["status"])
        self.assertEqual(self._row()["booked_min"], 4 * 30, "il no-show non occupa")


class ServicesDoneTests(_StaffSetup):
    """Rilievi 6 e 10: «Vendite (mese)» contava gli scontrini, non i trattamenti. Colore e taglio
    fatti da Anna nella stessa visita valevano 1, e la seduta di un pacchetto (senza incasso) 0."""

    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.day = self.today.replace(day=1)

    def _closed(self, hour, items, **fields):
        appt = self._visit(aware(self.day, hour), items)
        Appointment.objects.filter(pk=appt.pk).update(status="closed", **fields)
        return appt

    def _row(self, rows=None, **kw):
        from ..stats import performance_series

        rows = rows if rows is not None else performance_series(self.anna, months=1, **kw)
        return next(r for r in rows if r["month"] == self.today.strftime("%Y-%m"))

    def test_services_are_the_visit_rows_she_did(self):
        visit = self._closed(9, [(self.color, self.anna), (self.cut, self.anna)])
        sale = Sale.objects.create(salon=self.salon, kind="checkout", total=Decimal("90"), appointment=visit)
        SaleLine.objects.create(sale=sale, operator=self.anna, line_type="service", service=self.color,
                                unit_price=Decimal("90"), amount=Decimal("90"))
        self._closed(11, [(self.cut, self.bea), (self.cut, self.anna)])   # dentro la visita di Bea, senza incasso
        open_visit = self._visit(aware(self.day, 14), [(self.color, self.anna)])  # non ancora chiusa
        Appointment.objects.filter(pk=open_visit.pk).update(status="confirmed")
        row = self._row()
        self.assertEqual(row["sales_count"], 1)
        self.assertEqual(row["services_count"], 3)

    def test_addons_are_not_services_done(self):
        """«Capelli lunghi +15'» sul colore di Anna non è un secondo trattamento: la visita fa 1."""
        long_hair = Service.objects.create(salon=self.salon, category=self.cat, name_it="Capelli lunghi",
                                           duration_min=15, price=Decimal("10"), is_addon=True,
                                           addon_adds_time=True)
        self._closed(9, [(self.color, self.anna), (long_hair, self.anna)])
        self.assertEqual(self._row()["services_count"], 1)

    def test_by_location(self):
        from apps.core.models import Location

        north = Location.objects.create(salon=self.salon, name="Nord", is_default=True)
        centre = Location.objects.create(salon=self.salon, name="Centro")
        self._closed(9, [(self.color, self.anna)], location=north)
        self._closed(10, [(self.cut, self.anna)], location=centre)
        self._closed(11, [(self.cut, self.anna)])  # senza sede: in ogni sede
        self.assertEqual(self._row()["services_count"], 3)
        self.assertEqual(self._row(location_ids=frozenset({north.id}))["services_count"], 2)
        self.assertEqual(self._row(location_ids=frozenset({centre.id}))["services_count"], 2)

    def test_the_endpoint_shows_it_without_the_sales_permission(self):
        """Non è un dato di cassa: la vede anche chi non vede gli incassi."""
        self._closed(9, [(self.color, self.anna), (self.cut, self.anna)])
        operatrice = self._member("op@theparlour.it", scopes=["agenda", "clients"])
        rows = self.client.get(f"/api/staff/{self.anna.id}/performance", {"months": 1}, **operatrice).json()
        row = self._row(rows)
        self.assertEqual(row["services_count"], 2)
        self.assertIsNone(row["revenue"])
