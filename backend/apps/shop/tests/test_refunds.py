"""Rimborsi degli ordini online che racconta Stripe: dalla sua dashboard, in ritardo, in parte, non riusciti.

02-01 e 02-02 della revisione del 22/12/2026. Il rimborso chiesto dal Negozio
online, con la vendita e la merce, è in test_orders.py.
"""

import datetime as dt
from decimal import Decimal
from unittest.mock import patch

import stripe
from django.utils import timezone

from apps.core.models import ActivityLog, OutboxEvent
from apps.sales.models import Payment, Sale, SaleRefund
from common.testing import postgres_row_locks

from ..models import ShopOrder
from .base import PATCH_REFUND, FakeStripeHTTP, ShopTestBase

ALREADY = ({"error": {"type": "invalid_request_error", "code": "charge_already_refunded", "message": "x"}}, 400)
NO_FUNDS = ({"error": {"type": "invalid_request_error", "code": "balance_insufficient", "message": "x"}}, 400)


class RefundTestBase(ShopTestBase):
    """Ordine da € 37,00 (due shampoo) pagato oggi: vendita in cassa, cinque pezzi meno due."""

    def setUp(self):
        super().setUp()
        self.open_shop()
        self.listing = self.list_product(self.shampoo)
        self.order = self.place_order([{"listing_id": self.listing.id, "qty": 2}])
        self.assertEqual(self.session_completed(self.order).status_code, 200)
        self.order.refresh_from_db()
        self.sale_id = self.order.sale_id
        self.assertEqual(self.stock(self.shampoo), Decimal("3"))
        self.events = 0

    def paid_days_ago(self, days):
        then = timezone.now() - dt.timedelta(days=days)
        Sale.objects.filter(pk=self.sale_id).update(created_at=then)
        Payment.objects.filter(sale_id=self.sale_id).update(created_at=then)

    def event(self, event_type, obj, **extra):
        self.events += 1
        res = self.post_event(event_type, obj, event_id=f"evt_r{self.events}", **extra)
        self.assertEqual(res.status_code, 200, res.content)
        self.order.refresh_from_db()

    def refund(self, event_type="refund.updated", *, refund_id="re_1", cents=3700, status="succeeded", **extra):
        """Un evento con il Refund: come nella realtà, non dice di quale ordine è."""
        self.event(event_type, {
            "id": refund_id, "object": "refund", "amount": cents, "status": status,
            "payment_intent": "pi_shop_1", "metadata": {},
        }, **extra)

    def charge(self, cents=3700):
        """`charge.refunded`: la Charge ha i metadata del pagamento e solo il totale restituito."""
        self.event("charge.refunded", {
            "id": "ch_1", "object": "charge", "payment_intent": "pi_shop_1", "amount": 3700,
            "amount_refunded": cents, "refunded": cents >= 3700, "metadata": self.metadata(self.order),
        })

    def cancel(self):
        return self.client.post(f"/api/shop/orders/{self.order.id}/cancel", **self.owner_auth)

    def out(self):
        return self.client.get(f"/api/shop/orders/{self.order.id}", **self.owner_auth).json()

    def cash_in(self):
        return Decimal(self.client.get("/api/sales/today-summary", **self.owner_auth).json()["cash_in"])

    def logs(self, log_type):
        return ActivityLog.objects.filter(type=log_type)


