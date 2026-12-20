"""Il negozio online con le giacenze per sede (rilievo 12): vende la merce della sede di ritiro.

L'ordine va alla sede predefinita (ritiro, e la vendita del pagamento):
con le giacenze per sede accese la vetrina e il controllo al pagamento devono
guardare la merce di quella sede, non il totale del salone. Altrimenti la
cliente pagava pezzi che stavano a Mare, e la vendita del pagamento si
rifiutava («Giacenza insufficiente a Centro»): ordine pagato senza vendita.
Senza l'interruttore la vetrina vende il totale, come sempre.
"""

from decimal import Decimal
from unittest.mock import patch

from apps.core.models import Location
from apps.inventory import locations
from apps.inventory.models import StockLevel
from apps.inventory.services import transfer_stock
from apps.sales.models import Sale

from ..models import ShopOrder
from .base import PATCH_REFUND, ShopTestBase, put_json


class ShopStockByLocationTests(ShopTestBase):
    def setUp(self):
        super().setUp()
        self.mare = Location.objects.create(salon=self.salon, name="Mare", address="Lungomare 4")
        self.open_shop()
        self.l_shampoo = self.list_product(self.shampoo)

    def _showcase(self):
        res = self.client.get("/api/shop/public/products?salon=the-parlour")
        self.assertEqual(res.status_code, 200, res.content)
        return {row["id"]: row for row in res.json()}

    def _dashboard_stock(self):
        """La colonna «Giacenza» di Negozio online → Vetrina, dall'elenco e dalla modifica di una riga."""
        res = self.client.get("/api/shop/listings", **self.cashier_auth)
        self.assertEqual(res.status_code, 200, res.content)
        [row] = res.json()
        res = put_json(self.client, f"/api/shop/listings/{self.l_shampoo.id}", {"title_it": "Shampoo"},
                       **self.cashier_auth)
        self.assertEqual(res.status_code, 200, res.content)
        return Decimal(row["stock_qty"]), Decimal(res.json()["stock_qty"])

    def test_senza_interruttore_la_vetrina_vende_il_totale(self):
        self.assertEqual(self._showcase()[self.l_shampoo.id]["max_qty"], 5)
        self.assertEqual(self._dashboard_stock(), (Decimal("5"), Decimal("5")))
        self.assertFalse(StockLevel.objects.exists())

    def test_la_giacenza_della_vetrina_in_dashboard_e_quella_della_sede_che_vende(self):
        """In dashboard la vetrina diceva «Giacenza 5» (il totale del salone) mentre la cliente
        poteva ordinarne 1: gli altri 4 stanno a Mare, e l'ordine online scarica dal Centro."""
        locations.enable(self.salon)
        transfer_stock(self.shampoo, self.location, self.mare, 4)  # Centro 1, Mare 4: totale 5
        self.assertEqual(self.stock(self.shampoo), Decimal("5"))
        self.assertEqual(self._dashboard_stock(), (Decimal("1"), Decimal("1")))
        self.assertEqual(self._showcase()[self.l_shampoo.id]["max_qty"], 1)

    def test_la_vetrina_e_il_carrello_guardano_la_sede_di_ritiro(self):
        locations.enable(self.salon)
        transfer_stock(self.shampoo, self.location, self.mare, 4)  # Centro 1, Mare 4: totale 5
        self.assertEqual(self._showcase()[self.l_shampoo.id]["max_qty"], 1)
        res = self.checkout([{"listing_id": self.l_shampoo.id, "qty": 2}])
        self.assertEqual(res.status_code, 409)
        self.assertIn("ne restano 1", res.json()["detail"])

        order = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}])
        self.assertEqual(self.session_completed(order).status_code, 200)
        sale = Sale.objects.get()
        self.assertEqual(sale.location_id, self.location.id)
        self.assertEqual(StockLevel.objects.get(product=self.shampoo, location=self.location).qty, Decimal("0"))
        self.assertEqual(StockLevel.objects.get(product=self.shampoo, location=self.mare).qty, Decimal("4"))
        self.assertEqual(self.stock(self.shampoo), Decimal("4"))

    def test_la_merce_spostata_dopo_l_ordine_si_rimborsa_al_pagamento(self):
        locations.enable(self.salon)
        order = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 2}])
        transfer_stock(self.shampoo, self.location, self.mare, 4)  # al Centro ne resta 1, il totale è 5
        with patch(PATCH_REFUND, return_value={"id": "re_1", "status": "succeeded"}) as refund:
            self.assertEqual(self.session_completed(order).status_code, 200)
        refund.assert_called_once()
        order.refresh_from_db()
        self.assertEqual(order.status, ShopOrder.Status.REFUNDED)
        self.assertEqual(order.cancel_reason, "out_of_stock")
        self.assertFalse(Sale.objects.exists())
        self.assertEqual(self.stock(self.shampoo), Decimal("5"))
