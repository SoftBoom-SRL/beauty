"""Avvisi di sotto scorta: registro attività, evento `stock.low` per Yourang ed email facoltativa.

Un avviso per discesa sotto la soglia, si riarma quando la giacenza torna sopra;
con soglia 0 mai. L'email parte solo se il titolare l'ha attivata.
"""

import json
from decimal import Decimal

from django.core import mail
from django.test import override_settings

from apps.core.models import ActivityLog, OutboxEvent
from apps.core.livefeed import allowed_prefixes

from ..alerts import crossed_below
from ..models import StockAlertSettings, StockMovement
from ..services import apply_movement
from .base import _InventorySetup


class StockAlertTests(_InventorySetup):
    def setUp(self):
        super().setUp()
        self.owner = self._member("titolare@parlour.it", owner=True)
        self.tinta = self._product(
            "Tinta 6.0", stock_qty=Decimal("5"), min_threshold=Decimal("3"), reorder_qty=Decimal("10"),
            package_unit="tubi",
        )

    def _unload(self, qty, product=None):
        product = product or self.tinta
        with self.captureOnCommitCallbacks(execute=True):
            return apply_movement(product, kind=StockMovement.Kind.INTERNAL_USE, qty=-Decimal(qty))

    def _load(self, qty, product=None):
        product = product or self.tinta
        with self.captureOnCommitCallbacks(execute=True):
            return apply_movement(product, kind=StockMovement.Kind.LOAD, qty=Decimal(qty))

    def _alerts(self):
        return ActivityLog.objects.filter(salon=self.salon, type="stock.low")

    def _events(self):
        return OutboxEvent.objects.filter(salon=self.salon, event_type="stock.low")

    def test_la_soglia_si_supera_scendendo(self):
        self.assertTrue(crossed_below(Decimal("4"), Decimal("3"), Decimal("3")))
        self.assertTrue(crossed_below(Decimal("4"), Decimal("0"), Decimal("3")))
        self.assertFalse(crossed_below(Decimal("3"), Decimal("2"), Decimal("3")))  # era già sotto
        self.assertFalse(crossed_below(Decimal("5"), Decimal("4"), Decimal("3")))  # resta sopra
        self.assertFalse(crossed_below(Decimal("1"), Decimal("0"), Decimal("0")))  # soglia 0

    def test_lo_scarico_che_porta_alla_soglia_avvisa_una_volta(self):
        self._unload(1)  # 5 → 4: ancora sopra
        self.assertFalse(self._alerts().exists())
        movement = self._unload(1)  # 4 → 3: alla soglia
        alert = self._alerts().get()
        self.assertIn("Tinta 6.0", alert.summary)
        self.assertEqual(alert.payload["product_id"], self.tinta.id)
        self.assertEqual(alert.payload["movement_id"], movement.id)
        event = self._events().get()
        self.assertEqual(event.payload["product_id"], self.tinta.id)
        self.assertEqual(event.payload["stock_qty"], 3.0)
        self.assertEqual(event.payload["min_threshold"], 3.0)
        self.assertEqual(event.payload["supplier"]["name"], "Davines")
        # già sotto: gli scarichi dopo non avvisano di nuovo
        self._unload(1)
        self._unload(1)
        self.assertEqual(self._alerts().count(), 1)
        self.assertEqual(self._events().count(), 1)

    def test_si_riarma_quando_la_giacenza_torna_sopra(self):
        self._unload(2)  # 5 → 3
        self._load(1)  # 3 → 4: sopra, riarmato
        self.assertEqual(self._alerts().count(), 1)
        self._unload(1)  # 4 → 3: nuova discesa
        self.assertEqual(self._alerts().count(), 2)
        self.assertEqual(self._events().count(), 2)

    def test_soglia_zero_mai_avvisi(self):
        crema = self._product("Crema", stock_qty=Decimal("2"), min_threshold=Decimal("0"))
        self._unload(2, crema)
        self.assertFalse(self._alerts().exists())
        self.assertFalse(self._events().exists())

    def test_prodotto_disattivato_niente_avvisi(self):
        self.tinta.active = False
        self.tinta.save(update_fields=["active"])
        self._unload(3)
        self.assertFalse(self._alerts().exists())

    def test_anche_la_vendita_avvisa(self):
        from apps.sales.models import Sale, SaleLine
        from ..services import deduct_stock_for_sale

        sale = Sale.objects.create(salon=self.salon, kind=Sale.Kind.POS, total=Decimal("20.00"))
        SaleLine.objects.create(
            sale=sale, line_type="product", product=self.tinta, qty=2, unit_price=Decimal("10.00"),
            amount=Decimal("20.00"),
        )
        deduct_stock_for_sale(sale)
        self.assertEqual(self._alerts().count(), 1)
        self.assertEqual(self._events().get().payload["movement_kind"], "sale")

    def test_il_feed_live_lo_porta_a_chi_ha_il_magazzino(self):
        self.assertIn("stock.", allowed_prefixes(False, ["inventory"]))
        self.assertNotIn("stock.", allowed_prefixes(False, ["sales"]))

    def test_senza_impostazioni_nessuna_email(self):
        with override_settings(EMAIL_ENABLED=True):
            self._unload(2)
        self.assertEqual(self._alerts().count(), 1)
        self.assertEqual(mail.outbox, [])

    @override_settings(EMAIL_ENABLED=True)
    def test_email_ai_titolari_se_attiva(self):
        StockAlertSettings.objects.create(salon=self.salon, email_enabled=True)
        self._unload(2)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["titolare@parlour.it"])
        self.assertIn("Tinta 6.0", message.subject)
        self.assertIn("3 tubi", message.body)
        self.assertIn("10 tubi", message.body)  # quantità da riordinare

    @override_settings(EMAIL_ENABLED=True)
    def test_email_ai_destinatari_scelti(self):
        StockAlertSettings.objects.create(
            salon=self.salon, email_enabled=True, recipients=["ordini@parlour.it"]
        )
        self._unload(2)
        self.assertEqual(mail.outbox[0].to, ["ordini@parlour.it"])

    @override_settings(EMAIL_ENABLED=True)
    def test_email_spenta_non_parte(self):
        StockAlertSettings.objects.create(salon=self.salon, email_enabled=False, recipients=["x@parlour.it"])
        self._unload(2)
        self.assertEqual(mail.outbox, [])
        self.assertEqual(self._alerts().count(), 1)

    def test_lo_scarico_rifiutato_non_avvisa(self):
        from ninja.errors import HttpError

        with self.assertRaises(HttpError):
            self._unload(9)  # giacenza insufficiente
        self.assertFalse(self._alerts().exists())
        self.assertFalse(self._events().exists())


