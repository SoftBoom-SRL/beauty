"""Listino per sede, cabine per sede e aggiuntivi che allungano: il catalogo.

Scenario: un salone con due sedi fa pagare lo stesso taglio 35 € in centro e
30 € in periferia, e il laser c'è solo in una delle due; prima l'unico listino
valeva ovunque. Un salone che non configura niente deve vedere tutto come
prima: nessuna riga = listino del salone, cabina senza sede = di tutte le sedi,
aggiuntivo senza `addon_adds_time` = senza tempo.
"""

from decimal import Decimal

from apps.core.models import Location, Salon
from common.testing import put_json

from ..models import Cabin, Service, ServiceLocationOverride
from ..services import duration_for, price_for, terms_for
from .base import _CatalogSetup


class _TwoLocations(_CatalogSetup):
    def setUp(self):
        super().setUp()
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.periferia = Location.objects.create(salon=self.salon, name="Periferia")

    def service_body(self, **extra):
        return {
            "category_id": self.cat.id, "name_it": "Colore", "duration_min": 60, "soak_min": 40,
            "price": "60.00", **extra,
        }

    def put_service(self, **extra):
        return put_json(
            self.client, f"/api/catalog/services/{self.color.id}", self.service_body(**extra), **self.auth
        )

    def override(self, location, **values):
        return ServiceLocationOverride.objects.create(service=self.color, location=location, **values)


class TermsTests(_TwoLocations):
    def test_without_rows_every_location_has_the_salon_price_list(self):
        for location in (None, self.centro, self.periferia, self.centro.id):
            self.assertEqual(terms_for(self.color, location), (Decimal("60"), 60, True, None))

    def test_a_row_overrides_only_what_it_says(self):
        self.override(self.periferia, price=Decimal("50.00"))
        self.assertEqual(price_for(self.color, self.periferia), Decimal("50.00"))
        self.assertEqual(duration_for(self.color, self.periferia), 60)  # durata del listino
        self.assertEqual(price_for(self.color, self.centro), Decimal("60"))

    def test_duration_and_availability(self):
        self.override(self.periferia, duration_min=45, available=False)
        terms = terms_for(self.color, self.periferia)
        self.assertEqual((terms.price, terms.duration_min, terms.available), (Decimal("60"), 45, False))