class RefundedOnStripeTests(RefundTestBase):
    """Il titolare rimborsa dalla dashboard di Stripe: è la strada che suggerisce Beauty stesso."""

    def test_the_order_follows_a_refund_made_on_stripe(self):
        self.assertEqual(self.cash_in(), Decimal("37.00"))
        with postgres_row_locks():
            self.refund("refund.created")
        self.assertEqual(self.order.status, ShopOrder.Status.REFUNDED)
        self.assertEqual((self.order.refund_id, self.order.refund_status), ("re_1", "succeeded"))
        self.assertEqual(self.order.cancel_reason, "stripe")
        # Come il rimborso chiesto da Beauty: vendita annullata, merce a magazzino, evento alla cliente.
        self.assertFalse(Sale.objects.filter(pk=self.sale_id).exists())
        self.assertEqual(self.cash_in(), Decimal("0.00"))
        self.assertEqual(self.stock(self.shampoo), Decimal("5"))
        # Gli altri eventi dello stesso rimborso non rifanno niente.
        self.charge()
        self.refund()
        self.assertEqual(self.logs("shop.order_refunded").count(), 1)
        self.assertEqual(OutboxEvent.objects.filter(event_type="shop.order_refunded").count(), 1)
        self.assertEqual(self.stock(self.shampoo), Decimal("5"))
        self.assertEqual(Decimal(self.out()["refunded_amount"]), Decimal("37.00"))

    def test_the_total_alone_is_enough(self):
        """`charge.refunded` può arrivare per primo, e non porta l'id del rimborso."""
        self.charge()
        self.assertEqual(self.order.status, ShopOrder.Status.REFUNDED)
        self.refund("refund.created")
        self.assertEqual(self.order.refund_id, "re_1")
        self.assertEqual(self.logs("shop.order_refunded").count(), 1)

    def test_on_a_later_day_the_money_leaves_today(self):
        self.paid_days_ago(10)
        self.refund("refund.created")
        self.assertEqual(self.order.status, ShopOrder.Status.REFUNDED)
        self.assertEqual(self.order.sale_id, self.sale_id)
        self.assertEqual(SaleRefund.objects.get().amount, Decimal("37.00"))
        self.assertEqual(self.cash_in(), Decimal("-37.00"))
        self.assertEqual(self.stock(self.shampoo), Decimal("5"))

    def test_an_event_of_another_account_is_ignored(self):
        with self.assertLogs("youty.shop", level="WARNING"):
            self.refund("refund.created", account="acct_altro")
        self.assertEqual(self.order.status, ShopOrder.Status.PAID)

    def test_cancel_and_refund_when_stripe_already_did_it(self):
        """L'evento si è perso: «Annulla e rimborsa» rispondeva 400 per sempre, l'ordine restava pagato."""
        self.restore_stripe_http()
        stripe.default_http_client = FakeStripeHTTP([("POST", "/v1/refunds", ALREADY)])
        res = self.cancel()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["status"], "refunded")
        self.assertFalse(Sale.objects.filter(pk=self.sale_id).exists())

    def test_refund_by_hand_after_a_failed_automatic_one(self):
        """L'ordine esaurito e non rimborsato restava «da rimborsare» anche dopo il rimborso su Stripe."""
        from apps.inventory.services import apply_movement

        order = self.place_order([{"listing_id": self.listing.id, "qty": 1}])
        apply_movement(self.shampoo, "adjustment", -3, reason="Venduti al banco")
        with patch(PATCH_REFUND, return_value=None) as refund:
            self.session_completed(order, intent="pi_shop_2")
        refund.assert_called_once()
        self.order = ShopOrder.objects.get(pk=order.pk)
        self.assertTrue(self.out()["refund_due"])
        self.event("refund.created", {
            "id": "re_7", "object": "refund", "amount": 1850, "status": "succeeded", "payment_intent": "pi_shop_2",
        })
        self.assertEqual((self.order.status, self.order.cancel_reason), ("refunded", "out_of_stock"))
        self.assertFalse(self.out()["refund_due"])

    def test_the_event_before_the_answer_does_not_hide_who_did_it(self):
        """Stripe manda l'evento mentre «Annulla e rimborsa» aspetta ancora la risposta."""
        def refund_with_event(order):
            self.refund("refund.created")
            return {"id": "re_1", "amount": 3700, "status": "succeeded"}

        with patch(PATCH_REFUND, side_effect=refund_with_event) as refund:
            res = self.cancel()
        refund.assert_called_once()
        self.assertEqual((res.status_code, res.json()["cancel_reason"]), (200, "staff"))
        self.assertEqual(self.logs("shop.order_refunded").get().actor, self.owner)


