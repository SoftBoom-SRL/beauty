"""Rimborso di una vendita in un giorno successivo (`refunds.refund_sale`): la vendita resta, il denaro esce oggi.

Rilievo 28: lo usa il negozio online per gli ordini rimborsati dopo il giorno
del pagamento (il flusso intero è in apps/shop/tests/test_orders.py).
"""

import datetime as dt
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone
from ninja.errors import HttpError

from apps.core.models import Location

from ..models import Payment, Sale, SaleRefund
from ..refunds import refund_sale, same_cash_day
from ..services import finalize_sale
from .base import PATCH_LOYALTY, HistoryTestBase


@patch(PATCH_LOYALTY)
class SaleRefundTests(HistoryTestBase):
    def setUp(self):
        super().setUp()
        self.north = Location.objects.create(salon=self.salon, name="Nord", is_default=True)
        self.centre = Location.objects.create(salon=self.salon, name="Centro")

    def _sale(self, amount="30.00", *, location=None, days_ago=5):
        sale = finalize_sale(
            self.salon, kind=Sale.Kind.POS, client=self.client_obj, location=location,
            blocks=[{"operator_id": None, "lines": [self._line(self.piega, amount)]}],
            payments=[{"method": "card", "amount": Decimal(amount)}],
        )
        then = timezone.now() - dt.timedelta(days=days_ago)
        Sale.objects.filter(pk=sale.pk).update(created_at=then)
        Payment.objects.filter(sale=sale).update(created_at=then)
        sale.refresh_from_db()
        return sale

    def _register(self, **params):
        query = "&".join(f"{k}={v}" for k, v in params.items())
        res = self.client.get(f"/api/sales/register?{query}", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_same_cash_day(self, _loyalty):
        sale = self._sale(days_ago=0)
        self.assertTrue(same_cash_day(sale))
        self.assertFalse(same_cash_day(self._sale(days_ago=2)))

    def test_refund_is_written_once_per_key(self, _loyalty):
        sale = self._sale()
        first = refund_sale(self.salon, sale.id, amount=Decimal("30.00"), method="card", key="k1", reason="Rimborso")
        again = refund_sale(self.salon, sale.id, amount=Decimal("30.00"), method="card", key="k1", reason="Rimborso")
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(SaleRefund.objects.count(), 1)
        self.assertTrue(Sale.objects.filter(pk=sale.pk).exists())

    def test_refund_cannot_exceed_what_the_sale_cashed(self, _loyalty):
        sale = self._sale()
        with self.assertRaises(HttpError) as err:
            refund_sale(self.salon, sale.id, amount=Decimal("30.01"), method="card", key="k1", reason="")
        self.assertEqual(err.exception.status_code, 422)
        with self.assertRaises(HttpError):
            refund_sale(self.salon, sale.id, amount=Decimal("0"), method="card", key="k2", reason="")
        self.assertFalse(SaleRefund.objects.exists())

    def test_the_register_of_a_location_counts_its_refunds(self, _loyalty):
        """Il rimborso porta la sede della vendita: la cassa di Nord lo conta, quella del Centro no."""
        sale = self._sale(location=self.north)
        refund_sale(self.salon, sale.id, amount=Decimal("30.00"), method="card", key="k1", reason="Reso")
        north = self._register(location_id=self.north.id)
        self.assertEqual(Decimal(north["sale_refunded"]), Decimal("30.00"))
        self.assertEqual(Decimal(north["cash_in"]), Decimal("-30.00"))
        centre = self._register(location_id=self.centre.id)
        self.assertEqual(Decimal(centre["sale_refunded"]), Decimal("0.00"))
        self.assertEqual(centre["refunds"], [])
        self.assertEqual(Decimal(centre["cash_in"]), Decimal("0.00"))

    def test_without_refunds_the_register_is_as_before(self, _loyalty):
        self._sale(days_ago=0)
        reg = self._register()
        self.assertEqual(Decimal(reg["sale_refunded"]), Decimal("0.00"))
        self.assertEqual(reg["sale_refunds_by_method"], {})
        self.assertEqual(reg["refunds"], [])
        self.assertEqual(Decimal(reg["cash_in"]), Decimal("30.00"))

    def test_the_sale_detail_tells_the_refund(self, _loyalty):
        """L'ordine pagato il 3 e rimborsato il 13: nel dettaglio dello Storico la
        vendita del 3 sembrava ancora pagata e basta, e diceva «si annulla dal
        Negozio online» per un ordine già rimborsato."""
        sale = self._sale(location=self.north)
        refund_sale(self.salon, sale.id, amount=Decimal("30.00"), method="card", key="k1", reason="Ordine annullato")
        res = self.client.get(f"/api/sales/{sale.id}", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        detail = res.json()
        self.assertEqual(
            [(r["sale_id"], r["amount"], r["method"], r["reason"]) for r in detail["refunds"]],
            [(sale.id, "30.00", "card", "Ordine annullato")],
        )
        self.assertIn("rimborsata", detail["void_blocker"])
        day = timezone.localdate().strftime("%d/%m/%Y")
        self.assertIn(day, detail["void_blocker"])

    def test_a_sale_without_refunds_has_none(self, _loyalty):
        sale = self._sale(days_ago=0)
        detail = self.client.get(f"/api/sales/{sale.id}", **self.auth).json()
        self.assertEqual(detail["refunds"], [])
        self.assertEqual(detail["void_blocker"], "")
