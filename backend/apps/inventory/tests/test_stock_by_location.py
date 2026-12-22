"""Giacenze per sede (rilievo 12): quanta merce c'è in ciascuna sede, se il titolare le accende.

Con più sedi la giacenza era una sola: il Centro con 5 tinte e Mare con 0
mostravano «5», nessun avviso diceva che a Mare era finita, una vendita a Mare
scalava la giacenza di tutti e il «Trasferimento» non spostava niente. Con
l'interruttore acceso ogni sede ha la sua giacenza e `Product.stock_qty` resta
il totale; spento (di serie) tutto è come prima.
"""

import json
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import TransactionTestCase, skipUnlessDBFeature
from ninja.errors import HttpError

from apps.accounts.models import Membership, Role, User
from apps.core.models import ActivityLog, Location, OutboxEvent, Salon
from apps.sales.models import Sale, SaleLine
from common.testing import bearer, post_json, postgres_row_locks, put_json

from .. import locations
from ..models import InventorySettings, Product, PurchaseOrder, PurchaseOrderLine, StockLevel, StockMovement, Supplier
from ..services import apply_movement, deduct_stock_for_sale, transfer_stock
from .base import _InventorySetup

D = Decimal


class _TwoLocations(_InventorySetup):
    """Il salone con il Centro (predefinita) e Mare, un titolare e chi ha il magazzino."""

    def setUp(self):
        super().setUp()
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.mare = Location.objects.create(salon=self.salon, name="Mare")
        self.owner = self._member("titolare@parlour.it", owner=True)
        self.tinta = self._product(
            "Tinta 6.0", stock_qty=D("5"), min_threshold=D("2"), package_unit="tubi",
        )

    def _mare_member(self):
        """Chi lavora a Mare: magazzino, solo la sua sede."""
        user = User.objects.create_user(email="mare@parlour.it", password="x-Segreta-1")
        role = Role.objects.create(salon=self.salon, name="Magazzino Mare", scopes=["inventory"])
        membership = Membership.objects.create(user=user, salon=self.salon, role=role)
        membership.locations.set([self.mare])
        return bearer(user, self.salon)

    def _enable(self, auth=None):
        return put_json(self.client, "/api/inventory/location-stock", {"enabled": True}, **(auth or self.owner))

    def _level(self, product, location):
        row = StockLevel.objects.filter(product=product, location=location).first()
        return row.qty if row else D("0")

    def _total(self, product):
        product.refresh_from_db()
        return product.stock_qty

    def assertSumsMatch(self):
        self.assertEqual(locations.totals_match(self.salon), [])

    def _load(self, product, qty, location=None, auth=None):
        body = {"qty": str(qty), "reason": "Carico"}
        if location is not None:
            body["location_id"] = location.id
        return self.client.post(f"/api/inventory/products/{product.id}/load", data=body, **(auth or self.auth))

    def _unload(self, product, qty, kind="internal_use", auth=None, **extra):
        return post_json(
            self.client, f"/api/inventory/products/{product.id}/unload",
            {"qty": str(qty), "kind": kind, "reason": "Prova", **extra}, **(auth or self.auth),
        )

    def _sale(self, product, qty, location=None):
        sale = Sale.objects.create(salon=self.salon, kind=Sale.Kind.POS, total=D("20.00"), location=location)
        SaleLine.objects.create(
            sale=sale, line_type="product", product=product, qty=qty, unit_price=D("10.00"), amount=D("20.00"),
        )
        deduct_stock_for_sale(sale)
        return sale