class FailedRefundTests(RefundTestBase):
    """Un rimborso «in corso» che Stripe poi non riesce a fare: i soldi sono ancora al salone."""

    def refund_from_beauty(self, **refund):
        with patch(PATCH_REFUND, return_value={"id": "re_1", "amount": 3700, "status": "pending", **refund}) as call:
            res = self.cancel()
        call.assert_called_once()
        self.order.refresh_from_db()
        return res

    def test_the_order_is_to_be_refunded_again(self):
        self.assertEqual(self.refund_from_beauty().json()["status"], "refunded")
        with postgres_row_locks():
            self.refund("refund.failed", status="failed")
        self.assertEqual((self.order.status, self.order.refund_status), ("cancelled", "failed"))
        data = self.out()
        self.assertTrue(data["refund_due"])
        self.assertEqual(Decimal(data["refunded_amount"]), Decimal("0.00"))
        self.assertIn("rimborsa di nuovo", self.logs("shop.order_refund_failed").get().summary)
        # Gli eventi ripetuti o vecchi non cambiano niente.
        self.refund("refund.failed", status="failed")
        self.refund("refund.created", status="pending")
        self.refund("refund.updated", status="succeeded")
        self.assertEqual(self.order.status, "cancelled")
        self.assertEqual(self.logs("shop.order_refund_failed").count(), 1)
        # Il titolare lo rimborsa di nuovo: merce e vendita sono già a posto.
        res = self.refund_from_beauty(id="re_2", status="succeeded")
        self.assertEqual((res.status_code, res.json()["status"]), (200, "refunded"))
        self.assertEqual(self.stock(self.shampoo), Decimal("5"))
        # Il fallimento del primo tentativo, rimandato, non tocca il secondo.
        self.refund("refund.failed", status="failed")
        self.assertEqual(self.order.status, "refunded")

    def test_on_a_later_day_the_cash_is_not_touched_twice(self):
        self.paid_days_ago(3)
        self.refund_from_beauty()
        self.refund("refund.failed", status="failed")
        self.assertTrue(self.out()["refund_due"])
        self.refund_from_beauty(id="re_2", status="succeeded")
        self.assertEqual(self.order.status, "refunded")
        self.assertEqual(SaleRefund.objects.get().amount, Decimal("37.00"))
        self.assertEqual(self.stock(self.shampoo), Decimal("5"))

    def test_an_order_refunded_before_the_ledger_reopens_too(self):
        """Gli ordini rimborsati prima di questa versione, riempiti dalla migrazione."""
        import importlib

        from django.apps import apps

        ShopOrder.objects.filter(pk=self.order.pk).update(
            status="refunded", refund_id="re_1", refund_status="pending", stripe_refunds={},
        )
        importlib.import_module("apps.shop.migrations.0002_rimborsi_stripe").forwards(apps, None)
        self.order.refresh_from_db()
        self.assertEqual(self.order.stripe_refunds, {"re_1": {"amount_cents": 3700, "status": "pending"}})
        self.refund("refund.failed", refund_id="re_0", status="failed")  # un tentativo di prima
        self.assertEqual(self.order.status, "refunded")
        self.refund("refund.failed", status="failed")
        self.assertEqual(self.order.status, "cancelled")

    def test_a_new_attempt_after_a_refusal_uses_a_new_key(self):
        """02-15: con la stessa chiave Stripe ripete l'errore di prima per 24 ore, anche a saldo ricaricato."""
        self.restore_stripe_http()
        answers = [NO_FUNDS, {"id": "re_2", "object": "refund", "amount": 3700, "status": "succeeded"}]
        http = stripe.default_http_client = FakeStripeHTTP([("POST", "/v1/refunds", lambda url, data: answers.pop(0))])
        self.assertEqual(self.cancel().status_code, 400)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "paid")
        self.assertTrue(Sale.objects.filter(pk=self.sale_id).exists())
        res = self.cancel()
        self.assertEqual((res.status_code, res.json()["status"]), (200, "refunded"))
        first, second = [c["headers"]["Idempotency-Key"] for c in http.calls_to("/v1/refunds")]
        self.assertEqual(first, f"shop-refund-{self.salon.id}-{self.order.id}")
        self.assertEqual(second, f"{first}-1")

    def test_no_answer_keeps_the_key(self):
        """Un errore di rete non dice se il rimborso è partito: la stessa chiave ridà quello di prima."""
        self.restore_stripe_http()
        http = stripe.default_http_client = FakeStripeHTTP([])

        def broken(*args, **kwargs):
            raise stripe.APIConnectionError("timeout")

        for _ in range(2):
            with patch.object(http, "request", side_effect=broken) as request:
                self.assertEqual(self.cancel().status_code, 400)
            request.assert_called()
            self.assertEqual(
                request.call_args.args[2]["Idempotency-Key"], f"shop-refund-{self.salon.id}-{self.order.id}",
            )