class ServiceLocationPricesApiTests(_TwoLocations):
    def test_the_list_carries_the_rows_and_none_by_default(self):
        res = self.client.get("/api/catalog/services", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        service = res.json()[0]
        self.assertEqual(service["location_prices"], [])
        self.assertFalse(service["addon_adds_time"])

    def test_put_writes_the_rows(self):
        res = self.put_service(location_prices=[
            {"location_id": self.periferia.id, "price": "50.00"},
            {"location_id": self.centro.id, "duration_min": 50, "available": False},
        ])
        self.assertEqual(res.status_code, 200, res.content)
        rows = {row["location_id"]: row for row in res.json()["location_prices"]}
        self.assertEqual(Decimal(rows[self.periferia.id]["price"]), Decimal("50.00"))
        self.assertIsNone(rows[self.periferia.id]["duration_min"])
        self.assertEqual((rows[self.centro.id]["duration_min"], rows[self.centro.id]["available"]), (50, False))

    def test_a_put_without_the_field_leaves_them_alone(self):
        """La riattivazione dalla lista manda il servizio senza prezzi per sede."""
        self.override(self.periferia, price=Decimal("50.00"))
        res = self.put_service()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(ServiceLocationOverride.objects.get().price, Decimal("50.00"))

    def test_an_empty_list_goes_back_to_the_salon_price_list(self):
        self.override(self.periferia, price=Decimal("50.00"))
        res = self.put_service(location_prices=[])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(ServiceLocationOverride.objects.exists())

    def test_a_row_that_changes_nothing_is_not_stored(self):
        res = self.put_service(location_prices=[{"location_id": self.periferia.id}])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(ServiceLocationOverride.objects.exists())

    def test_a_location_of_another_salon_changes_nothing(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        elsewhere = Location.objects.create(salon=other, name="Fuori")
        res = self.put_service(
            name_it="Colore nuovo", location_prices=[{"location_id": elsewhere.id, "price": "1.00"}]
        )
        self.assertEqual(res.status_code, 404)
        self.color.refresh_from_db()
        self.assertEqual(self.color.name_it, "Colore")  # il servizio non è salvato a metà
        self.assertFalse(ServiceLocationOverride.objects.exists())

    def test_the_same_location_twice_is_refused(self):
        res = self.put_service(location_prices=[
            {"location_id": self.periferia.id, "price": "50.00"},
            {"location_id": self.periferia.id, "price": "40.00"},
        ])
        self.assertEqual(res.status_code, 400)

    def test_post_with_rows(self):
        res = self.client.post(
            "/api/catalog/services",
            data=self.service_body(name_it="Piega", location_prices=[
                {"location_id": self.centro.id, "price": "30.00"},
            ]),
            content_type="application/json", **self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        service = Service.objects.get(id=res.json()["id"])
        self.assertEqual(price_for(service, self.centro), Decimal("30.00"))

    def test_addon_adds_time_absent_is_unchanged(self):
        self.put_service(is_addon=True, addon_adds_time=True)
        self.color.refresh_from_db()
        self.assertTrue(self.color.addon_adds_time)
        self.put_service()  # come la riattivazione dalla lista
        self.color.refresh_from_db()
        self.assertEqual((self.color.is_addon, self.color.addon_adds_time), (True, True))


class PublicLocationPricesTests(_TwoLocations):
    def services(self, **params):
        query = "&".join(f"{key}={value}" for key, value in {"salon": self.salon.slug, **params}.items())
        res = self.client.get(f"/api/catalog/public/services?{query}")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()[0]["services"]

    def test_without_rows_the_list_is_the_one_of_always(self):
        service = self.services()[0]
        self.assertEqual((Decimal(service["price"]), service["duration_min"]), (Decimal("60"), 60))
        self.assertEqual(self.services(location_id=self.periferia.id), [service])

    def test_the_location_prices_and_hides_what_is_not_bookable_there(self):
        self.override(self.periferia, price=Decimal("50.00"), duration_min=45)
        service = self.services(location_id=self.periferia.id)[0]
        self.assertEqual((Decimal(service["price"]), service["duration_min"]), (Decimal("50.00"), 45))
        self.override(self.centro, available=False)
        self.assertEqual(self.services(location_id=self.centro.id), [])

    def test_without_location_it_is_the_default_one_where_the_app_books(self):
        self.override(self.centro, price=Decimal("70.00"))
        self.assertEqual(Decimal(self.services()[0]["price"]), Decimal("70.00"))

    def test_an_unknown_location_is_404(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        elsewhere = Location.objects.create(salon=other, name="Fuori")
        res = self.client.get(
            f"/api/catalog/public/services?salon={self.salon.slug}&location_id={elsewhere.id}"
        )
        self.assertEqual(res.status_code, 404)


class CabinLocationApiTests(_TwoLocations):
    def setUp(self):
        super().setUp()
        self.cabin = Cabin.objects.create(salon=self.salon, name="Laser")

    def put_cabin(self, body):
        return put_json(self.client, f"/api/catalog/cabins/{self.cabin.id}", body, **self.auth)

    def test_a_cabin_without_location_is_of_every_location(self):
        res = self.client.get("/api/catalog/cabins", **self.auth)
        self.assertIsNone(res.json()[0]["location_id"])

    def test_post_and_put_with_a_location(self):
        res = self.client.post(
            "/api/catalog/cabins", data={"name": "Piedi", "location_id": self.centro.id},
            content_type="application/json", **self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location_id"], self.centro.id)
        res = self.put_cabin({"name": "Laser", "location_id": self.periferia.id})
        self.assertEqual(res.json()["location_id"], self.periferia.id)

    def test_a_put_without_the_field_keeps_the_location(self):
        """La finestra delle cabine di prima manda solo nome, postazioni, stato e ordine."""
        self.cabin.location = self.periferia
        self.cabin.save()
        res = self.put_cabin({"name": "Laser 2", "quantity": 2, "active": True, "order": 0})
        self.assertEqual(res.status_code, 200, res.content)
        self.cabin.refresh_from_db()
        self.assertEqual((self.cabin.name, self.cabin.location_id), ("Laser 2", self.periferia.id))
        self.put_cabin({"name": "Laser 2", "location_id": None})
        self.cabin.refresh_from_db()
        self.assertIsNone(self.cabin.location_id)

    def test_a_location_of_another_salon_is_404(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        elsewhere = Location.objects.create(salon=other, name="Fuori")
        res = self.put_cabin({"name": "Laser", "location_id": elsewhere.id})
        self.assertEqual(res.status_code, 404)

    def test_deleting_the_location_leaves_the_cabin_for_every_location(self):
        self.cabin.location = self.periferia
        self.cabin.save()
        self.periferia.delete()
        self.cabin.refresh_from_db()
        self.assertIsNone(self.cabin.location_id)


class CabinByLocationTests(_TwoLocations):
    """La cabina del servizio per sede (`ServiceLocationOverride.cabin`).

    Milano e Monza hanno ciascuna la sua «Cabina laser», ma il servizio «Laser»
    poteva puntare a una sola: nell'altra sede la sua cabina «non c'era» e due
    laser alla stessa ora passavano. Vuota = la cabina del servizio, come prima.
    """

    def setUp(self):
        super().setUp()
        self.laser_centro = Cabin.objects.create(salon=self.salon, name="Cabina laser", location=self.centro)
        self.laser_periferia = Cabin.objects.create(salon=self.salon, name="Cabina laser", location=self.periferia)
        self.color.cabin = self.laser_centro
        self.color.save()

    def row(self, location):
        return ServiceLocationOverride.objects.filter(service=self.color, location=location).first()

    def test_without_a_row_every_location_has_the_cabin_of_the_service(self):
        for location in (None, self.centro, self.periferia):
            self.assertEqual(terms_for(self.color, location).cabin_id, self.laser_centro.id)

    def test_the_row_gives_the_cabin_of_its_location(self):
        self.override(self.periferia, cabin=self.laser_periferia)
        self.assertEqual(terms_for(self.color, self.periferia).cabin_id, self.laser_periferia.id)
        self.assertEqual(terms_for(self.color, self.centro).cabin_id, self.laser_centro.id)
        # prezzo e durata restano quelli del listino
        self.assertEqual(terms_for(self.color, self.periferia)[:3], (Decimal("60"), 60, True))

    def test_put_writes_the_cabin_and_the_list_shows_it(self):
        res = self.put_service(location_prices=[{"location_id": self.periferia.id, "cabin_id": self.laser_periferia.id}])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location_prices"], [{
            "location_id": self.periferia.id, "price": None, "duration_min": None, "available": True,
            "cabin_id": self.laser_periferia.id,
        }])
        self.assertEqual(self.row(self.periferia).cabin, self.laser_periferia)

    def test_a_row_without_cabin_id_keeps_the_cabin(self):
        """La dashboard di prima, aperta durante l'aggiornamento, non manda `cabin_id`."""
        self.override(self.periferia, cabin=self.laser_periferia)
        res = self.put_service(location_prices=[{"location_id": self.periferia.id, "price": "50.00"}])
        self.assertEqual(res.status_code, 200, res.content)
        row = self.row(self.periferia)
        self.assertEqual((row.price, row.cabin), (Decimal("50.00"), self.laser_periferia))

    def test_a_location_left_out_keeps_its_cabin(self):
        """La dashboard di prima manda solo le sedi con prezzo, durata o disponibilità."""
        self.override(self.periferia, price=Decimal("50.00"), cabin=self.laser_periferia)
        res = self.put_service(location_prices=[])
        self.assertEqual(res.status_code, 200, res.content)
        row = self.row(self.periferia)
        self.assertEqual((row.price, row.cabin), (None, self.laser_periferia))
        self.assertEqual(price_for(self.color, self.periferia), Decimal("60"))

    def test_cabin_null_goes_back_to_the_cabin_of_the_service(self):
        self.override(self.periferia, cabin=self.laser_periferia)
        res = self.put_service(location_prices=[{"location_id": self.periferia.id, "cabin_id": None}])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIsNone(self.row(self.periferia))  # la riga non dice più niente
        self.assertEqual(terms_for(self.color, self.periferia).cabin_id, self.laser_centro.id)

    def test_a_cabin_of_another_location_is_refused(self):
        res = self.put_service(location_prices=[{"location_id": self.periferia.id, "cabin_id": self.laser_centro.id}])
        self.assertEqual(res.status_code, 400)
        self.assertIn("altra sede", res.json()["detail"])
        self.assertIsNone(self.row(self.periferia))

    def test_a_cabin_of_every_location_is_fine(self):
        shared = Cabin.objects.create(salon=self.salon, name="Solarium")
        res = self.put_service(location_prices=[{"location_id": self.periferia.id, "cabin_id": shared.id}])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.row(self.periferia).cabin, shared)

    def test_a_cabin_of_another_salon_is_404(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        foreign = Cabin.objects.create(salon=other, name="Fuori")
        res = self.put_service(location_prices=[{"location_id": self.periferia.id, "cabin_id": foreign.id}])
        self.assertEqual(res.status_code, 404)

    def test_moving_a_cabin_chosen_for_its_location_is_refused(self):
        self.override(self.periferia, cabin=self.laser_periferia)
        res = put_json(
            self.client, f"/api/catalog/cabins/{self.laser_periferia.id}",
            {"name": "Cabina laser", "location_id": self.centro.id}, **self.auth,
        )
        self.assertEqual(res.status_code, 400)
        self.laser_periferia.refresh_from_db()
        self.assertEqual(self.laser_periferia.location, self.periferia)
        # rinominarla senza spostarla va bene
        res = put_json(
            self.client, f"/api/catalog/cabins/{self.laser_periferia.id}",
            {"name": "Laser 2", "location_id": self.periferia.id}, **self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)

    def test_deleting_the_cabin_goes_back_to_the_cabin_of_the_service(self):
        self.override(self.periferia, cabin=self.laser_periferia)
        self.laser_periferia.delete()
        self.assertEqual(terms_for(self.color, self.periferia).cabin_id, self.laser_centro.id)