class WithoutTheSwitchTests(_TwoLocations):
    """Senza l'interruttore (ogni salone di oggi) il magazzino è quello di sempre, anche con due sedi."""

    def test_movimenti_e_risposte_come_prima(self):
        self.assertFalse(InventorySettings.objects.exists())
        self.assertFalse(locations.stock_by_location(self.salon.id))
        # la sede mandata da una dashboard nuova non conta
        self.assertEqual(self._load(self.tinta, 3, location=self.mare).status_code, 200)
        self.assertEqual(self._unload(self.tinta, 1).status_code, 200)  # senza sede: va bene
        self.assertEqual(self._total(self.tinta), D("7"))
        self.assertFalse(StockLevel.objects.exists())
        self.assertFalse(StockMovement.objects.exclude(location=None).exists())
        product = self.client.get(f"/api/inventory/products/{self.tinta.id}", **self.auth).json()
        self.assertEqual(product["stock_qty"], "7.00")
        self.assertEqual(product["stock_levels"], [])
        moves = self.client.get("/api/inventory/movements", **self.auth).json()["items"]
        self.assertEqual({m["location_id"] for m in moves}, {None})
        self.assertEqual(
            list(ActivityLog.objects.filter(type__in=["stock.loaded", "stock.unloaded"]).order_by("id")
                 .values_list("summary", flat=True)),
            ["Carico Tinta 6.0: +3", "Scarico Tinta 6.0: -1 (internal_use)"],
        )
        self.assertEqual(self.client.get("/api/inventory/location-stock", **self.auth).json()["enabled"], False)

    def test_il_trasferimento_scarica_come_sempre(self):
        res = self._unload(self.tinta, 2, kind="transfer", location_id=self.centro.id, to_location_id=self.mare.id)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self._total(self.tinta), D("3"))
        self.assertEqual(StockMovement.objects.get().qty, D("-2"))

    def test_la_vendita_di_una_sede_scala_il_totale(self):
        self._sale(self.tinta, 2, location=self.mare)
        self.assertEqual(self._total(self.tinta), D("3"))
        self.assertIsNone(StockMovement.objects.get().location_id)
        log = ActivityLog.objects.get(type="stock.sold")
        self.assertEqual(log.summary, "Scarico da vendita: Tinta 6.0 ×2")
        self.assertIsNone(log.location_id)

    def test_avviso_di_sempre(self):
        apply_movement(self.tinta, kind="internal_use", qty=-3, location=self.mare)
        alert = ActivityLog.objects.get(type="stock.low")
        self.assertEqual(alert.summary, "Sotto scorta: Tinta 6.0 (2 tubi, minimo 2)")
        self.assertIsNone(alert.location_id)
        event = OutboxEvent.objects.get(event_type="stock.low")
        self.assertNotIn("location", event.payload)
        self.assertEqual(event.payload["stock_qty"], 2.0)

    def test_soglie_e_trasferimenti_per_sede_rispondono_422(self):
        res = put_json(
            self.client, f"/api/inventory/products/{self.tinta.id}/stock-levels/{self.mare.id}",
            {"min_threshold": "1"}, **self.auth,
        )
        self.assertEqual(res.status_code, 422)
        with self.assertRaises(HttpError):
            transfer_stock(self.tinta, self.centro, self.mare, 1)


