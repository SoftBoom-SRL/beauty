"""Webhook Stripe degli ordini: pagato una volta sola, vendita e scarico, esaurito → rimborso, scaduto → niente."""

from decimal import Decimal
from unittest.mock import patch

import stripe

from apps.core.models import ActivityLog, OutboxEvent
from apps.inventory.models import StockMovement
from apps.marketing.models import LoyaltyAccount, LoyaltyProgram
from apps.sales.models import Payment, Sale, SaleLine
from common.testing import postgres_row_locks

from ..models import ShopOrder
from .base import PATCH_EXPIRE, PATCH_REFUND, FakeStripeHTTP, ShopTestBase


class ShopPaymentTests(ShopTestBase):
    def setUp(self):
        super().setUp()
        self.open_shop(shipping_enabled=True, shipping_cost=Decimal("6.90"))
        self.l_shampoo = self.list_product(self.shampoo)
        self.l_mask = self.list_product(self.mask)
        self.order = self.place_order(
            [{"listing_id": self.l_shampoo.id, "qty": 2}, {"listing_id": self.l_mask.id, "qty": 1}],
            fulfilment="shipping", shipping={"name": "Sofia", "address": "Via Po 3", "zip": "10100", "city": "Torino"},
        )

    def test_paid_records_sale_stock_and_event(self):
        res = self.session_completed(self.order)
        self.assertEqual(res.status_code, 200, res.content)
        order = ShopOrder.objects.get(pk=self.order.pk)
        self.assertEqual(order.status, ShopOrder.Status.PAID)
        self.assertEqual(order.stripe_payment_intent_id, "pi_shop_1")
        self.assertIsNotNone(order.paid_at)
        sale = order.sale
        # Vendita al banco pagata con carta, della cliente, nella sede del ritiro.
        self.assertEqual(sale.kind, Sale.Kind.POS)
        self.assertEqual(sale.client, self.client_obj)
        self.assertEqual(sale.location, self.location)
        self.assertEqual(sale.total, Decimal("67.90"))  # 37.00 + 24.00 + 6.90
        self.assertEqual(list(sale.payments.values_list("method", "amount")), [(Payment.Method.CARD, Decimal("67.90"))])
        products = sale.lines.filter(line_type=SaleLine.LineType.PRODUCT).order_by("id")
        self.assertEqual([(line.product_id, line.qty, line.amount) for line in products], [
            (self.shampoo.id, 2, Decimal("37.00")), (self.mask.id, 1, Decimal("24.00")),
        ])
        shipping = sale.lines.get(line_type=SaleLine.LineType.SERVICE)
        self.assertIsNone(shipping.service_id)
        self.assertEqual(shipping.amount, Decimal("6.90"))
        # Scarico di magazzino con il movimento della vendita.
        self.assertEqual(self.stock(self.shampoo), Decimal("3"))
        self.assertEqual(self.stock(self.mask), Decimal("1"))
        self.assertEqual(StockMovement.objects.filter(sale=sale, kind=StockMovement.Kind.SALE).count(), 2)
        # Yourang/CRM e feed live.
        event = OutboxEvent.objects.get(event_type="shop.order_paid")
        self.assertEqual(event.payload["order_id"], order.id)
        self.assertEqual(event.payload["total"], "67.90")
        self.assertEqual(event.payload["phone"], "+393331112222")
        self.assertEqual(len(event.payload["items"]), 2)
        self.assertEqual(event.coalesce_key, f"shop_order:{order.id}")
        self.assertTrue(ActivityLog.objects.filter(salon=self.salon, type="shop.order_paid").exists())
        # La vendita si riconosce come online nel dettaglio della cassa, e dalla cassa non si annulla.
        detail = self.client.get(f"/api/sales/{sale.id}", **self.owner_auth).json()
        self.assertEqual(detail["online_order"], {"id": order.id, "code": order.code, "status": "paid"})
        self.assertIn("negozio online", detail["void_blocker"])
        res = self.client.post(f"/api/sales/{sale.id}/void", **self.owner_auth)
        self.assertEqual(res.status_code, 422)
        self.assertTrue(Sale.objects.filter(pk=sale.pk).exists())

    def test_paid_expired_and_sold_out_on_postgresql(self):
        """Cliente e sede dell'ordine possono mancare (LEFT OUTER JOIN): con FOR UPDATE su tutta la
        query PostgreSQL rifiutava ogni evento Stripe del negozio, e l'ordine pagato restava in attesa."""
        from apps.inventory.services import apply_movement

        with postgres_row_locks():
            self.assertEqual(self.session_completed(self.order).status_code, 200)
        self.assertEqual(ShopOrder.objects.get(pk=self.order.pk).status, ShopOrder.Status.PAID)

        expiring = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}])
        obj = {"id": expiring.stripe_session_id, "object": "checkout.session", "metadata": self.metadata(expiring)}
        with postgres_row_locks():
            self.assertEqual(self.post_event("checkout.session.expired", obj).status_code, 200)
        self.assertEqual(ShopOrder.objects.get(pk=expiring.pk).status, ShopOrder.Status.CANCELLED)

        sold_out = self.place_order([{"listing_id": self.l_mask.id, "qty": 1}])
        apply_movement(self.mask, "adjustment", -1, reason="Venduta al banco")
        with postgres_row_locks(), patch(PATCH_REFUND, return_value={"id": "re_1", "status": "succeeded"}) as refund:
            self.assertEqual(self.session_completed(sold_out).status_code, 200)
        refund.assert_called_once()
        self.assertEqual(ShopOrder.objects.get(pk=sold_out.pk).status, ShopOrder.Status.REFUNDED)

    def test_webhook_is_idempotent(self):
        """Stripe manda la sessione completata e il PaymentIntent riuscito, e a volte li ripete."""
        self.assertEqual(self.session_completed(self.order).status_code, 200)
        self.assertEqual(self.intent_succeeded(self.order).status_code, 200)
        self.assertEqual(self.session_completed(self.order).status_code, 200)
        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual(StockMovement.objects.filter(kind=StockMovement.Kind.SALE).count(), 2)
        self.assertEqual(self.stock(self.shampoo), Decimal("3"))
        self.assertEqual(OutboxEvent.objects.filter(event_type="shop.order_paid").count(), 1)

    def test_payment_intent_alone_pays(self):
        self.assertEqual(self.intent_succeeded(self.order, intent="pi_only").status_code, 200)
        order = ShopOrder.objects.get(pk=self.order.pk)
        self.assertEqual(order.status, ShopOrder.Status.PAID)
        self.assertEqual(order.stripe_payment_intent_id, "pi_only")

    def test_loyalty_points_like_a_counter_sale(self):
        program = LoyaltyProgram.objects.create(
            salon=self.salon, name="Punti", active=True, enrollment=LoyaltyProgram.Enrollment.AUTO,
            earn_metric=LoyaltyProgram.EarnMetric.PER_EURO, earn_ratio=Decimal("1"), threshold=1000,
        )
        self.session_completed(self.order)
        account = LoyaltyAccount.objects.get(program=program, client=self.client_obj)
        self.assertEqual(account.points, 67)  # € 67,90 pagati

    def _stamps_program(self, metric):
        return LoyaltyProgram.objects.create(
            salon=self.salon, name="Timbri", type=LoyaltyProgram.Type.STAMPS, active=True,
            enrollment=LoyaltyProgram.Enrollment.AUTO, earn_metric=metric, threshold=10,
        )

    def test_shipping_is_not_a_service_for_stamps(self):
        """Rilievo 27: la spedizione è una riga «service» senza servizio. Con la tessera
        «per servizio» uno shampoo spedito dava un timbro, lo stesso ritirato nessuno."""
        program = self._stamps_program(LoyaltyProgram.EarnMetric.PER_SERVICE)
        self.session_completed(self.order)
        self.assertTrue(self.order.__class__.objects.get(pk=self.order.pk).sale.lines.filter(
            line_type=SaleLine.LineType.SERVICE, service__isnull=True).exists())
        account = LoyaltyAccount.objects.get(program=program, client=self.client_obj)
        self.assertEqual(account.points, 0)

    def test_online_order_is_not_a_visit_for_stamps(self):
        """Rilievo 27: l'ordine online non è una visita (come `_counter_visits` della scheda
        cliente): la tessera «per visita» non dà il timbro a un acquisto fatto da casa."""
        program = self._stamps_program(LoyaltyProgram.EarnMetric.PER_VISIT)
        self.session_completed(self.order)
        account = LoyaltyAccount.objects.get(program=program, client=self.client_obj)
        self.assertEqual(account.points, 0)

    def test_counter_sale_still_stamps_per_visit(self):
        """Senza negozio niente cambia: la vendita al banco di soli prodotti vale ancora una visita."""
        from apps.sales.services import finalize_sale

        program = self._stamps_program(LoyaltyProgram.EarnMetric.PER_VISIT)
        finalize_sale(
            self.salon, kind=Sale.Kind.POS, client=self.client_obj,
            blocks=[{"operator_id": None, "lines": [
                {"line_type": "product", "product_id": self.shampoo.id, "qty": 1, "unit_price": Decimal("18.50")},
            ]}],
            payments=[{"method": "cash", "amount": Decimal("18.50")}],
        )
        self.assertEqual(LoyaltyAccount.objects.get(program=program, client=self.client_obj).points, 1)

    def test_amount_mismatch_is_not_paid(self):
        res = self.session_completed(self.order, cents=100)
        self.assertEqual(res.status_code, 200)
        order = ShopOrder.objects.get(pk=self.order.pk)
        self.assertEqual(order.status, ShopOrder.Status.PENDING_PAYMENT)
        self.assertFalse(Sale.objects.exists())
        self.assertTrue(ActivityLog.objects.filter(type="shop.payment_mismatch").exists())

    def test_unpaid_async_session_waits(self):
        res = self.session_completed(self.order, payment_status="unpaid")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(ShopOrder.objects.get(pk=self.order.pk).status, ShopOrder.Status.PENDING_PAYMENT)

    def test_unknown_account_is_ignored(self):
        from common.money import to_cents

        obj = {"id": self.order.stripe_session_id, "payment_status": "paid", "payment_intent": "pi_x",
               "amount_total": to_cents(self.order.total), "metadata": self.metadata(self.order)}
        res = self.post_event("checkout.session.completed", obj, account="acct_intruso")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(ShopOrder.objects.get(pk=self.order.pk).status, ShopOrder.Status.PENDING_PAYMENT)
        self.assertFalse(Sale.objects.exists())

    def test_expired_link_cancels_without_sale_or_stock(self):
        obj = {"id": self.order.stripe_session_id, "object": "checkout.session", "metadata": self.metadata(self.order)}
        self.assertEqual(self.post_event("checkout.session.expired", obj).status_code, 200)
        order = ShopOrder.objects.get(pk=self.order.pk)
        self.assertEqual(order.status, ShopOrder.Status.CANCELLED)
        self.assertEqual(order.cancel_reason, "expired")
        self.assertFalse(Sale.objects.exists())
        self.assertFalse(StockMovement.objects.filter(kind=StockMovement.Kind.SALE).exists())
        self.assertEqual(self.stock(self.shampoo), Decimal("5"))

    def test_sold_out_meanwhile_refunds_automatically(self):
        """L'ultima maschera venduta al banco fra l'ordine e il pagamento: niente vendita, rimborso."""
        from apps.inventory.services import apply_movement

        apply_movement(self.mask, "adjustment", -2, reason="Venduta al banco")
        with patch(PATCH_REFUND, return_value={"id": "re_1", "status": "succeeded"}) as refund:
            res = self.session_completed(self.order)
        self.assertEqual(res.status_code, 200)
        refund.assert_called_once()
        order = ShopOrder.objects.get(pk=self.order.pk)
        self.assertEqual(order.status, ShopOrder.Status.REFUNDED)
        self.assertEqual(order.cancel_reason, "out_of_stock")
        self.assertEqual(order.refund_id, "re_1")
        self.assertIsNone(order.sale)
        self.assertFalse(Sale.objects.exists())
        self.assertEqual(self.stock(self.shampoo), Decimal("5"))  # niente scarico
        self.assertTrue(OutboxEvent.objects.filter(event_type="shop.order_refunded").exists())
        # il secondo evento dello stesso pagamento non rimborsa di nuovo
        with patch(PATCH_REFUND) as again:
            self.intent_succeeded(self.order)
        again.assert_not_called()

    def test_failed_auto_refund_stays_due(self):
        from apps.inventory.services import apply_movement

        apply_movement(self.mask, "adjustment", -2, reason="Venduta al banco")
        with patch(PATCH_REFUND, return_value=None) as refund:
            self.session_completed(self.order)
        refund.assert_called_once()
        order = ShopOrder.objects.get(pk=self.order.pk)
        self.assertEqual(order.status, ShopOrder.Status.CANCELLED)
        self.assertEqual(order.refund_status, "failed")
        data = self.client.get(f"/api/shop/orders/{order.id}", **self.owner_auth).json()
        self.assertTrue(data["refund_due"])
        self.assertTrue(ActivityLog.objects.filter(type="shop.order_refund_failed").exists())

        def listed(status):
            data = self.client.get(f"/api/shop/orders?status={status}", **self.owner_auth).json()
            return [item["id"] for item in data["items"]], data["open_count"]

        # Aspetta il titolare: è fra quelli da evadere, e nel contatore (02-17
        # della revisione del 22/12/2026: stava solo fra gli annullati).
        self.assertEqual(listed("open"), ([order.id], 1))
        self.assertEqual(listed("closed"), ([order.id], 1))
        # il titolare lo rimborsa dal negozio
        with patch(PATCH_REFUND, return_value={"id": "re_2", "status": "succeeded"}) as retry:
            res = self.client.post(f"/api/shop/orders/{order.id}/cancel", **self.owner_auth)
        retry.assert_called_once()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["status"], "refunded")
        self.assertEqual(listed("open"), ([], 0))
        self.assertEqual(listed("closed"), ([order.id], 0))

    def test_paid_after_cancel_is_refunded(self):
        with patch(PATCH_EXPIRE, return_value=False) as expire:
            res = self.client.post(f"/api/shop/orders/{self.order.id}/cancel", **self.cashier_auth)
        # il link Stripe non si è chiuso in tempo: è il caso che porta al pagamento dopo l'annullo
        expire.assert_called_once()
        self.assertEqual(res.json()["status"], "cancelled")
        with patch(PATCH_REFUND, return_value={"id": "re_3", "status": "pending"}) as refund:
            self.session_completed(self.order)
        refund.assert_called_once()
        order = ShopOrder.objects.get(pk=self.order.pk)
        self.assertEqual(order.status, ShopOrder.Status.REFUNDED)
        self.assertEqual(order.refund_status, "pending")
        self.assertFalse(Sale.objects.exists())

    def test_deposit_events_are_untouched(self):
        """Un evento senza `kind=shop_order` non arriva al negozio (le caparre restano come sono)."""
        # La visita non c'è, e la caparra si rimborsa: senza, la richiesta andava a Stripe per davvero.
        self.restore_stripe_http()
        stripe.default_http_client = http = FakeStripeHTTP([("POST", "/v1/refunds", {"id": "re_1", "object": "refund"})])
        with patch("apps.shop.payments.handle_stripe_event") as shop:
            obj = {"id": "pi_dep", "amount": 100, "amount_received": 100,
                   "metadata": {"appointment_id": "999999", "kind": "deposit", "salon_id": str(self.salon.id)}}
            self.post_event("payment_intent.succeeded", obj)
        shop.assert_not_called()
        self.assertEqual(http.calls_to("/v1/refunds")[0]["data"]["payment_intent"], "pi_dep")