class StockAlertSettingsApiTests(_InventorySetup):
    def setUp(self):
        super().setUp()
        self.owner = self._member("titolare@parlour.it", owner=True)

    def _put(self, body, auth=None):
        return self.client.put(
            "/api/inventory/alert-settings", data=json.dumps(body), content_type="application/json",
            **(auth or self.owner),
        )

    def test_spente_di_serie(self):
        res = self.client.get("/api/inventory/alert-settings", **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertFalse(body["email_enabled"])
        self.assertEqual(body["recipients"], [])
        self.assertEqual(body["owner_emails"], ["titolare@parlour.it"])
        self.assertFalse(StockAlertSettings.objects.exists())

    def test_il_titolare_le_accende(self):
        res = self._put({"email_enabled": True, "recipients": [" Ordini@Parlour.it ", "ordini@parlour.it"]})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["email_enabled"])
        self.assertEqual(res.json()["recipients"], ["ordini@parlour.it"])
        row = StockAlertSettings.objects.get(salon=self.salon)
        self.assertTrue(row.email_enabled)
        self.assertTrue(ActivityLog.objects.filter(type="stock.alerts_updated").exists())

    def test_indirizzo_non_valido(self):
        res = self._put({"email_enabled": True, "recipients": ["non-una-mail"]})
        self.assertEqual(res.status_code, 422)
        self.assertFalse(StockAlertSettings.objects.exists())

    def test_solo_il_titolare(self):
        self.assertEqual(self.client.get("/api/inventory/alert-settings", **self.auth).status_code, 403)
        self.assertEqual(self._put({"email_enabled": True}, auth=self.auth).status_code, 403)
