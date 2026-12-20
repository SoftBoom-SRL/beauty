"""Statistiche per sede: `location_id` sugli insight e il confronto fra sedi.

Maggio 2026, due sedi: al Centro Anna (100 €, Giulia), a Nord Bea (70 €,
Marta), più una visita di Cora senza sede (con Giulia) e una vendita al banco
da 10 € senza sede. La regola è quella dell'agenda: una sede = i suoi dati più
quelli senza sede. Senza `location_id` i numeri sono quelli di sempre, di
tutto il salone.
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase

from apps.accounts.models import Membership, Role, User
from apps.agenda.models import Appointment, AppointmentService
from apps.catalog.models import Service, ServiceCategory
from apps.clients.models import Client
from apps.core.models import Location, Salon
from apps.sales.models import Sale, SaleLine
from apps.staff.models import Operator, WeeklyShift
from common.testing import bearer

from ..services import by_location, kpis, occupancy_by_weekday, revenue_by_category, revenue_series
from .base import _aware

MAY = date(2026, 5, 12)  # martedì


class LocationInsightsTests(TestCase):
    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.nord = Location.objects.create(salon=self.salon, name="Nord")
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Capelli")
        self.service = Service.objects.create(
            salon=self.salon, category=category, name_it="Piega", duration_min=60, price=25
        )
        self.giulia = Operator.objects.create(salon=self.salon, first_name="Giulia", location=self.centro)
        self.marta = Operator.objects.create(salon=self.salon, first_name="Marta", location=self.nord)
        for operator in (self.giulia, self.marta):
            # solo il martedì, 10 ore: maggio 2026 ha 4 martedì → 2400 minuti a testa
            WeeklyShift.objects.create(operator=operator, week_index=0, weekday=1, start_min=540, end_min=1140)
        anna = self._client("Anna", 1)
        bea = self._client("Bea", 2)
        cora = self._client("Cora", 3)
        self._visit(anna, self.giulia, self.centro, 10)
        self._visit(bea, self.marta, self.nord, 11)
        self._visit(cora, self.giulia, None, 15)
        self._sale("100.00", self.centro, anna)
        self._sale("70.00", self.nord, bea)
        self._sale("10.00", None, None)

    def _client(self, name, n):
        return Client.objects.create(salon=self.salon, first_name=name, phone=f"+39333000000{n}")

    def _visit(self, client, operator, location, hour):
        start = _aware(2026, 5, 12, hour)
        visit = Appointment.objects.create(
            salon=self.salon, client=client, operator=operator, start=start, status="closed", location=location
        )
        AppointmentService.objects.create(
            appointment=visit, service=self.service, operator=operator, duration_min=60, price=25
        )
        return visit

    def _sale(self, amount, location, client):
        sale = Sale.objects.create(
            salon=self.salon, kind=Sale.Kind.POS, location=location, client=client, total=Decimal(amount)
        )
        Sale.objects.filter(pk=sale.pk).update(created_at=_aware(2026, 5, 12, 12))
        SaleLine.objects.create(
            sale=sale, line_type=SaleLine.LineType.SERVICE, service=self.service, qty=1,
            unit_price=Decimal(amount), amount=Decimal(amount),
        )

    # ---- senza location_id: com'era ------------------------------------------

    def test_without_a_location_the_numbers_are_those_of_the_whole_salon(self):
        everything = kpis(self.salon, "month", MAY)
        self.assertEqual(everything, kpis(self.salon, "month", MAY, location_ids=None))
        self.assertEqual(everything["revenue"], Decimal("180.00"))
        self.assertEqual(everything["sales_count"], 3)
        self.assertEqual(everything["appointments_count"], 3)
        self.assertEqual(everything["new_clients"], 3)

    def test_the_api_without_location_answers_as_the_service_did(self):
        owner = User.objects.create_user(email="sole@parlour.it", password="x")
        Membership.objects.create(user=owner, salon=self.salon, is_owner=True)
        res = self.client.get("/api/insights/kpis", {"period": "month", "date": "2026-05-12"}, **bearer(owner, self.salon))
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Decimal(res.json()["revenue"]), Decimal("180.00"))
        self.assertEqual(res.json()["appointments_count"], 3)

    # ---- una sede ------------------------------------------------------------

    def test_a_location_has_its_data_plus_what_has_no_location(self):
        centro = kpis(self.salon, "month", MAY, location_ids={self.centro.id})
        self.assertEqual(centro["revenue"], Decimal("110.00"))
        self.assertEqual(centro["sales_count"], 2)
        self.assertEqual(centro["appointments_count"], 2)
        nord = kpis(self.salon, "month", MAY, location_ids={self.nord.id})
        self.assertEqual(nord["revenue"], Decimal("80.00"))
        self.assertEqual(nord["appointments_count"], 2)
        # Bea è nuova per il salone e passa da Nord; Anna dal Centro
        self.assertEqual(nord["new_clients"], 2)  # Bea e Cora (senza sede)

    def test_occupancy_counts_the_team_of_the_location(self):
        def tuesday(location_ids):
            rows = occupancy_by_weekday(self.salon, "month", MAY, location_ids=location_ids)
            return next(r["occupancy_pct"] for r in rows if r["weekday"] == 1)

        # Centro: Giulia, 120 minuti (Anna e Cora senza sede) su 2400
        self.assertEqual(tuesday({self.centro.id}), 5.0)
        # Nord: Marta, 60 su 2400; la visita senza sede di Giulia non è della squadra di Nord
        self.assertEqual(tuesday({self.nord.id}), 2.5)

    def test_who_works_in_two_locations_counts_in_each_only_with_its_shifts(self):
        """Turni per sede e analisi per sede insieme. Rosa gira fra le sedi: il
        martedì al Centro, il mercoledì a Nord. L'agenda di una sede la conta
        solo nei suoi giorni lì; l'occupazione della sede contava invece tutti i
        suoi turni, e il confronto fra sedi metteva le sue ore di Nord anche al
        Centro e quelle del Centro a Nord."""
        rosa = Operator.objects.create(salon=self.salon, first_name="Rosa")
        for weekday, location in ((1, self.centro), (2, self.nord)):
            WeeklyShift.objects.create(
                operator=rosa, week_index=0, weekday=weekday, start_min=540, end_min=1140, location=location
            )
        self._visit(self._client("Dora", 4), rosa, self.centro, 16)
        self._visit(self._client("Elsa", 5), rosa, self.centro, 17)
        wednesday = self._visit(self._client("Fede", 6), rosa, self.nord, 12)
        Appointment.objects.filter(pk=wednesday.pk).update(start=_aware(2026, 5, 13, 12))
        # Centro: (Giulia 120 + Rosa 120) su (Giulia 2400 + i martedì di Rosa 2400)
        centro = kpis(self.salon, "month", MAY, location_ids={self.centro.id})
        self.assertEqual(centro["occupancy_pct"], 5.0)
        # Nord: (Marta 60 + Rosa 60) su (Marta 2400 + i mercoledì di Rosa 2400)
        nord = kpis(self.salon, "month", MAY, location_ids={self.nord.id})
        self.assertEqual(nord["occupancy_pct"], 2.5)
        rows = {r["name"]: r["occupancy_pct"] for r in by_location(self.salon, "month", MAY)["locations"]}
        self.assertEqual(rows, {"Centro": 5.0, "Nord": 2.5})

    def test_series_and_categories_follow_the_location(self):
        series = revenue_series(self.salon, "month", "month", MAY, location_ids={self.nord.id})
        self.assertEqual(sum(p["revenue"] for p in series), Decimal("80.00"))
        rows = revenue_by_category(self.salon, "month", MAY, location_ids={self.nord.id})
        self.assertEqual(next(r["revenue"] for r in rows if r["category"] == "Capelli"), Decimal("80.00"))
        everything = revenue_by_category(self.salon, "month", MAY)
        self.assertEqual(next(r["revenue"] for r in everything if r["category"] == "Capelli"), Decimal("180.00"))

    # ---- confronto -----------------------------------------------------------

    def test_the_comparison_has_a_row_per_location_and_says_what_is_shared(self):
        result = by_location(self.salon, "month", MAY)
        rows = {r["name"]: r for r in result["locations"]}
        self.assertEqual(list(rows), ["Centro", "Nord"])  # la principale prima
        self.assertEqual(rows["Centro"]["revenue"], Decimal("110.00"))
        self.assertEqual(rows["Nord"]["revenue"], Decimal("80.00"))
        self.assertEqual(result["unassigned"], {
            "revenue": Decimal("10.00"), "sales_count": 1, "appointments_count": 1,
        })

    # ---- chi vede solo alcune sedi -------------------------------------------

    def test_a_member_limited_to_a_location_sees_its_numbers(self):
        role = Role.objects.create(salon=self.salon, name="Analisi di prova", scopes=["insights"])
        user = User.objects.create_user(email="centro@parlour.it", password="x")
        Membership.objects.create(user=user, salon=self.salon, role=role).locations.set([self.centro])
        auth = bearer(user, self.salon)
        params = {"period": "month", "date": "2026-05-12"}
        res = self.client.get("/api/insights/kpis", params, **auth)
        self.assertEqual(Decimal(res.json()["revenue"]), Decimal("110.00"))
        self.assertEqual(self.client.get("/api/insights/kpis", {**params, "location_id": self.nord.id}, **auth).status_code, 403)
        for url in ("/api/insights/revenue-series", "/api/insights/revenue-by-category", "/api/insights/occupancy-by-weekday"):
            self.assertEqual(self.client.get(url, {**params, "location_id": self.nord.id}, **auth).status_code, 403, url)
        compared = self.client.get("/api/insights/by-location", params, **auth).json()
        self.assertEqual([r["name"] for r in compared["locations"]], ["Centro"])

    def test_the_comparison_needs_the_insights_permission(self):
        role = Role.objects.create(salon=self.salon, name="Agenda di prova", scopes=["agenda"])
        user = User.objects.create_user(email="banco@parlour.it", password="x")
        Membership.objects.create(user=user, salon=self.salon, role=role)
        res = self.client.get("/api/insights/by-location", **bearer(user, self.salon))
        self.assertEqual(res.status_code, 403)
