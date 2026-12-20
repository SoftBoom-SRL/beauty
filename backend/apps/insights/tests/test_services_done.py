"""Servizi svolti per operatrice e per servizio, su un periodo libero e per sede (GET /api/insights/services).

Rilievi 6 e 10: in Analisi c'erano solo il venduto per categoria e il numero
di visite chiuse. Quanti trattamenti ha fatto Giulia nel trimestre, o quante
manicure ha fatto una sede in un intervallo, non si sapeva.
"""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Membership, Role, User
from apps.agenda.models import Appointment, AppointmentService
from apps.catalog.models import Service, ServiceCategory
from apps.clients.models import Client
from apps.core.models import Location, Salon
from apps.sales.models import Sale, SaleLine
from apps.staff.models import Operator
from common.testing import aware, bearer

from ..services import services_done


class ServicesDoneTests(TestCase):
    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.north = Location.objects.create(salon=self.salon, name="Nord", is_default=True)
        self.centre = Location.objects.create(salon=self.salon, name="Centro")
        cat = ServiceCategory.objects.create(salon=self.salon, name_it="Mani")
        self.mani = Service.objects.create(salon=self.salon, category=cat, name_it="Manicure", name_en="Manicure",
                                           duration_min=30, price=Decimal("25"))
        self.semi = Service.objects.create(salon=self.salon, category=cat, name_it="Semipermanente",
                                           duration_min=45, price=Decimal("35"))
        self.giulia = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="Rossi")
        self.anna = Operator.objects.create(salon=self.salon, first_name="Anna", last_name="Neri")
        self.client_obj = Client.objects.create(salon=self.salon, first_name="Sofia", phone="+393331112222")
        self.today = timezone.localdate()
        self.day = self.today.replace(day=1)

    def _visit(self, items, *, status="closed", location=None, hour=10, day=None):
        appt = Appointment.objects.create(
            salon=self.salon, client=self.client_obj, operator=items[0][1], start=aware(day or self.day, hour),
            status=status, location=location,
        )
        for order, (service, operator) in enumerate(items):
            AppointmentService.objects.create(appointment=appt, service=service, operator=operator,
                                              duration_min=service.duration_min, price=service.price, order=order)
        return appt

    def _sold(self, lines, location=None):
        sale = Sale.objects.create(salon=self.salon, kind="pos", location=location,
                                   total=sum((Decimal(a) for _, _, a in lines), Decimal("0")))
        for service, operator, amount in lines:
            SaleLine.objects.create(sale=sale, operator=operator, service=service, line_type="service",
                                    unit_price=Decimal(amount), amount=Decimal(amount))
        return sale

    def _month(self, **kw):
        return services_done(self.salon, "month", self.today, **kw)

    def test_without_data(self):
        self.assertEqual(self._month(), {"total": 0, "revenue": Decimal("0.00"), "by_operator": [], "by_service": []})

    def test_counts_by_operator_and_by_service(self):
        self._visit([(self.mani, self.giulia), (self.semi, self.giulia)], location=self.north)
        self._visit([(self.mani, self.anna), (self.mani, self.giulia)], location=self.centre, hour=12)
        self._visit([(self.semi, self.anna)], status="cancelled", hour=15)   # annullata: non svolta
        self._visit([(self.semi, self.anna)], status="confirmed", hour=16)   # non ancora chiusa
        self._sold([(self.mani, self.giulia, "25.00"), (self.semi, self.giulia, "35.00")], location=self.north)
        self._sold([(self.mani, self.anna, "20.00")], location=self.centre)
        data = self._month()
        self.assertEqual(data["total"], 4)
        self.assertEqual(data["revenue"], Decimal("80.00"))
        self.assertEqual([(r["name"], r["count"], r["revenue"]) for r in data["by_operator"]], [
            ("Giulia Rossi", 3, Decimal("60.00")), ("Anna Neri", 1, Decimal("20.00")),
        ])
        self.assertEqual([(r["name_it"], r["category"], r["count"], r["revenue"]) for r in data["by_service"]], [
            ("Manicure", "Mani", 3, Decimal("45.00")), ("Semipermanente", "Mani", 1, Decimal("35.00")),
        ])

    def test_by_location_and_free_range(self):
        self._visit([(self.mani, self.giulia)], location=self.north)
        self._visit([(self.mani, self.anna)], location=self.centre, hour=12)
        self._visit([(self.semi, self.anna)], hour=14)  # senza sede: in ogni sede, come in agenda
        north = self._month(location_ids=frozenset({self.north.id}))
        self.assertEqual(north["total"], 2)
        self.assertEqual({r["name"]: r["count"] for r in north["by_operator"]}, {"Giulia Rossi": 1, "Anna Neri": 1})
        one_day = services_done(self.salon, "month", date_from=self.day, date_to=self.day)
        self.assertEqual(one_day["total"], 3)

    def test_addons_are_not_services_done(self):
        """La nail art della manicure o «Capelli lunghi +15'» non sono un trattamento in più:
        Giulia che fa una manicure con la nail art ha fatto un servizio, non due. Il venduto
        resta quello di tutte le righe servizio, aggiuntivi compresi (la regola di «Per categoria»)."""
        nail_art = Service.objects.create(salon=self.salon, category=self.mani.category, name_it="Nail art",
                                          duration_min=0, price=Decimal("10"), is_addon=True)
        self._visit([(self.mani, self.giulia), (nail_art, self.giulia)], location=self.north)
        self._sold([(self.mani, self.giulia, "25.00"), (nail_art, self.giulia, "10.00")], location=self.north)
        data = self._month()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["revenue"], Decimal("35.00"))
        self.assertEqual([(r["name"], r["count"], r["revenue"]) for r in data["by_operator"]], [
            ("Giulia Rossi", 1, Decimal("35.00")),
        ])
        self.assertEqual({r["name_it"]: (r["count"], r["revenue"]) for r in data["by_service"]}, {
            "Manicure": (1, Decimal("25.00")), "Nail art": (0, Decimal("10.00")),
        })

    def test_a_session_without_a_sale_is_still_a_service_done(self):
        """La seduta di un pacchetto o un omaggio: niente incasso, ma il servizio è fatto."""
        self._visit([(self.mani, self.giulia)])
        [row] = self._month()["by_operator"]
        self.assertEqual((row["count"], row["revenue"]), (1, Decimal("0.00")))

    def test_endpoint_and_permission(self):
        owner = User.objects.create_user(email="sole@theparlour.it", password="x" * 10)
        Membership.objects.create(user=owner, salon=self.salon, is_owner=True)
        desk = User.objects.create_user(email="desk@theparlour.it", password="x" * 10)
        role = Role.objects.create(salon=self.salon, name="Banco prova", scopes=["sales", "agenda"])
        Membership.objects.create(user=desk, salon=self.salon, role=role)
        self._visit([(self.mani, self.giulia)], location=self.north)
        self._visit([(self.mani, self.anna)], location=self.centre, hour=12)
        res = self.client.get(f"/api/insights/services?period=month&location_id={self.centre.id}", **bearer(owner, self.salon))
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["total"], 1)
        self.assertEqual(res.json()["by_operator"][0]["name"], "Anna Neri")
        self.assertEqual(self.client.get("/api/insights/services", **bearer(desk, self.salon)).status_code, 403)
