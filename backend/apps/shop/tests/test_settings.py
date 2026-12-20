"""Impostazioni del negozio online: spento di serie, si accende solo con Stripe, le scrive il titolare."""

from decimal import Decimal

from django.test import override_settings

from apps.core.models import ActivityLog

from ..models import ShopSettings
from .base import ShopTestBase, put_json


class ShopSettingsTests(ShopTestBase):
    def put(self, body, auth=None):
        return put_json(self.client, "/api/shop/settings", body, **(auth or self.owner_auth))

    def test_default_is_off_and_reading_writes_nothing(self):
        """Un salone che non ha mai toccato il negozio lo trova spento, e aprire la sezione non crea righe."""
        res = self.client.get("/api/shop/settings", **self.cashier_auth)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertFalse(data["enabled"])
        self.assertFalse(data["open"])
        self.assertTrue(data["payments_ready"])
        self.assertTrue(data["pickup_enabled"])
        self.assertFalse(data["shipping_enabled"])
        self.assertFalse(ShopSettings.objects.filter(salon=self.salon).exists())

    def test_reading_needs_sales_scope(self):
        res = self.client.get("/api/shop/settings", **self.stylist_auth)
        self.assertEqual(res.status_code, 403)

    def test_only_owner_writes(self):
        res = self.put({"enabled": True}, auth=self.cashier_auth)
        self.assertEqual(res.status_code, 403)
        self.assertFalse(ShopSettings.objects.filter(salon=self.salon).exists())

    def test_owner_turns_shop_on(self):
        res = self.put({"enabled": True, "shipping_enabled": True, "shipping_cost": "6.90",
                        "free_shipping_over": "60.00", "notify_email": " negozio@theparlour.it "})
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        self.assertTrue(data["enabled"])
        self.assertTrue(data["open"])
        shop = ShopSettings.objects.get(salon=self.salon)
        self.assertEqual(shop.shipping_cost, Decimal("6.90"))
        self.assertEqual(shop.free_shipping_over, Decimal("60.00"))
        self.assertEqual(shop.notify_email, "negozio@theparlour.it")
        self.assertTrue(ActivityLog.objects.filter(salon=self.salon, type="shop.settings_updated").exists())

    def test_cannot_turn_on_without_stripe(self):
        self.connect_stripe(account="")
        res = self.put({"enabled": True})
        self.assertEqual(res.status_code, 400)
        self.assertIn("Stripe", res.json()["detail"])
        self.assertFalse(ShopSettings.objects.filter(salon=self.salon, enabled=True).exists())

    @override_settings(STRIPE_SECRET_KEY="")
    def test_cannot_turn_on_without_platform_key(self):
        res = self.put({"enabled": True})
        self.assertEqual(res.status_code, 400)

    def test_shop_already_on_can_be_edited_after_stripe_disconnects(self):
        """Stripe scollegato dopo: il negozio resta modificabile (e spegnibile), ma per le clienti è chiuso."""
        self.open_shop()
        self.connect_stripe(account="")
        res = self.put({"terms_it": "Resi entro 14 giorni"})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(res.json()["open"])
        res = self.put({"enabled": False})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json()["enabled"])

    def test_only_sent_fields_change(self):
        self.open_shop(shipping_enabled=True, shipping_cost=Decimal("5.00"), free_shipping_over=Decimal("50"))
        res = self.put({"terms_it": "Condizioni"})
        self.assertEqual(res.status_code, 200)
        shop = ShopSettings.objects.get(salon=self.salon)
        self.assertTrue(shop.enabled)
        self.assertEqual(shop.shipping_cost, Decimal("5.00"))
        self.assertEqual(shop.free_shipping_over, Decimal("50.00"))
        # null esplicito: la spedizione non è più gratuita sopra soglia
        self.put({"free_shipping_over": None})
        shop.refresh_from_db()
        self.assertIsNone(shop.free_shipping_over)

    def test_needs_a_delivery_mode(self):
        res = self.put({"enabled": True, "pickup_enabled": False, "shipping_enabled": False})
        self.assertEqual(res.status_code, 400)

    def test_bad_email_and_amounts(self):
        self.assertEqual(self.put({"notify_email": "non-una-mail"}).status_code, 422)
        self.assertEqual(self.put({"shipping_cost": "-1"}).status_code, 422)
        self.assertEqual(self.put({"shipping_cost": "1.234"}).status_code, 422)