class StripeDisconnectedTests(ShopTestBase):
    """02-10 (revisione del 22/12/2026): scollegato Stripe, il link degli ordini da pagare restava aperto."""

    def setUp(self):
        super().setUp()
        self.open_shop()
        self.order = self.place_order([{"listing_id": self.list_product(self.mask).id, "qty": 2}])

    def disconnect(self, *, closed):
        with patch(PATCH_EXPIRE, return_value=closed) as expire:
            res = self.client.delete("/api/sales/stripe/connect", **self.owner_auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual([call.args[0].pk for call in expire.call_args_list], [self.order.pk])
        self.order.refresh_from_db()

    def test_the_orders_still_to_pay_are_closed(self):
        self.disconnect(closed=True)
        self.assertEqual((self.order.status, self.order.cancel_reason), ("cancelled", "stripe_disconnected"))
        self.session.assert_not_called()  # chiuso il link, non può essere stato pagato
        self.assertTrue(ActivityLog.objects.filter(
            type="shop.order_cancelled", payload__order_id=self.order.id, location=self.location,
        ).exists())

    def test_an_order_she_has_just_paid_is_recorded(self):
        """Un link pagato non si chiude: dopo la revoca quel pagamento non arriverebbe più."""
        self.session.return_value = self.completed_session(self.order)
        self.disconnect(closed=False)
        self.assertEqual(self.order.status, "paid")
        self.assertEqual(Sale.objects.get().total, self.order.total)

    def test_a_link_stripe_does_not_close_does_not_keep_the_order(self):
        self.disconnect(closed=False)
        self.assertEqual(self.order.status, "cancelled")

    def test_access_taken_away_from_stripe(self):
        """Lì i link non si toccano più: l'ordine almeno smette di mostrarli e di tenere i pezzi."""
        with patch(PATCH_EXPIRE) as expire:
            res = self.post_event("account.application.deauthorized", {"id": "", "object": "application"})
        self.assertEqual(res.status_code, 200, res.content)
        expire.assert_not_called()
        self.session.assert_not_called()
        self.order.refresh_from_db()
        self.assertEqual((self.order.status, self.order.cancel_reason), ("cancelled", "stripe_disconnected"))


class ShopNotifyMailTests(ShopTestBase):
    def test_salon_gets_mail_when_email_is_set(self):
        from django.core import mail
        from django.test import override_settings

        self.open_shop(notify_email="negozio@theparlour.it")
        listing = self.list_product(self.shampoo)
        order = self.place_order([{"listing_id": listing.id, "qty": 1}])
        with override_settings(EMAIL_ENABLED=True, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            with self.captureOnCommitCallbacks(execute=True):
                self.session_completed(order)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["negozio@theparlour.it"])
        self.assertIn(order.code, mail.outbox[0].subject)

    def test_no_mail_without_address(self):
        from django.core import mail
        from django.test import override_settings

        self.open_shop()
        listing = self.list_product(self.shampoo)
        order = self.place_order([{"listing_id": listing.id, "qty": 1}])
        with override_settings(EMAIL_ENABLED=True, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            with self.captureOnCommitCallbacks(execute=True):
                self.session_completed(order)
        self.assertEqual(len(mail.outbox), 0)