class SwitchTests(_TwoLocations):
    def test_solo_il_titolare_e_solo_con_piu_sedi(self):
        self.assertEqual(self._enable(auth=self.auth).status_code, 403)
        self.mare.delete()
        res = self._enable()
        self.assertEqual(res.status_code, 422)
        self.assertIn("più di una sede", res.json()["detail"])
        self.assertFalse(locations.stock_by_location(self.salon.id))

    def test_accendere_mette_la_giacenza_di_oggi_nella_sede_predefinita(self):
        crema = self._product("Crema", stock_qty=D("0"))
        spenta = self._product("Vecchia lacca", stock_qty=D("4"), active=False)
        before = list(Product.objects.order_by("id").values_list("id", "stock_qty", "updated_at"))
        res = self._enable()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json(), {"enabled": True, "locations_count": 2, "default_location_id": self.centro.id})
        # i prodotti non si riscrivono: nascono solo le righe per sede
        self.assertEqual(list(Product.objects.order_by("id").values_list("id", "stock_qty", "updated_at")), before)
        self.assertEqual(self._level(self.tinta, self.centro), D("5"))
        self.assertEqual(self._level(spenta, self.centro), D("4"))
        self.assertFalse(StockLevel.objects.filter(product=crema).exists())
        self.assertFalse(StockLevel.objects.filter(location=self.mare).exists())
        self.assertSumsMatch()
        self.assertTrue(ActivityLog.objects.filter(type="stock.by_location_enabled").exists())
        # una seconda volta non cambia niente
        self.assertEqual(self._enable().status_code, 200)
        self.assertEqual(StockLevel.objects.count(), 2)

    def test_spegnere_tiene_il_totale(self):
        self._enable()
        self.assertEqual(self._load(self.tinta, 3, location=self.mare).status_code, 200)
        put_json(self.client, f"/api/inventory/products/{self.tinta.id}/stock-levels/{self.mare.id}",
                 {"min_threshold": "1"}, **self.owner)
        self.assertEqual(put_json(self.client, "/api/inventory/location-stock", {"enabled": False}, **self.auth).status_code, 403)
        res = put_json(self.client, "/api/inventory/location-stock", {"enabled": False}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(res.json()["enabled"])
        self.assertEqual(self._total(self.tinta), D("8"))
        self.assertFalse(StockLevel.objects.exists())
        # lo storico tiene la sede su cui è stato fatto
        self.assertEqual(StockMovement.objects.get(kind="load").location_id, self.mare.id)
        # e i movimenti tornano quelli di sempre
        self.assertEqual(self._unload(self.tinta, 1).status_code, 200)
        self.assertEqual(self._total(self.tinta), D("7"))
        self.assertFalse(StockLevel.objects.exists())


class MovementsTests(_TwoLocations):
    def setUp(self):
        super().setUp()
        self.assertEqual(self._enable().status_code, 200)

    def test_i_movimenti_a_mano_chiedono_la_sede(self):
        res = self._load(self.tinta, 3)
        self.assertEqual(res.status_code, 422)
        self.assertIn("sede", res.json()["detail"])
        self.assertEqual(self._unload(self.tinta, 1).status_code, 422)
        self.assertEqual(self._total(self.tinta), D("5"))

    def test_carico_e_scarico_nella_sede(self):
        res = self._load(self.tinta, 3, location=self.mare)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location_id"], self.mare.id)
        self.assertEqual(res.json()["location_name"], "Mare")
        self.assertEqual(self._level(self.tinta, self.mare), D("3"))
        self.assertEqual(self._total(self.tinta), D("8"))
        # il totale basterebbe, la sede no
        res = self._unload(self.tinta, 4, location_id=self.mare.id)
        self.assertEqual(res.status_code, 422)
        self.assertIn("Giacenza insufficiente a Mare", res.json()["detail"])
        self.assertEqual(self._unload(self.tinta, 2, location_id=self.mare.id).status_code, 200)
        self.assertEqual(self._level(self.tinta, self.mare), D("1"))
        self.assertEqual(self._total(self.tinta), D("6"))
        self.assertIn("Carico Tinta 6.0: +3 a Mare", ActivityLog.objects.filter(type="stock.loaded").values_list("summary", flat=True))
        self.assertSumsMatch()

    def test_la_vendita_scarica_dalla_sua_sede(self):
        self._load(self.tinta, 3, location=self.mare)
        sale = self._sale(self.tinta, 2, location=self.mare)
        self.assertEqual(self._level(self.tinta, self.mare), D("1"))
        self.assertEqual(self._level(self.tinta, self.centro), D("5"))
        self.assertEqual(self._total(self.tinta), D("6"))
        self.assertEqual(sale.stock_movements.get().location_id, self.mare.id)
        log = ActivityLog.objects.get(type="stock.sold")
        self.assertEqual(log.summary, "Scarico da vendita a Mare: Tinta 6.0 ×2")
        self.assertEqual(log.location_id, self.mare.id)
        # senza sede la vendita scarica dalla predefinita
        self._sale(self.tinta, 1)
        self.assertEqual(self._level(self.tinta, self.centro), D("4"))
        self.assertSumsMatch()

    def test_la_vendita_a_mare_senza_merce_a_mare_si_ferma(self):
        with self.assertRaises(HttpError) as raised:
            self._sale(self.tinta, 1, location=self.mare)
        self.assertIn("Mare", str(raised.exception))

    def test_l_annullo_della_vendita_rimette_la_merce_nella_sua_sede(self):
        from apps.sales.voiding import _restock

        self._load(self.tinta, 3, location=self.mare)
        sale = self._sale(self.tinta, 2, location=self.mare)
        _restock(sale, None)
        self.assertEqual(self._level(self.tinta, self.mare), D("3"))
        self.assertEqual(self._level(self.tinta, self.centro), D("5"))
        self.assertSumsMatch()

    def test_annullo_e_rimborso_bloccano_i_prodotti_in_ordine_di_id(self):
        """Il ritorno a magazzino (annullo, rimborso di un altro giorno) prende i
        prodotti in ordine di id, come la vendita e l'accensione (vedi locations.py).

        Prendeva i movimenti dal più recente: la lacca prima della tinta, mentre
        una vendita al banco delle stesse due teneva la tinta e aspettava la
        lacca. Su PostgreSQL l'una aspettava l'altra (deadlock, un 500).
        """
        import datetime as dt

        from apps.sales.voiding import _restock

        lacca = self._product("Lacca")
        self.assertEqual(self._load(lacca, 5, location=self.centro).status_code, 200)
        self.assertLess(self.tinta.id, lacca.id)
        sale = Sale.objects.create(salon=self.salon, kind=Sale.Kind.POS, total=D("20.00"))
        for product in (self.tinta, lacca):
            SaleLine.objects.create(sale=sale, line_type="product", product=product, qty=1,
                                    unit_price=D("10.00"), amount=D("10.00"))
        deduct_stock_for_sale(sale)
        # il movimento della lacca è il più recente: nell'ordine di serie viene prima
        first = StockMovement.objects.get(sale=sale, product=self.tinta).created_at
        StockMovement.objects.filter(sale=sale, product=lacca).update(created_at=first + dt.timedelta(seconds=1))
        with mock.patch("apps.inventory.services.apply_movement", wraps=apply_movement) as spy:
            _restock(sale, None)
        self.assertEqual([call.args[0].id for call in spy.call_args_list], [self.tinta.id, lacca.id])
        self.assertEqual(self._total(self.tinta), D("5"))
        self.assertEqual(self._total(lacca), D("5"))

    def test_ricezione_ordine_e_carico_csv_nella_sede(self):
        order = PurchaseOrder.objects.create(salon=self.salon, supplier=self.sup_a, status=PurchaseOrder.Status.SENT)
        line = PurchaseOrderLine.objects.create(order=order, product=self.tinta, qty_ordered=D("4"))
        url = f"/api/inventory/orders/{order.id}/receive"
        res = post_json(self.client, url, {"lines": [{"id": line.id, "qty_received": "4"}]}, **self.auth)
        self.assertEqual(res.status_code, 422)
        res = post_json(self.client, url, {"lines": [{"id": line.id, "qty_received": "4"}], "location_id": self.mare.id}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self._level(self.tinta, self.mare), D("4"))
        res = self.client.post(
            "/api/inventory/load-csv", data=json.dumps({"rows": [{"product_id": self.tinta.id, "qty": "2"}]}),
            content_type="application/json", **self.auth,
        )
        self.assertEqual(res.status_code, 422)
        res = self.client.post(
            "/api/inventory/load-csv",
            data=json.dumps({"rows": [{"product_id": self.tinta.id, "qty": "2"}], "location_id": self.mare.id}),
            content_type="application/json", **self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self._level(self.tinta, self.mare), D("6"))
        self.assertEqual(self._total(self.tinta), D("11"))
        self.assertSumsMatch()

    def test_il_trasferimento_sposta_senza_cambiare_il_totale(self):
        res = self._unload(self.tinta, 2, kind="transfer", location_id=self.centro.id, to_location_id=self.mare.id)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(D(res.json()["qty"]), D("-2"))  # il movimento in uscita
        self.assertEqual(self._total(self.tinta), D("5"))
        self.assertEqual(self._level(self.tinta, self.centro), D("3"))
        self.assertEqual(self._level(self.tinta, self.mare), D("2"))
        moves = StockMovement.objects.filter(kind="transfer").order_by("qty")
        self.assertEqual([(m.qty, m.location_id) for m in moves], [(D("-2"), self.centro.id), (D("2"), self.mare.id)])
        self.assertEqual(moves[0].reason, "Prova")
        log = ActivityLog.objects.get(type="stock.transferred")
        self.assertEqual(log.summary, "Trasferimento Tinta 6.0: 2 da Centro a Mare")
        self.assertSumsMatch()

    def test_trasferimento_impossibile(self):
        cases = [
            ({"location_id": self.centro.id}, "arrivo"),  # manca l'arrivo
            ({"location_id": self.centro.id, "to_location_id": self.centro.id}, "diversa"),
        ]
        for extra, words in cases:
            res = self._unload(self.tinta, 1, kind="transfer", **extra)
            self.assertEqual(res.status_code, 422, extra)
            self.assertIn(words, res.json()["detail"])
        res = self._unload(self.tinta, 9, kind="transfer", location_id=self.centro.id, to_location_id=self.mare.id)
        self.assertEqual(res.status_code, 422)
        self.assertIn("Giacenza insufficiente a Centro", res.json()["detail"])
        self.assertFalse(StockMovement.objects.exists())
        self.assertEqual(self._level(self.tinta, self.centro), D("5"))


class AlertsByLocationTests(_TwoLocations):
    def setUp(self):
        super().setUp()
        self.assertEqual(self._enable().status_code, 200)

    def _alerts(self):
        return ActivityLog.objects.filter(type="stock.low").order_by("id")

    def test_la_sede_che_scende_alla_sua_scorta_avvisa_con_la_sede(self):
        transfer_stock(self.tinta, self.centro, self.mare, 3)  # Centro 2, Mare 3: il Centro scende alla soglia 2
        put_json(self.client, f"/api/inventory/products/{self.tinta.id}/stock-levels/{self.mare.id}",
                 {"min_threshold": "1"}, **self.owner)
        self.assertEqual(self._alerts().count(), 1)
        self.assertEqual(self._alerts()[0].summary, "Sotto scorta a Centro: Tinta 6.0 (2 tubi, minimo 2)")
        apply_movement(self.tinta, kind="internal_use", qty=-1, location=self.mare)  # 3 → 2: sopra 1
        self.assertEqual(self._alerts().count(), 1)
        movement = apply_movement(self.tinta, kind="internal_use", qty=-1, location=self.mare)  # 2 → 1
        alert = self._alerts().last()
        self.assertEqual(alert.summary, "Sotto scorta a Mare: Tinta 6.0 (1 tubi, minimo 1)")
        self.assertEqual(alert.location_id, self.mare.id)
        event = OutboxEvent.objects.filter(event_type="stock.low").order_by("id").last()
        self.assertEqual(event.payload["location"], {"id": self.mare.id, "name": "Mare"})
        self.assertEqual(event.payload["stock_qty"], 1.0)
        self.assertEqual(event.payload["min_threshold"], 1.0)
        self.assertEqual(event.payload["total_stock_qty"], 3.0)
        self.assertEqual(event.payload["movement_id"], movement.id)

    def test_un_movimento_un_avviso(self):
        # tutto al Centro: scendendo a 2 scendono insieme la sede e il totale
        apply_movement(self.tinta, kind="internal_use", qty=-3, location=self.centro)
        self.assertEqual([a.summary for a in self._alerts()], ["Sotto scorta a Centro: Tinta 6.0 (2 tubi, minimo 2)"])
        self.assertEqual(OutboxEvent.objects.filter(event_type="stock.low").count(), 1)

    def test_il_totale_avvisa_ancora_quando_la_sede_era_gia_sotto(self):
        transfer_stock(self.tinta, self.centro, self.mare, 2)  # Centro 3, Mare 2 (già alla soglia di Mare)
        apply_movement(self.tinta, kind="internal_use", qty=-1, location=self.centro)  # Centro 2: avviso del Centro
        self._alerts().delete()
        apply_movement(self.tinta, kind="internal_use", qty=-1, location=self.mare)  # Mare 2→1 (già sotto); totale 4→3
        self.assertFalse(self._alerts().exists())
        apply_movement(self.tinta, kind="internal_use", qty=-1, location=self.mare)  # totale 3→2: alla soglia
        self.assertEqual([a.summary for a in self._alerts()], ["Sotto scorta: Tinta 6.0 (2 tubi, minimo 2)"])


class LocationProfileTests(_TwoLocations):
    """Chi è limitato a Mare vede e muove solo la giacenza di Mare; il totale lo vede (è del salone)."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self._enable().status_code, 200)
        self.mare_auth = self._mare_member()

    def test_vede_solo_la_sua_sede(self):
        transfer_stock(self.tinta, self.centro, self.mare, 1)
        product = self.client.get(f"/api/inventory/products/{self.tinta.id}", **self.mare_auth).json()
        self.assertEqual(product["stock_qty"], "5.00")
        self.assertEqual([(lvl["location_name"], lvl["qty"]) for lvl in product["stock_levels"]], [("Mare", "1.00")])
        owner_view = self.client.get(f"/api/inventory/products/{self.tinta.id}", **self.owner).json()
        self.assertEqual([lvl["location_name"] for lvl in owner_view["stock_levels"]], ["Centro", "Mare"])
        moves = self.client.get("/api/inventory/movements", **self.mare_auth).json()["items"]
        self.assertEqual([(m["location_name"], m["qty"]) for m in moves], [("Mare", "1.00")])
        self.assertEqual(self.client.get("/api/inventory/movements", {"location_id": self.centro.id}, **self.mare_auth).status_code, 403)

    def test_muove_solo_la_sua_sede(self):
        self.assertEqual(self._load(self.tinta, 1, location=self.centro, auth=self.mare_auth).status_code, 403)
        self.assertEqual(self._load(self.tinta, 1, location=self.mare, auth=self.mare_auth).status_code, 200)
        res = self._unload(self.tinta, 1, kind="transfer", auth=self.mare_auth,
                           location_id=self.mare.id, to_location_id=self.centro.id)
        self.assertEqual(res.status_code, 403)
        res = put_json(self.client, f"/api/inventory/products/{self.tinta.id}/stock-levels/{self.centro.id}",
                       {"min_threshold": "3"}, **self.mare_auth)
        self.assertEqual(res.status_code, 403)
        self.assertEqual(self.client.get("/api/inventory/products", {"location_id": self.centro.id}, **self.mare_auth).status_code, 403)
        self.assertSumsMatch()


class ProductListByLocationTests(_TwoLocations):
    def test_sotto_soglia_nella_sede(self):
        shampoo = self._product("Shampoo", stock_qty=D("6"), min_threshold=D("1"))
        self._enable()
        transfer_stock(shampoo, self.centro, self.mare, 3)
        put_json(self.client, f"/api/inventory/products/{shampoo.id}/stock-levels/{self.mare.id}",
                 {"min_threshold": "4"}, **self.owner)

        def names(**params):
            res = self.client.get("/api/inventory/products", params, **self.auth)
            self.assertEqual(res.status_code, 200, res.content)
            return [p["name"] for p in res.json()["items"]]

        # a Mare: la tinta non c'è (0 ≤ 2), lo shampoo è sotto la soglia della sede (3 ≤ 4)
        self.assertEqual(names(location_id=self.mare.id, stock_state="low"), ["Shampoo", "Tinta 6.0"])
        # al Centro nessuno dei due
        self.assertEqual(names(location_id=self.centro.id, stock_state="low"), [])
        # sul totale come sempre
        self.assertEqual(names(stock_state="low"), [])
        mare = next(lvl for lvl in self.client.get(f"/api/inventory/products/{shampoo.id}", **self.auth).json()["stock_levels"]
                    if lvl["location_id"] == self.mare.id)
        self.assertEqual((mare["qty"], mare["min_threshold"], mare["stock_state"]), ("3.00", "4.00", "low"))

    def test_la_soglia_della_sede_si_scrive_e_si_toglie(self):
        self._enable()
        url = f"/api/inventory/products/{self.tinta.id}/stock-levels/{self.mare.id}"
        self.assertEqual(put_json(self.client, url, {}, **self.auth).status_code, 422)  # il campo va mandato
        self.assertEqual(put_json(self.client, url, {"min_threshold": "-1"}, **self.auth).status_code, 422)
        res = put_json(self.client, url, {"min_threshold": "3"}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        mare = [lvl for lvl in res.json()["stock_levels"] if lvl["location_id"] == self.mare.id][0]
        self.assertEqual((mare["qty"], mare["min_threshold"], mare["stock_state"]), ("0.00", "3.00", "low"))
        self.assertEqual(self._total(self.tinta), D("5"))  # la soglia non tocca la giacenza
        res = put_json(self.client, url, {"min_threshold": None}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIsNone(StockLevel.objects.get(product=self.tinta, location=self.mare).min_threshold)


class DeletedLocationTests(_TwoLocations):
    def test_la_merce_della_sede_eliminata_passa_alla_predefinita(self):
        self._enable()
        transfer_stock(self.tinta, self.centro, self.mare, 2)
        self.mare.delete()
        self.assertEqual(self._level(self.tinta, self.centro), D("5"))
        self.assertEqual(self._total(self.tinta), D("5"))
        self.assertSumsMatch()
        log = ActivityLog.objects.filter(type="stock.transferred").order_by("id").last()
        self.assertIn("Sede Mare eliminata", log.summary)
        # lo storico resta: i movimenti di Mare restano senza sede
        self.assertEqual(StockMovement.objects.filter(location=None).count(), 2)

    def test_la_merce_della_sede_chiusa_passa_alla_predefinita(self):
        """Una sede con dei movimenti non si elimina, si chiude (08-01 della revisione del 22/12/2026)."""
        self._enable()
        transfer_stock(self.tinta, self.centro, self.mare, 2)
        res = self.client.delete(f"/api/core/locations/{self.mare.id}", **self.owner)
        self.assertEqual(res.json(), {"ok": True, "closed": True}, res.content)
        self.assertEqual(self._level(self.tinta, self.centro), D("5"))
        self.assertSumsMatch()
        log = ActivityLog.objects.filter(type="stock.transferred").order_by("id").last()
        self.assertIn("Sede Mare chiusa", log.summary)
        # i movimenti di Mare restano di Mare, e la sua riga vuota non si mostra più
        self.assertEqual(StockMovement.objects.filter(location=self.mare).count(), 2)
        product = self.client.get(f"/api/inventory/products/{self.tinta.id}", **self.owner).json()
        self.assertEqual([level["location_name"] for level in product["stock_levels"]], ["Centro"])
        # il reso di una vecchia vendita di Mare rientra dove adesso c'è la merce
        self.mare.refresh_from_db()
        apply_movement(self.tinta, kind="load", qty=1, location=self.mare)
        self.assertEqual(self._level(self.tinta, self.centro), D("6"))
        self.assertSumsMatch()

    def test_dall_admin_si_escludono_le_sedi_eliminate_insieme(self):
        with mock.patch("apps.inventory.signals.move_out_of_deleted_location") as moved:
            Location.objects.filter(pk=self.mare.pk).delete()
        moved.assert_called_once()
        self.assertEqual(moved.call_args.kwargs["deleting"], {self.mare.pk})

    def test_se_va_via_il_salone_non_si_sposta_niente(self):
        from ..signals import location_pre_delete

        with mock.patch("apps.inventory.signals.move_out_of_deleted_location") as moved:
            location_pre_delete(Location, self.mare, origin=self.salon)
            location_pre_delete(Location, self.mare, origin=self.mare)
        moved.assert_called_once_with(self.mare, deleting={self.mare.pk})


class PostgresLockQueriesTests(_TwoLocations):
    def test_le_query_con_lock_vanno_su_postgresql(self):
        with postgres_row_locks():
            self.assertEqual(self._enable().status_code, 200)
            self.assertEqual(self._load(self.tinta, 2, location=self.mare).status_code, 200)
            transfer_stock(self.tinta, self.centro, self.mare, 1)
            self._sale(self.tinta, 1, location=self.mare)
            self.assertEqual(put_json(self.client, "/api/inventory/location-stock", {"enabled": False}, **self.owner).status_code, 200)
        self.assertEqual(self._total(self.tinta), D("6"))


@skipUnlessDBFeature("has_select_for_update")
class ConcurrencyTests(TransactionTestCase):
    """Su PostgreSQL: un movimento in corso mentre il titolare accende le giacenze per sede.

    Il movimento o è già nella giacenza copiata nella sede predefinita, o vede
    l'interruttore acceso e scrive anche la riga della sede: mai perso fra il
    totale e le righe. Con due postazioni vere (due connessioni).
    """

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.mare = Location.objects.create(salon=self.salon, name="Mare")
        supplier = Supplier.objects.create(salon=self.salon, name="Davines")
        self.tinta = Product.objects.create(salon=self.salon, name="Tinta", supplier=supplier, stock_qty=D("10"))
        self.lacca = Product.objects.create(salon=self.salon, name="Lacca", supplier=supplier, stock_qty=D("10"))

    def _in_thread(self, fn):
        import threading

        errors = []

        def run():
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 — il test lo riporta
                errors.append(exc)
            finally:
                connection.close()

        thread = threading.Thread(target=run)
        thread.start()
        return thread, errors

    def test_il_movimento_che_arriva_durante_l_accensione_va_nella_sede(self):
        import threading

        arrived, go = threading.Event(), threading.Event()
        real_bulk = StockLevel.objects.bulk_create

        def bulk_then_wait(*args, **kwargs):
            out = real_bulk(*args, **kwargs)
            arrived.set()  # i prodotti sono bloccati, le righe scritte, l'interruttore non ancora
            go.wait(10)
            return out

        with mock.patch.object(StockLevel.objects, "bulk_create", side_effect=bulk_then_wait) as bulk:
            enabling, enable_errors = self._in_thread(lambda: locations.enable(self.salon))
            self.assertTrue(arrived.wait(10))
            sale_done = threading.Event()

            def sell():
                apply_movement(self.tinta, kind="sale", qty=-3)
                sale_done.set()

            selling, sale_errors = self._in_thread(sell)
            self.assertFalse(sale_done.wait(0.5))  # aspetta il lock del prodotto
            go.set()
            enabling.join(10)
            selling.join(10)
        bulk.assert_called_once()
        self.assertEqual(enable_errors + sale_errors, [])
        self.tinta.refresh_from_db()
        self.assertEqual(self.tinta.stock_qty, D("7"))
        self.assertEqual(StockLevel.objects.get(product=self.tinta, location=self.centro).qty, D("7"))
        self.assertEqual(StockMovement.objects.get().location_id, self.centro.id)
        self.assertEqual(locations.totals_match(self.salon), [])

    def test_il_movimento_iniziato_prima_dell_accensione_entra_nella_giacenza_copiata(self):
        import threading

        arrived, go = threading.Event(), threading.Event()
        real_create = StockMovement.objects.create

        def create_then_wait(*args, **kwargs):
            out = real_create(*args, **kwargs)
            arrived.set()  # il prodotto è bloccato dal movimento, l'interruttore era spento
            go.wait(10)
            return out

        with mock.patch.object(StockMovement.objects, "create", side_effect=create_then_wait) as create:
            selling, sale_errors = self._in_thread(lambda: apply_movement(self.tinta, kind="sale", qty=-3))
            self.assertTrue(arrived.wait(10))
            enabled = threading.Event()

            def enable():
                locations.enable(self.salon)
                enabled.set()

            enabling, enable_errors = self._in_thread(enable)
            self.assertFalse(enabled.wait(0.5))  # aspetta il lock del prodotto
            go.set()
            selling.join(10)
            enabling.join(10)
        create.assert_called_once()
        self.assertEqual(enable_errors + sale_errors, [])
        self.assertIsNone(StockMovement.objects.get().location_id)
        self.assertEqual(StockLevel.objects.get(product=self.tinta, location=self.centro).qty, D("7"))
        self.assertEqual(locations.totals_match(self.salon), [])

    def test_vendita_di_due_prodotti_e_accensione_non_si_bloccano_a_vicenda(self):
        """La vendita blocca i suoi prodotti in ordine di id come l'accensione: niente deadlock."""
        import threading

        sale = Sale.objects.create(salon=self.salon, kind=Sale.Kind.POS, total=D("20.00"))
        # le righe in ordine inverso agli id dei prodotti
        for product in (self.lacca, self.tinta):
            SaleLine.objects.create(sale=sale, line_type="product", product=product, qty=1,
                                    unit_price=D("10.00"), amount=D("10.00"))
        arrived, go = threading.Event(), threading.Event()
        real_create = StockMovement.objects.create

        def create_then_wait(*args, **kwargs):
            out = real_create(*args, **kwargs)
            if not arrived.is_set():
                arrived.set()  # primo scarico fatto: la vendita tiene già tutti e due i prodotti
                go.wait(10)
            return out

        def sell():
            from django.db import transaction

            with transaction.atomic():
                deduct_stock_for_sale(Sale.objects.get(pk=sale.pk))

        enabled = threading.Event()

        def enable():
            locations.enable(self.salon)
            enabled.set()

        with mock.patch.object(StockMovement.objects, "create", side_effect=create_then_wait):
            selling, sale_errors = self._in_thread(sell)
            self.assertTrue(arrived.wait(10))
            enabling, enable_errors = self._in_thread(enable)
            # l'accensione si ferma sui prodotti della vendita (senza l'ordine di
            # id avrebbe preso la tinta e aspettato la lacca, e la vendita la tinta)
            self.assertFalse(enabled.wait(0.5))
            go.set()
            selling.join(15)
            enabling.join(15)
        self.assertEqual(enable_errors + sale_errors, [])
        self.assertEqual(locations.totals_match(self.salon), [])
        self.assertEqual(StockLevel.objects.get(product=self.tinta, location=self.centro).qty, D("9"))
