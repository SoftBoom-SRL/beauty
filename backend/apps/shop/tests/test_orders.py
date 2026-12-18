"""Ordini dalla dashboard: stati in avanti, annullo di un non pagato, rimborso (titolare) con merce a magazzino."""

from decimal import Decimal
from unittest.mock import patch

from apps.core.models import ActivityLog, OutboxEvent
from apps.inventory.models import StockMovement
from apps.sales.models import Sale
from common.testing import postgres_row_locks

from ..models import ShopOrder
from .base import PATCH_EXPIRE, PATCH_REFUND, ShopTestBase, post_json


class StaffOrderTests(ShopTestBase):
    def setUp(self):
        super().setUp()
        self.open_shop(shipping_enabled=True, shipping_cost=Decimal("5.00"))
        self.l_shampoo = self.list_product(self.shampoo)
        self.order = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 2}])

    def pay(self, order=None):
        order = order or self.order
        self.assertEqual(self.session_completed(order).status_code, 200)
        return ShopOrder.objects.get(pk=order.pk)

    def status(self, status, auth=None, **body):
        return post_json(self.client, f"/api/shop/orders/{self.order.id}/status", {"status": status, **body},
                         **(auth or self.cashier_auth))

    def cancel(self, auth=None, order=None):
        return self.client.post(f"/api/shop/orders/{(order or self.order).id}/cancel", **(auth or self.owner_auth))

    def test_list_and_filters(self):
        res = self.client.get("/api/shop/orders?status=pending", **self.cashier_auth)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["count"], 1)
        self.assertEqual(res.json()["items"][0]["client_name"], "Sofia Ricci")
        self.pay()
        data = self.client.get("/api/shop/orders?status=open", **self.cashier_auth).json()
        self.assertEqual((data["count"], data["open_count"]), (1, 1))
        self.assertEqual(self.client.get("/api/shop/orders?q=00001", **self.cashier_auth).json()["count"], 1)
        self.assertEqual(self.client.get("/api/shop/orders?q=Anna", **self.cashier_auth).json()["count"], 0)
        self.assertEqual(self.client.get("/api/shop/orders?status=boh", **self.cashier_auth).status_code, 400)
        self.assertEqual(self.client.get("/api/shop/orders", **self.stylist_auth).status_code, 403)

    def test_pickup_ready_then_collected(self):
        self.pay()
        res = self.status("ready")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["status"], "ready")
        event = OutboxEvent.objects.get(event_type="shop.order_ready")
        self.assertEqual(event.payload["fulfilment"], "pickup")
        self.assertEqual(event.payload["pickup_address"], "Via Roma 1, Firenze")
        # «spedito» non vale per un ritiro
        self.assertEqual(self.status("shipped").status_code, 400)
        res = self.status("completed")
        self.assertEqual(res.json()["status"], "completed")
        self.assertIsNotNone(res.json()["completed_at"])
        # all'indietro no
        self.assertEqual(self.status("ready").status_code, 400)

    def test_shipping_with_tracking(self):
        order = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}], fulfilment="shipping",
                                 shipping={"name": "S", "address": "Via Po 3", "zip": "10100", "city": "Torino"})
        self.pay(order)
        res = post_json(self.client, f"/api/shop/orders/{order.id}/status",
                        {"status": "shipped", "tracking": "BRT 12345"}, **self.cashier_auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["tracking"], "BRT 12345")
        self.assertEqual(OutboxEvent.objects.get(event_type="shop.order_shipped").payload["tracking"], "BRT 12345")

    def test_unpaid_order_cannot_advance(self):
        self.assertEqual(self.status("ready").status_code, 400)

    def test_cancel_unpaid_closes_stripe_link(self):
        with patch(PATCH_EXPIRE, return_value=True) as expire:
            res = self.cancel(auth=self.cashier_auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["status"], "cancelled")
        expire.assert_called_once()
        self.assertTrue(ActivityLog.objects.filter(type="shop.order_cancelled").exists())
        self.assertEqual(self.cancel().status_code, 400)  # già annullato

    def test_refund_is_owner_only(self):
        self.pay()
        with patch(PATCH_REFUND) as refund:
            res = self.cancel(auth=self.cashier_auth)
        self.assertEqual(res.status_code, 403)
        refund.assert_not_called()
        self.assertEqual(ShopOrder.objects.get(pk=self.order.pk).status, ShopOrder.Status.PAID)

    def test_refund_restocks_and_voids_sale(self):
        order = self.pay()
        sale_id = order.sale_id
        self.assertEqual(self.stock(self.shampoo), Decimal("3"))
        with patch(PATCH_REFUND, return_value={"id": "re_9", "status": "succeeded"}) as refund:
            res = self.cancel()
        self.assertEqual(res.status_code, 200, res.content)
        refund.assert_called_once()
        data = res.json()
        self.assertEqual(data["status"], "refunded")
        self.assertIsNone(data["sale_id"])
        # Merce di nuovo a magazzino, vendita annullata come dalla cassa (traccia nel registro).
        self.assertEqual(self.stock(self.shampoo), Decimal("5"))
        self.assertTrue(StockMovement.objects.filter(
            kind=StockMovement.Kind.ADJUSTMENT, reason=f"Annullamento vendita #{sale_id}",
        ).exists())
        self.assertFalse(Sale.objects.filter(pk=sale_id).exists())
        self.assertTrue(ActivityLog.objects.filter(type="sale.voided", payload__sale_id=sale_id).exists())
        self.assertTrue(OutboxEvent.objects.filter(event_type="shop.order_refunded").exists())
        # un secondo «Annulla» non rimborsa di nuovo
        with patch(PATCH_REFUND) as again:
            self.assertEqual(self.cancel().status_code, 400)
        again.assert_not_called()

    def test_status_cancel_and_refund_on_postgresql(self):
        """Lo stesso lock dell'ordine (cliente e sede in LEFT OUTER JOIN) faceva rispondere 500 a
        «pronto», «ritirato», all'annullo e al rimborso, dopo che Stripe aveva già restituito i soldi."""
        order = self.pay()
        # Dopo il pagamento: un ordine nuovo della stessa cliente chiude quelli ancora da pagare.
        unpaid = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}])
        with postgres_row_locks():
            self.assertEqual(self.status("ready").status_code, 200)
            with patch(PATCH_EXPIRE, return_value=True):
                self.assertEqual(self.cancel(order=unpaid).status_code, 200)
            with patch(PATCH_REFUND, return_value={"id": "re_9", "status": "succeeded"}):
                res = self.cancel()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["status"], "refunded")
        self.assertFalse(Sale.objects.filter(pk=order.sale_id).exists())
        self.assertEqual(ShopOrder.objects.get(pk=unpaid.pk).status, ShopOrder.Status.CANCELLED)

    def test_refund_is_recorded_even_if_the_sale_void_breaks_on_the_database(self):
        """Stripe ha già restituito i soldi: un errore del database nell'annullo della vendita non
        deve lasciare l'ordine «pagato» (ogni nuovo tentativo si fermava sullo stesso 500)."""
        from django.db import DatabaseError

        order = self.pay()
        with (
            patch(PATCH_REFUND, return_value={"id": "re_9", "status": "succeeded"}),
            patch("apps.sales.voiding.void_sale", side_effect=DatabaseError("boom")) as void,
            self.assertLogs("apps.shop.orders", level="ERROR"),
        ):
            res = self.cancel()
        void.assert_called_once()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["status"], "refunded")
        self.assertTrue(Sale.objects.filter(pk=order.sale_id).exists())  # da sistemare a mano dalla cassa
        self.assertTrue(ActivityLog.objects.filter(type="shop.order_refund_unvoided").exists())

    def test_refund_failure_changes_nothing(self):
        order = self.pay()
        with patch(PATCH_REFUND, return_value=None):
            res = self.cancel()
        self.assertEqual(res.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.status, ShopOrder.Status.PAID)
        self.assertTrue(Sale.objects.filter(pk=order.sale_id).exists())
        self.assertEqual(self.stock(self.shampoo), Decimal("3"))

    def test_other_salon_order_is_404(self):
        from apps.accounts.models import Membership, User
        from apps.core.models import Salon
        from common.testing import bearer

        other = Salon.objects.create(name="Altro", slug="altro")
        boss = User.objects.create_user(email="boss@altro.it", password="x" * 10)
        Membership.objects.create(user=boss, salon=other, is_owner=True)
        auth = bearer(boss, other)
        self.assertEqual(self.client.get(f"/api/shop/orders/{self.order.id}", **auth).status_code, 404)
        self.assertEqual(self.cancel(auth=auth).status_code, 404)
