"""Vetrina: i prodotti del magazzino messi in vendita online (una sola giacenza, quella del magazzino)."""

import shutil
import tempfile
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from apps.core.models import ActivityLog
from apps.inventory.models import Product

from ..models import ShopListing
from .base import ShopTestBase, post_json, put_json

# Un PNG di un pixel: abbastanza per l'ImageField.
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15"
    b"\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


class ListingTests(ShopTestBase):
    def test_list_product_in_showcase(self):
        res = post_json(self.client, "/api/shop/listings", {
            "product_id": self.shampoo.id, "description_it": "Per capelli secchi",
        }, **self.cashier_auth)
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        # Prezzo online vuoto = prezzo di vendita del prodotto; giacenza del magazzino.
        self.assertEqual(Decimal(data["price"]), Decimal("18.50"))
        self.assertIsNone(data["online_price"])
        self.assertEqual(Decimal(data["stock_qty"]), Decimal("5"))
        self.assertEqual(data["product_name"], "Shampoo nutriente")
        self.assertTrue(ActivityLog.objects.filter(salon=self.salon, type="shop.listing_created").exists())

    def test_same_product_twice_is_409(self):
        self.list_product(self.shampoo)
        res = post_json(self.client, "/api/shop/listings", {"product_id": self.shampoo.id}, **self.cashier_auth)
        self.assertEqual(res.status_code, 409)

    def test_internal_use_product_is_refused(self):
        dye = self.make_product("Tinta 7.3", "9.00", stock=10, usage=Product.Usage.INTERNAL)
        res = post_json(self.client, "/api/shop/listings", {"product_id": dye.id}, **self.cashier_auth)
        self.assertEqual(res.status_code, 400)
        self.assertFalse(ShopListing.objects.exists())

    def test_product_of_another_salon_is_404(self):
        from apps.core.models import Salon
        from apps.inventory.models import Supplier

        other = Salon.objects.create(name="Altro", slug="altro")
        foreign = Product.objects.create(
            salon=other, name="Altrui", supplier=Supplier.objects.create(salon=other, name="F"),
        )
        res = post_json(self.client, "/api/shop/listings", {"product_id": foreign.id}, **self.cashier_auth)
        self.assertEqual(res.status_code, 404)

    def test_needs_sales_scope(self):
        res = post_json(self.client, "/api/shop/listings", {"product_id": self.shampoo.id}, **self.stylist_auth)
        self.assertEqual(res.status_code, 403)
        self.assertEqual(self.client.get("/api/shop/listings", **self.stylist_auth).status_code, 403)

    def test_update_price_and_back_to_product_price(self):
        listing = self.list_product(self.shampoo)
        url = f"/api/shop/listings/{listing.id}"
        res = put_json(self.client, url, {"online_price": "16.90", "title_it": "Shampoo"}, **self.cashier_auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Decimal(res.json()["price"]), Decimal("16.90"))
        res = put_json(self.client, url, {"online_price": None}, **self.cashier_auth)
        self.assertEqual(Decimal(res.json()["price"]), Decimal("18.50"))
        listing.refresh_from_db()
        self.assertEqual(listing.title_it, "Shampoo")  # non mandato: resta

    def test_delete_keeps_product(self):
        listing = self.list_product(self.shampoo)
        res = self.client.delete(f"/api/shop/listings/{listing.id}", **self.cashier_auth)
        self.assertEqual(res.status_code, 200)
        self.assertFalse(ShopListing.objects.exists())
        self.assertTrue(Product.objects.filter(pk=self.shampoo.pk).exists())

    def test_image_upload_validated(self):
        tmp = tempfile.mkdtemp(prefix="youty-test-shop-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=tmp)
        override.enable()
        self.addCleanup(override.disable)
        listing = self.list_product(self.shampoo)
        url = f"/api/shop/listings/{listing.id}/image"
        bad = SimpleUploadedFile("evil.html", b"<script>", content_type="image/png")
        self.assertEqual(self.client.post(url, {"image": bad}, **self.cashier_auth).status_code, 400)
        good = SimpleUploadedFile("foto.png", PNG, content_type="image/png")
        res = self.client.post(url, {"image": good}, **self.cashier_auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["image_url"].endswith(".png"))
        listing.refresh_from_db()
        self.assertNotIn("foto", listing.image.name)  # nome generato dal server

    def test_showcase_for_inventory_badge(self):
        """Il Magazzino segna i prodotti in vetrina: lo legge chiunque dello staff, solo id."""
        self.list_product(self.shampoo)
        self.list_product(self.mask, active=False)
        res = self.client.get("/api/shop/showcase", **self.stylist_auth)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"enabled": False, "product_ids": [self.shampoo.id]})
