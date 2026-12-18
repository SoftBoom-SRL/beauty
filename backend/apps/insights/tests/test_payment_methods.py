"""Incassi per metodo di pagamento su ogni periodo e per sede (GET /api/insights/payment-methods).

Rilievo 5: la divisione per metodo c'era solo nella Cassa di un giorno, sempre
di tutto il salone. Il titolare non sapeva quanto era entrato a novembre in
contanti, carta e bonifico, né quanto aveva incassato una sede. Qui lo stesso
conto della Cassa del giorno, su mese, anno o intervallo, per sede o in totale.
"""

import datetime as dt
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Membership, Role, User
from apps.core.models import Location, Salon
from apps.sales.corrections import record_cash_movement
from apps.sales.models import Payment, Sale, SaleRefund
from apps.sales.reports import day_register
from common.testing import bearer

from ..services import kpis, payment_methods


class PaymentMethodsTests(TestCase):
    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.north = Location.objects.create(salon=self.salon, name="Nord", is_default=True)
        self.centre = Location.objects.create(salon=self.salon, name="Centro")
        owner = User.objects.create_user(email="sole@theparlour.it", password="x" * 10)
        Membership.objects.create(user=owner, salon=self.salon, is_owner=True)
        self.owner = bearer(owner, self.salon)
        desk = User.objects.create_user(email="desk@theparlour.it", password="x" * 10)
        role = Role.objects.create(salon=self.salon, name="Banco prova", scopes=["sales", "agenda"])
        Membership.objects.create(user=desk, salon=self.salon, role=role)
        self.desk = bearer(desk, self.salon)
        self.today = timezone.localdate()

    def _sale(self, payments, *, location=None, at=None):
        total = sum((Decimal(a) for _, a in payments), Decimal("0"))
        sale = Sale.objects.create(salon=self.salon, kind="pos", total=total, location=location)
        if at is not None:
            Sale.objects.filter(pk=sale.pk).update(created_at=at)
        for method, amount in payments:
            Payment.objects.create(sale=sale, method=method, amount=Decimal(amount), created_at=at or timezone.now())
        return sale

    def _day(self, **kw):
        return payment_methods(self.salon, "month", date_from=self.today, date_to=self.today, **kw)

    def _rows(self, data):
        return {r["method"]: (r["payments"], r["adjustments"], r["refunds"], r["net"]) for r in data["methods"]}

    def test_without_data_everything_is_zero(self):
        data = self._day()
        self.assertEqual(data["methods"], [])
        self.assertEqual((data["payments"], data["cash_in"], data["gift_card_redeemed"]), (0, 0, 0))

    def test_a_day_matches_the_register_method_by_method(self):
        self._sale([("cash", "60.00"), ("card", "40.00")], location=self.north)
        self._sale([("card", "100.00")], location=self.centre)
        self._sale([("gift_card", "25.00")], location=self.north)
        self._sale([("transfer", "30.00")])  # vendita di prima delle sedi
        record_cash_movement(self.salon, amount="-20.00", method="cash", reason="Spesa dal cassetto")
        old = self._sale([("card", "50.00")], location=self.north, at=timezone.now() - dt.timedelta(days=40))
        SaleRefund.objects.create(salon=self.salon, sale=old, location=self.north, key="k1",
                                  amount=Decimal("50.00"), method="card", reason="Rimborso ordine")

        data = self._day()
        self.assertEqual(self._rows(data), {
            "cash": (Decimal("60.00"), Decimal("-20.00"), Decimal("0.00"), Decimal("40.00")),
            "card": (Decimal("140.00"), Decimal("0.00"), Decimal("50.00"), Decimal("90.00")),
            "transfer": (Decimal("30.00"), Decimal("0.00"), Decimal("0.00"), Decimal("30.00")),
            "gift_card": (Decimal("25.00"), Decimal("0.00"), Decimal("0.00"), Decimal("25.00")),
        })
        self.assertEqual(data["gift_card_redeemed"], Decimal("25.00"))
        # Lo stesso «Incassato» della Cassa del giorno e dei KPI: le gift card non sono denaro nuovo.
        register = day_register(self.salon, self.today)
        self.assertEqual(data["cash_in"], Decimal("160.00"))
        self.assertEqual(data["cash_in"], register["cash_in"])
        self.assertEqual(data["cash_in"], kpis(self.salon, "month", date_from=self.today, date_to=self.today)["cash_in"])
        for row in data["methods"]:
            self.assertEqual(row["payments"], register["by_method"].get(row["method"], 0))

    def test_by_location_like_the_register_of_that_location(self):
        self._sale([("cash", "60.00")], location=self.north)
        self._sale([("card", "100.00")], location=self.centre)
        self._sale([("transfer", "30.00")])  # senza sede: in ogni sede, come in agenda
        north = self._day(location_ids=frozenset({self.north.id}))
        self.assertEqual(set(self._rows(north)), {"cash", "transfer"})
        self.assertEqual(north["cash_in"], Decimal("90.00"))
        self.assertEqual(north["cash_in"], day_register(self.salon, self.today, frozenset({self.north.id}))["cash_in"])
        centre = self._day(location_ids=frozenset({self.centre.id}))
        self.assertEqual(centre["cash_in"], Decimal("130.00"))

    def test_month_year_and_custom_range(self):
        self._sale([("cash", "10.00")])
        self._sale([("card", "20.00")], at=timezone.now() - dt.timedelta(days=400))
        month = payment_methods(self.salon, "month", self.today)
        self.assertEqual(month["cash_in"], Decimal("10.00"))
        year = payment_methods(self.salon, "year", self.today)
        self.assertEqual(year["cash_in"], Decimal("10.00"))
        wide = payment_methods(
            self.salon, "month", date_from=self.today - dt.timedelta(days=500), date_to=self.today,
        )
        self.assertEqual(self._rows(wide)["card"][0], Decimal("20.00"))
        self.assertEqual(wide["cash_in"], Decimal("30.00"))

    def test_endpoint_with_period_location_and_permission(self):
        self._sale([("cash", "60.00")], location=self.north)
        self._sale([("card", "100.00")], location=self.centre)
        url = "/api/insights/payment-methods"
        res = self.client.get(f"{url}?period=month", **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Decimal(res.json()["cash_in"]), Decimal("160.00"))
        res = self.client.get(f"{url}?date_from={self.today}&date_to={self.today}&location_id={self.north.id}",
                              **self.owner)
        self.assertEqual([r["method"] for r in res.json()["methods"]], ["cash"])
        self.assertEqual(self.client.get(url, **self.desk).status_code, 403)
        self.assertEqual(self.client.get(f"{url}?date_from=2026-02-30&date_to=2026-03-01", **self.owner).status_code, 400)
