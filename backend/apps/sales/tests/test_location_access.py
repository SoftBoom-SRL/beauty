"""Profili sede in cassa: chi è limitato ad alcune sedi vede gli incassi di quelle.

Storico, cassa del giorno e riquadro incassi contano le vendite delle sue sedi
e quelle senza sede (le vendite al banco di prima, che non avevano sede); lo
scontrino di un'altra sede è un 404. Chi non ha sedi assegnate vede i totali
di sempre.
"""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Membership, Role, User
from apps.clients.models import Client
from apps.core.models import Location, Salon
from common.testing import bearer, post_json

from ..models import Payment, Sale, SaleLine
from ..reports import day_summary


class _TwoLocationsSetup:
    """Due sedi, una vendita per sede e una al banco; un membro che le vede tutte e uno del Centro."""

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.nord = Location.objects.create(salon=self.salon, name="Nord")
        self.sofia = Client.objects.create(salon=self.salon, first_name="Sofia", last_name="R", phone="+393330000001")
        self.sale_centro = self._sale("50.00", self.centro)
        self.sale_nord = self._sale("70.00", self.nord)
        self.sale_counter = self._sale("10.00", None)  # al banco, senza sede
        role = Role.objects.create(salon=self.salon, name="Cassa di prova", scopes=["sales", "agenda"])
        self.all_user = User.objects.create_user(email="tutte@parlour.it", password="x")
        Membership.objects.create(user=self.all_user, salon=self.salon, role=role)
        self.centro_user = User.objects.create_user(email="centro@parlour.it", password="x")
        membership = Membership.objects.create(user=self.centro_user, salon=self.salon, role=role)
        membership.locations.set([self.centro])

    def _sale(self, amount, location):
        sale = Sale.objects.create(
            salon=self.salon, kind=Sale.Kind.POS, client=self.sofia, location=location, total=Decimal(amount)
        )
        SaleLine.objects.create(
            sale=sale, line_type=SaleLine.LineType.PRODUCT, qty=1, unit_price=Decimal(amount), amount=Decimal(amount)
        )
        Payment.objects.create(sale=sale, method=Payment.Method.CASH, amount=Decimal(amount))
        return sale

    def _get(self, user, url, **params):
        return self.client.get(url, params, **bearer(user, self.salon))


class SalesLocationAccessTests(_TwoLocationsSetup, TestCase):
    def test_without_locations_the_totals_are_the_same_as_before(self):
        history = self._get(self.all_user, "/api/sales/").json()
        self.assertEqual(history["count"], 3)
        self.assertEqual(Decimal(history["kpi"]["revenue"]), Decimal("130.00"))
        summary = self._get(self.all_user, "/api/sales/today-summary").json()
        self.assertEqual(Decimal(summary["total"]), Decimal("130.00"))
        self.assertEqual(Decimal(summary["cash_in"]), Decimal("130.00"))
        self.assertEqual(day_summary(self.salon, timezone.localdate()), day_summary(self.salon, timezone.localdate(), None))
        register = self._get(self.all_user, "/api/sales/register").json()
        self.assertEqual(Decimal(register["by_method"]["cash"]), Decimal("130.00"))

    def test_the_history_keeps_her_location_and_the_sales_without_one(self):
        history = self._get(self.centro_user, "/api/sales/").json()
        self.assertEqual({s["id"] for s in history["items"]}, {self.sale_centro.id, self.sale_counter.id})
        self.assertEqual(Decimal(history["kpi"]["revenue"]), Decimal("60.00"))

    def test_the_register_and_the_summary_count_only_her_locations(self):
        register = self._get(self.centro_user, "/api/sales/register").json()
        self.assertEqual(Decimal(register["by_method"]["cash"]), Decimal("60.00"))
        self.assertEqual({p["sale_id"] for p in register["payments"]}, {self.sale_centro.id, self.sale_counter.id})
        summary = self._get(self.centro_user, "/api/sales/today-summary").json()
        self.assertEqual(Decimal(summary["total"]), Decimal("60.00"))
        self.assertEqual(Decimal(summary["cash_in"]), Decimal("60.00"))

    def test_a_location_filter_outside_hers_is_forbidden(self):
        self.assertEqual(self._get(self.centro_user, "/api/sales/", location_id=self.nord.id).status_code, 403)
        self.assertEqual(self._get(self.centro_user, "/api/sales/register", location_id=self.nord.id).status_code, 403)
        # chi le vede tutte filtra per sede
        history = self._get(self.all_user, "/api/sales/", location_id=self.nord.id).json()
        self.assertEqual({s["id"] for s in history["items"]}, {self.sale_nord.id, self.sale_counter.id})

    def test_the_agenda_summary_follows_the_location(self):
        """Rilievo 33: con più sedi il riquadro incassi dell'agenda è quello della sede che si guarda."""
        summary = self._get(self.all_user, "/api/sales/today-summary", location_id=self.nord.id).json()
        self.assertEqual(Decimal(summary["total"]), Decimal("80.00"))   # Nord + al banco senza sede
        self.assertEqual(Decimal(summary["cash_in"]), Decimal("80.00"))
        res = self._get(self.centro_user, "/api/sales/today-summary", location_id=self.nord.id)
        self.assertEqual(res.status_code, 403)
        summary = self._get(self.centro_user, "/api/sales/today-summary", location_id=self.centro.id).json()
        self.assertEqual(Decimal(summary["total"]), Decimal("60.00"))

    def test_a_sale_of_the_other_location_does_not_exist_for_her(self):
        self.assertEqual(self._get(self.centro_user, f"/api/sales/{self.sale_nord.id}").status_code, 404)
        self.assertEqual(self._get(self.centro_user, f"/api/sales/{self.sale_centro.id}").status_code, 200)
        self.assertEqual(self._get(self.all_user, f"/api/sales/{self.sale_nord.id}").status_code, 200)

    def test_a_counter_sale_in_another_location_is_forbidden(self):
        body = {
            "blocks": [{"operator_id": None, "lines": [
                {"line_type": "product", "qty": 1, "unit_price": "5.00", "discount_pct": 0, "is_gift": False,
                 "product_id": None},
            ]}],
            "payments": [{"method": "cash", "amount": "5.00"}],
            "location_id": self.nord.id,
        }
        res = post_json(self.client, "/api/sales/pos", body, **bearer(self.centro_user, self.salon))
        self.assertEqual(res.status_code, 403)