class PartialRefundTests(RefundTestBase):
    """Solo dalla dashboard di Stripe: Beauty rimborsa sempre tutto."""

    def test_the_part_leaves_the_cash_and_the_order_stays(self):
        self.refund("refund.created", cents=1000, status="pending")
        self.assertEqual(self.cash_in(), Decimal("37.00"))  # non è ancora tornata
        self.refund("refund.updated", cents=1000)
        self.charge(1000)
        self.assertEqual(self.order.status, ShopOrder.Status.PAID)
        self.assertEqual(self.cash_in(), Decimal("27.00"))
        self.assertEqual(Decimal(self.out()["refunded_amount"]), Decimal("10.00"))
        self.assertEqual(self.stock(self.shampoo), Decimal("3"))
        log = self.logs("shop.order_partially_refunded").get()
        self.assertIn("€ 10.00 su € 37.00", log.summary)
        self.assertEqual(log.location, self.location)
        # La vendita non è «già rimborsata»: il resto si rimborsa dal Negozio online.
        sale = self.client.get(f"/api/sales/{self.sale_id}", **self.owner_auth).json()
        self.assertIn("Negozio online", sale["void_blocker"])
        # Il titolare restituisce il resto, lo stesso giorno: in cassa non resta niente.
        with patch(PATCH_REFUND, return_value={"id": "re_2", "amount": 2700, "status": "succeeded"}) as refund:
            res = self.cancel()
        refund.assert_called_once()
        self.assertEqual(res.json()["status"], "refunded")
        self.assertEqual(self.cash_in(), Decimal("0.00"))
        self.assertFalse(SaleRefund.objects.exists())
        self.assertEqual(self.stock(self.shampoo), Decimal("5"))

    def test_the_total_before_the_refund_counts_once(self):
        self.charge(1000)
        self.refund("refund.created", cents=1000)
        self.assertEqual(self.cash_in(), Decimal("27.00"))
        self.assertEqual(SaleRefund.objects.count(), 1)
        self.assertEqual(self.logs("shop.order_partially_refunded").count(), 1)

    def test_two_parts_that_make_the_whole(self):
        self.paid_days_ago(3)
        self.refund("refund.created", cents=1000)
        self.assertEqual(self.order.status, ShopOrder.Status.PAID)
        self.refund("refund.created", refund_id="re_2", cents=2700)
        self.assertEqual(self.order.status, ShopOrder.Status.REFUNDED)
        self.assertEqual(sorted(SaleRefund.objects.values_list("amount", flat=True)), [Decimal("10.00"), Decimal("27.00")])
        self.assertEqual(self.cash_in(), Decimal("-37.00"))
        sale = self.client.get(f"/api/sales/{self.sale_id}", **self.owner_auth).json()
        self.assertIn("Già rimborsata", sale["void_blocker"])

    def test_the_rest_after_a_part_nobody_told_us_about(self):
        """L'evento della parte si è perso: il rimborso del resto chiude comunque l'ordine."""
        with patch(PATCH_REFUND, return_value={"id": "re_2", "amount": 2700, "status": "succeeded"}) as refund:
            res = self.cancel()
        refund.assert_called_once()
        self.assertEqual(res.json()["status"], "refunded")
        self.refund("refund.updated", refund_id="re_2", cents=2700)
        self.assertEqual(self.order.status, "refunded")

    def test_a_part_that_fails_goes_back_in_the_cash(self):
        self.refund("refund.created", cents=1000)
        self.assertEqual(self.cash_in(), Decimal("27.00"))
        self.refund("refund.failed", cents=1000, status="failed")
        self.assertEqual(self.cash_in(), Decimal("37.00"))
        self.assertEqual(Decimal(self.out()["refunded_amount"]), Decimal("0.00"))
        self.assertIn("non riuscito", self.logs("shop.order_partially_refunded").first().summary)

    def test_a_part_of_an_order_still_to_refund_is_only_written_down(self):
        """La vendita è già annullata: dalla cassa non c'è più niente da togliere."""
        self.paid_days_ago(3)
        with patch(PATCH_REFUND, return_value={"id": "re_1", "amount": 3700, "status": "pending"}) as refund:
            self.cancel()
        refund.assert_called_once()
        self.refund("refund.failed", status="failed")
        self.refund("refund.created", refund_id="re_2", cents=1000)
        self.assertTrue(self.out()["refund_due"])
        self.assertEqual(self.logs("shop.order_partially_refunded").count(), 1)
        self.assertEqual(self.cash_in(), Decimal("-37.00"))
        self.refund("refund.created", refund_id="re_3", cents=2700)
        self.assertEqual(self.order.status, "refunded")
        self.assertEqual(self.cash_in(), Decimal("-37.00"))
