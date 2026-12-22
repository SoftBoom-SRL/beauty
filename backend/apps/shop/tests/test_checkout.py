"""Vetrina pubblica e carrello della cliente: negozio chiuso = 404, giacenza, importi in Decimal/centesimi.

Il link di pagamento: un ordine «in attesa di pagamento» con i pezzi tenuti
finché il link è aperto, nessuna vendita e nessuno scarico prima del pagamento.
"""

import datetime as dt
from decimal import Decimal
from unittest.mock import patch

import stripe
from django.utils import timezone
from ninja.errors import HttpError

from apps.inventory.models import StockMovement
from apps.sales.models import Sale
from common.testing import client_bearer, postgres_row_locks

from .. import orders, services
from ..models import ShopOrder
from .base import PATCH_CHECKOUT, PATCH_EXPIRE, PATCH_REFUND, FakeStripeHTTP, ShopTestBase, fake_session


class ClosedShopTests(ShopTestBase):
    """Senza configurazione (il caso di ogni salone di oggi) il negozio per le clienti non esiste."""

    def test_public_endpoints_404_when_off(self):
        self.list_product(self.shampoo)
        self.assertEqual(self.client.get("/api/shop/public/shop?salon=the-parlour").status_code, 404)
        self.assertEqual(self.client.get("/api/shop/public/products?salon=the-parlour").status_code, 404)

    def test_checkout_404_when_off(self):
        listing = self.list_product(self.shampoo)
        with patch(PATCH_CHECKOUT) as created:
            res = self.checkout([{"listing_id": listing.id, "qty": 1}])
        self.assertEqual(res.status_code, 404)
        created.assert_not_called()
        self.assertFalse(ShopOrder.objects.exists())

    def test_on_but_stripe_disconnected_is_closed(self):
        self.open_shop()
        self.list_product(self.shampoo)
        self.connect_stripe(account="")
        self.assertEqual(self.client.get("/api/shop/public/shop?salon=the-parlour").status_code, 404)
        self.assertEqual(self.client.get("/api/shop/public/products?salon=the-parlour").status_code, 404)

    def test_unknown_salon_404(self):
        self.assertEqual(self.client.get("/api/shop/public/shop?salon=nessuno").status_code, 404)


class PublicShowcaseTests(ShopTestBase):
    def setUp(self):
        super().setUp()
        self.open_shop(shipping_enabled=True, shipping_cost=Decimal("6.90"), terms_it="Resi in 14 giorni")

    def test_shop_info(self):
        res = self.client.get("/api/shop/public/shop?salon=the-parlour")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data["pickup_enabled"])
        self.assertTrue(data["shipping_enabled"])
        self.assertEqual(Decimal(data["shipping_cost"]), Decimal("6.90"))
        self.assertEqual(data["terms_en"], "Resi in 14 giorni")  # senza inglese, l'italiano
        self.assertEqual(data["pickup_address"], "Via Roma 1, Firenze")

    def test_products_with_availability(self):
        self.list_product(self.shampoo, title_it="Shampoo", online_price=Decimal("15.00"))
        self.list_product(self.mask)
        empty = self.make_product("Siero", "30.00", stock=0)
        self.list_product(empty)
        self.list_product(self.make_product("Spento", "1.00", stock=3), active=False)
        self.list_product(self.make_product("Disattivato", "1.00", stock=3, active=False))
        res = self.client.get("/api/shop/public/products?salon=the-parlour")
        self.assertEqual(res.status_code, 200)
        items = {item["title_it"]: item for item in res.json()}
        self.assertEqual(set(items), {"Shampoo", "Maschera", "Siero"})
        self.assertEqual(Decimal(items["Shampoo"]["price"]), Decimal("15.00"))
        self.assertEqual(items["Shampoo"]["max_qty"], 5)
        self.assertEqual(items["Shampoo"]["title_en"], "Shampoo")
        self.assertFalse(items["Siero"]["in_stock"])
        self.assertEqual(items["Siero"]["max_qty"], 0)
        # nessun dato di magazzino o di costo esce dalla vetrina pubblica
        self.assertNotIn("stock_qty", items["Shampoo"])
        self.assertNotIn("purchase_price", items["Shampoo"])

    def test_a_product_without_a_price_is_not_shown(self):
        """02-14 della revisione del 22/12/2026: compariva a € 0,00, disponibile, e
        solo al pagamento si scopriva che non si poteva ordinare."""
        free = self.make_product("Senza prezzo", "0.00", stock=3)
        listing = self.list_product(free)
        self.list_product(self.shampoo, online_price=Decimal("0.00"))  # azzerato solo online
        self.list_product(self.make_product("Solo online", "0.00", stock=3), online_price=Decimal("9.90"))

        def shown():
            res = self.client.get("/api/shop/public/products?salon=the-parlour")
            return [(item["title_it"], Decimal(item["price"])) for item in res.json()]

        self.assertEqual(shown(), [("Solo online", Decimal("9.90"))])
        # Chi ce l'aveva già nel carrello non lo paga: il server lo rifiuta come prima.
        res = self.checkout([{"listing_id": listing.id, "qty": 1}])
        self.assertEqual(res.status_code, 409)
        self.assertIn("non ha un prezzo", res.json()["detail"])
        # In dashboard c'è ancora, e con un prezzo le clienti lo vedono.
        dashboard = self.client.get("/api/shop/listings", **self.cashier_auth).json()
        self.assertIn("Senza prezzo", [item["product_name"] for item in dashboard])
        free.sale_price = Decimal("12.00")
        free.save(update_fields=["sale_price"])
        self.assertIn(("Senza prezzo", Decimal("12.00")), shown())