class CashMovementsLocationAccessTests(_TwoLocationsSetup, TestCase):
    """I movimenti di cassa del titolare seguono le sedi come i pagamenti.

    Senza, a chi vede solo il Centro il fondo cassa versato a Nord finiva
    nell'incassato e nell'elenco «Rettifiche» della sua cassa del giorno.
    """

    def setUp(self):
        super().setUp()
        from ..corrections import record_cash_movement

        owner = User.objects.create_user(email="titolare@parlour.it", password="x")
        self.m_nord = record_cash_movement(
            self.salon, amount="20.00", method="cash", reason="Fondo cassa Nord", location=self.nord, actor=owner
        )
        self.m_centro = record_cash_movement(
            self.salon, amount="7.00", method="cash", reason="Fondo cassa Centro", location=self.centro, actor=owner
        )
        self.m_none = record_cash_movement(
            self.salon, amount="-5.00", method="card", reason="Spesa senza sede", actor=owner
        )

    def test_without_locations_every_movement_counts_as_before(self):
        register = self._get(self.all_user, "/api/sales/register").json()
        self.assertEqual(Decimal(register["adjustments"]), Decimal("22.00"))
        self.assertEqual(
            {m["id"] for m in register["movements"]}, {self.m_nord.id, self.m_centro.id, self.m_none.id}
        )
        self.assertEqual(Decimal(register["cash_in"]), Decimal("152.00"))
        summary = self._get(self.all_user, "/api/sales/today-summary").json()
        self.assertEqual(Decimal(summary["adjustments"]), Decimal("22.00"))
        self.assertEqual(Decimal(summary["cash_in"]), Decimal("152.00"))

    def test_her_register_counts_her_movements_and_those_without_location(self):
        register = self._get(self.centro_user, "/api/sales/register").json()
        self.assertEqual({m["id"] for m in register["movements"]}, {self.m_centro.id, self.m_none.id})
        self.assertEqual(Decimal(register["adjustments"]), Decimal("2.00"))
        self.assertEqual(
            {k: Decimal(v) for k, v in register["adjustments_by_method"].items()},
            {"cash": Decimal("7.00"), "card": Decimal("-5.00")},
        )
        self.assertEqual(Decimal(register["cash_in"]), Decimal("62.00"))
        summary = self._get(self.centro_user, "/api/sales/today-summary").json()
        self.assertEqual(Decimal(summary["adjustments"]), Decimal("2.00"))
        self.assertEqual(Decimal(summary["cash_in"]), Decimal("62.00"))

    def test_the_location_filter_applies_to_the_movements_too(self):
        register = self._get(self.all_user, "/api/sales/register", location_id=self.nord.id).json()
        self.assertEqual({m["id"] for m in register["movements"]}, {self.m_nord.id, self.m_none.id})
        self.assertEqual(Decimal(register["adjustments"]), Decimal("15.00"))
        self.assertEqual(Decimal(register["cash_in"]), Decimal("95.00"))  # 70 Nord + 10 al banco + 15
