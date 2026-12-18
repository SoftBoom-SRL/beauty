"""Profili sede negli ordini del negozio online.

L'ordine è della sede in cui si ritira, ed è lì che va la sua vendita. Per chi
è limitato ad alcune sedi, l'ordine di un'altra sede non c'è: non compare nella
lista né nel conto «da evadere», e per id risponde 404 come la vendita in cassa.
Chi non ha sedi assegnate (tutti, finché il titolare non sceglie) vede come prima.
"""

from apps.accounts.models import Membership, Role, User
from apps.core.models import Location
from common.testing import bearer

from ..models import ShopOrder
from .base import ShopTestBase, post_json


class ShopOrdersLocationAccessTests(ShopTestBase):
    def setUp(self):
        super().setUp()
        self.open_shop()
        self.l_shampoo = self.list_product(self.shampoo)
        # l'ordine nasce nella sede predefinita, il Centro (`self.location`)
        self.order = self.place_order([{"listing_id": self.l_shampoo.id, "qty": 1}])
        self.assertEqual(self.session_completed(self.order).status_code, 200)
        self.nord = Location.objects.create(salon=self.salon, name="Nord")
        user = User.objects.create_user(email="nord@theparlour.it", password="x" * 10)
        role = Role.objects.create(salon=self.salon, name="Cassa Nord", scopes=["sales"])
        Membership.objects.create(user=user, salon=self.salon, role=role).locations.set([self.nord])
        self.nord_auth = bearer(user, self.salon)

    def _list(self, auth):
        res = self.client.get("/api/shop/orders", **auth)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    # ---- senza sedi assegnate: com'era ---------------------------------------

    def test_without_locations_every_order_is_visible(self):
        data = self._list(self.cashier_auth)
        self.assertEqual((data["count"], data["open_count"]), (1, 1))
        self.assertEqual(self.client.get(f"/api/shop/orders/{self.order.id}", **self.cashier_auth).status_code, 200)

    # ---- limitata a Nord -----------------------------------------------------

    def test_orders_of_another_location_are_hidden_from_the_list(self):
        data = self._list(self.nord_auth)
        self.assertEqual((data["count"], data["open_count"], data["items"]), (0, 0, []))

    def test_an_order_of_another_location_is_404_and_stays_untouched(self):
        self.assertEqual(self.client.get(f"/api/shop/orders/{self.order.id}", **self.nord_auth).status_code, 404)
        res = post_json(self.client, f"/api/shop/orders/{self.order.id}/status", {"status": "ready"}, **self.nord_auth)
        self.assertEqual(res.status_code, 404)
        self.assertEqual(self.client.post(f"/api/shop/orders/{self.order.id}/cancel", **self.nord_auth).status_code, 404)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, ShopOrder.Status.PAID)

    def test_her_location_and_orders_without_location_are_visible(self):
        ShopOrder.objects.filter(pk=self.order.pk).update(location=None)
        self.assertEqual(self._list(self.nord_auth)["count"], 1)
        ShopOrder.objects.filter(pk=self.order.pk).update(location=self.nord)
        data = self._list(self.nord_auth)
        self.assertEqual((data["count"], data["open_count"]), (1, 1))
        res = post_json(self.client, f"/api/shop/orders/{self.order.id}/status", {"status": "ready"}, **self.nord_auth)
        self.assertEqual(res.status_code, 200, res.content)