class CheckoutTests(ShopTestBase):
    def setUp(self):
        super().setUp()
        self.open_shop(shipping_enabled=True, shipping_cost=Decimal("6.90"), free_shipping_over=Decimal("50.00"))
        self.l_shampoo = self.list_product(self.shampoo)
        self.l_mask = self.list_product(self.mask, online_price=Decimal("22.45"))

    def test_pickup_order_amounts_in_decimal(self):
        order = self.place_order([
            {"listing_id": self.l_shampoo.id, "qty": 2},
            {"listing_id": self.l_mask.id, "qty": 1},
        ])
        self.assertEqual(order.status, ShopOrder.Status.PENDING_PAYMENT)
        self.assertEqual(order.subtotal, Decimal("59.45"))  # 2 × 18.50 + 22.45
        self.assertEqual(order.shipping_cost, Decimal("0.00"))
        self.assertEqual(order.total, Decimal("59.45"))
        self.assertEqual(order.number, 1)
        self.assertEqual(order.location, self.location)
        self.assertEqual(order.client, self.client_obj)
        self.assertEqual(order.stripe_session_id, f"cs_{order.id}")
        lines = list(order.lines.order_by("id"))
        self.assertEqual([(line.name, line.qty, line.amount) for line in lines], [
            ("Shampoo nutriente", 2, Decimal("37.00")), ("Maschera", 1, Decimal("22.45")),
        ])
        # Nessuna vendita e nessuno scarico finché il pagamento non arriva.
        self.assertFalse(Sale.objects.exists())
        self.assertFalse(StockMovement.objects.filter(kind=StockMovement.Kind.SALE).exists())
        self.assertEqual(self.stock(self.shampoo), Decimal("5"))

    def test_same_listing_twice_is_merged_and_numbers_increase(self):
        first = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}, {"listing_id": self.l_shampoo.id, "qty": 1}])
        self.assertEqual(first.lines.get().qty, 2)
        second = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}])
        self.assertEqual(second.number, 2)
        self.assertEqual(second.code, "00002")

    def test_shipping_cost_and_free_threshold(self):
        address = {"name": "Sofia Ricci", "address": "Via Po 3", "zip": "10100", "city": "Torino"}
        small = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}],
                                 fulfilment="shipping", shipping=address)
        self.assertEqual(small.shipping_cost, Decimal("6.90"))
        self.assertEqual(small.total, Decimal("25.40"))
        self.assertEqual(small.shipping_city, "Torino")
        big = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 3}],
                               fulfilment="shipping", shipping=address)
        self.assertEqual(big.subtotal, Decimal("55.50"))
        self.assertEqual(big.shipping_cost, Decimal("0.00"))

    def test_shipping_needs_address(self):
        res = self.checkout([{"listing_id": self.l_shampoo.id, "qty": 1}], fulfilment="shipping",
                            shipping={"name": "Sofia"})
        self.assertEqual(res.status_code, 422)
        self.assertFalse(ShopOrder.objects.exists())

    def test_shipping_off_is_refused(self):
        self.open_shop(shipping_enabled=False)
        res = self.checkout([{"listing_id": self.l_shampoo.id, "qty": 1}], fulfilment="shipping",
                            shipping={"name": "S", "address": "V", "zip": "1", "city": "C"})
        self.assertEqual(res.status_code, 422)

    def test_insufficient_stock_is_409_with_what_is_left(self):
        res = self.checkout([{"listing_id": self.l_mask.id, "qty": 3}])
        self.assertEqual(res.status_code, 409)
        self.assertIn("ne restano 2", res.json()["detail"])
        self.assertFalse(ShopOrder.objects.exists())

    def test_pending_orders_hold_pieces_until_link_expires(self):
        self.place_order([{"listing_id": self.l_mask.id, "qty": 2}])
        other = self.client_obj.__class__.objects.create(salon=self.salon, first_name="Anna", phone="+393339998888")
        res = self.checkout([{"listing_id": self.l_mask.id, "qty": 1}], auth=client_bearer(other))
        self.assertEqual(res.status_code, 409)
        self.assertIn("esaurito", res.json()["detail"])
        products = self.client.get("/api/shop/public/products?salon=the-parlour").json()
        mask = next(p for p in products if p["id"] == self.l_mask.id)
        self.assertFalse(mask["in_stock"])
        # Link scaduto: i pezzi tornano liberi anche prima che arrivi l'evento di Stripe.
        ShopOrder.objects.update(checkout_expires_at=timezone.now() - dt.timedelta(minutes=1))
        with patch(PATCH_CHECKOUT, side_effect=lambda order, lines: {
            "url": "https://x", "id": "cs_2", "expires_at": order.checkout_expires_at, "account": "acct_salon",
        }):
            res = self.checkout([{"listing_id": self.l_mask.id, "qty": 1}], auth=client_bearer(other))
        self.assertEqual(res.status_code, 200, res.content)

    def test_retry_after_stripe_back_replaces_own_pending_order(self):
        """Rilievo 24: la cliente torna indietro da Stripe e riprova. Il suo ordine in attesa
        le teneva l'ultimo pezzo (409 «esaurito» a lei stessa) e restava pagabile accanto al nuovo."""
        first = self.place_order([{"listing_id": self.l_mask.id, "qty": 2}])  # tutte e due le maschere
        with postgres_row_locks(), patch(PATCH_CHECKOUT, side_effect=fake_session), \
                patch(PATCH_EXPIRE, return_value=True) as expire:
            res = self.checkout([{"listing_id": self.l_mask.id, "qty": 2}])
        self.assertEqual(res.status_code, 200, res.content)
        second = ShopOrder.objects.get(pk=res.json()["order"]["id"])
        self.assertEqual(second.status, ShopOrder.Status.PENDING_PAYMENT)
        first.refresh_from_db()
        self.assertEqual(first.status, ShopOrder.Status.CANCELLED)
        self.assertEqual(first.cancel_reason, "replaced")
        self.assertIsNotNone(first.cancelled_at)
        # Il link vecchio su Stripe si chiude (dopo il commit), e la cliente ne vede uno solo.
        expire.assert_called_once()
        self.assertEqual(expire.call_args.args[0].pk, first.pk)
        mine = self.client.get("/api/shop/client/orders", **self.client_auth).json()
        self.assertEqual([o["id"] for o in mine], [second.id])
        # Il nuovo ordine tiene i pezzi, il vecchio no.
        self.assertEqual(services.reserved_qty(self.salon), {self.mask.id: 2})

    def test_failed_retry_keeps_the_pending_order(self):
        """Se l'ordine nuovo non nasce (prodotto tolto dalla vetrina), il vecchio resta pagabile."""
        first = self.place_order([{"listing_id": self.l_mask.id, "qty": 1}])
        self.l_shampoo.active = False
        self.l_shampoo.save()
        with patch(PATCH_CHECKOUT, side_effect=fake_session), patch(PATCH_EXPIRE) as expire:
            res = self.checkout([{"listing_id": self.l_shampoo.id, "qty": 1}])
        self.assertEqual(res.status_code, 409)
        first.refresh_from_db()
        self.assertEqual(first.status, ShopOrder.Status.PENDING_PAYMENT)
        expire.assert_not_called()

    def test_a_new_order_does_not_replace_the_one_just_paid(self):
        """02-04: l'evento del pagamento tardava, e comprando altro l'acquisto di prima si rimborsava da solo."""
        first = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}])
        self.session.return_value = self.completed_session(first)
        with postgres_row_locks():
            second = self.place_order([{"listing_id": self.l_mask.id, "qty": 1}])
        first.refresh_from_db()
        self.assertEqual((first.status, second.status), ("paid", "pending_payment"))
        # L'evento, quando arriva, trova tutto fatto.
        with patch(PATCH_REFUND) as refund:
            self.assertEqual(self.session_completed(first).status_code, 200)
        refund.assert_not_called()
        self.assertEqual(Sale.objects.get().total, first.total)

    def test_a_payment_on_its_way_keeps_its_order(self):
        first = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}])
        self.session.return_value = self.completed_session(first, payment_status="unpaid")
        self.place_order([{"listing_id": self.l_mask.id, "qty": 1}])
        first.refresh_from_db()
        self.assertEqual(first.status, "pending_payment")

    def test_without_an_answer_from_stripe_the_new_order_goes_on(self):
        first = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}])
        self.session.return_value = None
        self.place_order([{"listing_id": self.l_mask.id, "qty": 1}])
        first.refresh_from_db()
        self.assertEqual(first.cancel_reason, "replaced")

    def test_an_order_replaced_while_stripe_prepares_it_has_no_link(self):
        """02-09: due schede insieme. Il link del primo ordine, già sostituito, andava lo stesso alla cliente."""
        lines = [{"listing_id": self.l_shampoo.id, "qty": 1}]
        first = orders.create_order(self.salon, self.client_obj, lines=lines, fulfilment="pickup")
        second = orders.create_order(self.salon, self.client_obj, lines=lines, fulfilment="pickup")
        with patch(PATCH_CHECKOUT, side_effect=fake_session), patch(PATCH_EXPIRE, return_value=True) as expire:
            with self.assertRaises(HttpError) as refused:
                orders.start_checkout(first)
            self.assertEqual(refused.exception.status_code, 409)
            self.assertEqual(expire.call_args.args[0].stripe_session_id, f"cs_{first.pk}")
            self.assertTrue(orders.start_checkout(second).checkout_url)
        expire.assert_called_once()

    def test_other_clients_pending_orders_are_untouched(self):
        first = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}])
        other = self.client_obj.__class__.objects.create(salon=self.salon, first_name="Anna", phone="+393339998888")
        with patch(PATCH_CHECKOUT, side_effect=fake_session), patch(PATCH_EXPIRE) as expire:
            res = self.checkout([{"listing_id": self.l_shampoo.id, "qty": 1}], auth=client_bearer(other))
        self.assertEqual(res.status_code, 200, res.content)
        first.refresh_from_db()
        self.assertEqual(first.status, ShopOrder.Status.PENDING_PAYMENT)
        expire.assert_not_called()

    def test_her_own_unpaid_order_does_not_hide_the_products_from_her(self):
        """Torna dalla pagina di Stripe senza pagare: il carrello le diceva esaurito
        l'ultimo pezzo, quello che teneva il suo stesso ordine."""
        def left(url, **auth):
            products = self.client.get(url, **auth).json()
            return next(p["max_qty"] for p in products if p["id"] == self.l_mask.id)

        self.place_order([{"listing_id": self.l_mask.id, "qty": 2}])
        other = self.client_obj.__class__.objects.create(salon=self.salon, first_name="Anna", phone="+393339998888")
        self.assertEqual(left("/api/shop/public/products?salon=the-parlour"), 0)
        self.assertEqual(left("/api/shop/client/products", **client_bearer(other)), 0)
        self.assertEqual(left("/api/shop/client/products", **self.client_auth), 2)
        # …ed è quello che il server le vende davvero.
        self.place_order([{"listing_id": self.l_mask.id, "qty": 2}])
        self.open_shop(enabled=False)
        self.assertEqual(self.client.get("/api/shop/client/products", **self.client_auth).status_code, 404)
        self.assertEqual(self.client.get("/api/shop/client/products").status_code, 401)

    def test_listing_no_longer_for_sale_is_409(self):
        self.l_shampoo.active = False
        self.l_shampoo.save()
        res = self.checkout([{"listing_id": self.l_shampoo.id, "qty": 1}])
        self.assertEqual(res.status_code, 409)

    def test_bad_cart(self):
        self.assertEqual(self.checkout([]).status_code, 422)
        self.assertEqual(self.checkout([{"listing_id": self.l_shampoo.id, "qty": 21}]).status_code, 422)
        self.assertEqual(self.checkout([{"listing_id": self.l_shampoo.id, "qty": 0}]).status_code, 422)

    def test_listing_of_another_salon_is_409(self):
        from apps.core.models import Salon
        from apps.inventory.models import Product, Supplier

        from ..models import ShopListing

        other = Salon.objects.create(name="Altro", slug="altro")
        foreign = Product.objects.create(salon=other, name="X", supplier=Supplier.objects.create(salon=other, name="F"))
        listing = ShopListing.objects.create(salon=other, product=foreign)
        res = self.checkout([{"listing_id": listing.id, "qty": 1}])
        self.assertEqual(res.status_code, 409)

    def test_needs_client_session(self):
        res = self.checkout([{"listing_id": self.l_shampoo.id, "qty": 1}], auth=self.owner_auth)
        self.assertEqual(res.status_code, 401)

    def test_stripe_failure_cancels_order(self):
        with patch(PATCH_CHECKOUT, side_effect=HttpError(400, "Pagamento non avviato: carta rifiutata")):
            res = self.checkout([{"listing_id": self.l_mask.id, "qty": 2}])
        self.assertEqual(res.status_code, 400)
        order = ShopOrder.objects.get()
        self.assertEqual(order.status, ShopOrder.Status.CANCELLED)
        self.assertEqual(order.cancel_reason, "checkout_failed")
        # …e non tiene più i pezzi
        products = self.client.get("/api/shop/public/products?salon=the-parlour").json()
        self.assertTrue(next(p for p in products if p["id"] == self.l_mask.id)["in_stock"])

    def test_stripe_session_on_salon_account_with_exact_cents(self):
        """La sessione nasce sull'account del salone, con metadata del negozio e gli importi in centesimi."""
        self.restore_stripe_http()

        def session(url, data):
            return {"id": "cs_live", "object": "checkout.session", "url": "https://checkout.stripe.com/c/pay/cs_live",
                    "expires_at": int((timezone.now() + dt.timedelta(minutes=31)).timestamp())}

        fake = FakeStripeHTTP([("POST", "/v1/checkout/sessions", session)])
        stripe.default_http_client = fake
        res = self.checkout([{"listing_id": self.l_mask.id, "qty": 1}], fulfilment="shipping",
                            shipping={"name": "S", "address": "V", "zip": "1", "city": "C"})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["checkout_url"], "https://checkout.stripe.com/c/pay/cs_live")
        call = fake.calls_to("/v1/checkout/sessions")[0]
        self.assertEqual(call["headers"].get("Stripe-Account"), "acct_salon")
        data = call["data"]
        order = ShopOrder.objects.get()
        self.assertEqual(data["metadata[kind]"], "shop_order")
        self.assertEqual(data["metadata[shop_order_id]"], str(order.id))
        self.assertEqual(data["payment_intent_data[metadata][kind]"], "shop_order")
        self.assertEqual(data["line_items[0][price_data][unit_amount]"], "2245")
        self.assertEqual(data["line_items[1][price_data][unit_amount]"], "690")
        self.assertEqual(data["customer_email"], "sofia@example.com")
        self.assertEqual(order.stripe_session_id, "cs_live")
        self.assertEqual(order.stripe_account, "acct_salon")
        self.assertEqual(order.total, Decimal("29.35"))

    def test_client_orders_list(self):
        order = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}])
        res = self.client.get("/api/shop/client/orders", **self.client_auth)
        self.assertEqual(res.status_code, 200)
        [item] = res.json()
        self.assertEqual(item["code"], order.code)
        self.assertTrue(item["checkout_url"])  # ancora pagabile
        # scaduto e mai pagato: non è un acquisto, sparisce dalla lista
        ShopOrder.objects.update(status=ShopOrder.Status.CANCELLED, cancel_reason="expired")
        self.assertEqual(self.client.get("/api/shop/client/orders", **self.client_auth).json(), [])
        # un'altra cliente non vede gli ordini di Sofia
        other = self.client_obj.__class__.objects.create(salon=self.salon, first_name="Anna", phone="+393339998888")
        res = self.client.get(f"/api/shop/client/orders/{order.id}", **client_bearer(other))
        self.assertEqual(res.status_code, 404)
