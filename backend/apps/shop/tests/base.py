"""Basi e aiuti dei test del negozio online.

Qui non vanno test: il runner raccoglie solo i file `test*.py`.
"""

import datetime as dt
import json
from decimal import Decimal
from unittest.mock import patch

import stripe
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import Membership, Role, User
from apps.clients.models import Client
from apps.core.models import Location, Salon, SalonSettings
from apps.inventory.models import Product, Supplier
from apps.inventory.services import apply_movement
from apps.sales.tests.base import FakeStripeHTTP, event_payload, sign
from common.money import to_cents
from common.testing import bearer, client_bearer, post_json, put_json

from ..models import ShopListing, ShopOrder, ShopSettings

WEBHOOK_URL = "/api/sales/stripe/webhook"
PATCH_CHECKOUT = "apps.sales.stripe_service.create_shop_checkout"
PATCH_REFUND = "apps.sales.stripe_service.refund_shop_order"
PATCH_EXPIRE = "apps.sales.stripe_service.expire_shop_checkout"
PATCH_SESSION = "apps.sales.stripe_service.shop_checkout_session"

__all__ = [
    "FakeStripeHTTP", "PATCH_CHECKOUT", "PATCH_EXPIRE", "PATCH_REFUND", "PATCH_SESSION", "ShopTestBase", "WEBHOOK_URL",
    "event_payload", "fake_session", "post_json", "put_json", "sign",
]


def fake_session(order, lines=None):
    """Quello che `create_shop_checkout` restituisce, senza Stripe."""
    return {
        "url": f"https://checkout.stripe.com/c/pay/cs_{order.id}",
        "id": f"cs_{order.id}",
        "expires_at": order.checkout_expires_at,
        "account": "acct_salon",
    }


@override_settings(STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="whsec_platform")
class ShopTestBase(TestCase):
    """Salone con Stripe collegato, titolare, cassiera, cliente e due prodotti in magazzino.

    Il negozio NON è acceso: lo accende `open_shop()`, come farebbe il titolare.
    """

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.location = Location.objects.create(
            salon=self.salon, name="Centro", address="Via Roma 1, Firenze", is_default=True,
        )
        self.owner = User.objects.create_user(email="sole@theparlour.it", password="x" * 10)
        Membership.objects.create(user=self.owner, salon=self.salon, is_owner=True)
        self.cashier = User.objects.create_user(email="cassa@theparlour.it", password="x" * 10)
        role = Role.objects.create(salon=self.salon, name="Banco negozio", scopes=["sales"])
        Membership.objects.create(user=self.cashier, salon=self.salon, role=role)
        self.stylist = User.objects.create_user(email="giulia@theparlour.it", password="x" * 10)
        role = Role.objects.create(salon=self.salon, name="Solo agenda", scopes=["agenda"])
        Membership.objects.create(user=self.stylist, salon=self.salon, role=role)
        self.owner_auth = bearer(self.owner, self.salon)
        self.cashier_auth = bearer(self.cashier, self.salon)
        self.stylist_auth = bearer(self.stylist, self.salon)
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", last_name="Ricci", phone="+393331112222",
            email="sofia@example.com",
        )
        self.client_auth = client_bearer(self.client_obj)
        self.supplier = Supplier.objects.create(salon=self.salon, name="Davines")
        self.shampoo = self.make_product("Shampoo nutriente", "18.50", stock=5)
        self.mask = self.make_product("Maschera", "24.00", stock=2)
        self.connect_stripe()
        # Com'è su Stripe la sessione di un ordine in attesa: la cliente non ha ancora pagato.
        patcher = patch(PATCH_SESSION, return_value={"status": "open"})
        self.session = patcher.start()
        self.addCleanup(patcher.stop)

    # ---- dati ----

    def make_product(self, name, price, *, stock=0, usage=Product.Usage.RETAIL, **extra):
        product = Product.objects.create(
            salon=self.salon, name=name, supplier=self.supplier, usage=usage,
            sale_price=Decimal(price), **extra,
        )
        if stock:
            apply_movement(product, "load", stock, reason="Carico di prova")
        return product

    def connect_stripe(self, account="acct_salon"):
        SalonSettings.objects.update_or_create(salon=self.salon, defaults={
            "stripe_account_id": account,
            "stripe_details_submitted": bool(account),
            "stripe_charges_enabled": bool(account),
        })
        self.salon.refresh_from_db()

    def open_shop(self, **fields):
        values = {"enabled": True, "pickup_enabled": True}
        values.update(fields)
        ShopSettings.objects.update_or_create(salon=self.salon, defaults=values)

    def list_product(self, product, **fields):
        return ShopListing.objects.create(salon=self.salon, product=product, **fields)

    def stock(self, product) -> Decimal:
        product.refresh_from_db()
        return product.stock_qty

    # ---- chiamate ----

    def checkout(self, lines, auth=None, **body):
        return post_json(
            self.client, "/api/shop/client/checkout",
            {"lines": lines, **body}, **(auth or self.client_auth),
        )

    def place_order(self, lines, **body):
        """Ordine «in attesa di pagamento» creato dalla web app (Stripe sostituito).

        Anche la chiusura dei link degli ordini che il nuovo sostituisce
        (`orders._replace_pending`): senza, partirebbe una chiamata vera a Stripe.
        """
        with patch(PATCH_CHECKOUT, side_effect=fake_session) as created, patch(PATCH_EXPIRE, return_value=True):
            res = self.checkout(lines, **body)
        self.assertEqual(res.status_code, 200, res.content)
        created.assert_called_once()
        return ShopOrder.objects.get(pk=res.json()["order"]["id"])

    def post_event(self, event_type, obj, *, account="acct_salon", event_id="evt_1"):
        payload = event_payload(event_type, obj, account=account, event_id=event_id)
        return self.client.post(
            WEBHOOK_URL, data=payload, content_type="application/json",
            HTTP_STRIPE_SIGNATURE=sign(payload, "whsec_platform"),
        )

    def metadata(self, order, **extra):
        return {
            "kind": "shop_order",
            "shop_order_id": str(order.id),
            "salon_id": str(self.salon.id),
            **extra,
        }

    def completed_session(self, order, *, cents=None, intent="pi_shop_1", **extra) -> dict:
        """La sessione di Stripe di un ordine che la cliente ha pagato."""
        return {
            "id": order.stripe_session_id,
            "object": "checkout.session",
            "status": "complete",
            "payment_status": "paid",
            "payment_intent": intent,
            "amount_total": to_cents(order.total) if cents is None else cents,
            "metadata": self.metadata(order),
            **extra,
        }

    def session_completed(self, order, **values):
        return self.post_event("checkout.session.completed", self.completed_session(order, **values))

    def intent_succeeded(self, order, *, intent="pi_shop_1", cents=None):
        amount = to_cents(order.total) if cents is None else cents
        obj = {
            "id": intent, "object": "payment_intent", "amount": amount, "amount_received": amount,
            "metadata": self.metadata(order),
        }
        return self.post_event("payment_intent.succeeded", obj, event_id="evt_2")

    def restore_stripe_http(self):
        previous = stripe.default_http_client
        self.addCleanup(lambda: setattr(stripe, "default_http_client", previous))

    def json(self, res):
        return json.loads(res.content)


def later(minutes):
    return timezone.now() + dt.timedelta(minutes=minutes)
