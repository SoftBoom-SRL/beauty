"""API delle cabine e collegamento servizio → cabina."""

from decimal import Decimal

from django.http import Http404
from ninja.errors import HttpError

from apps.core.models import Salon

from .. import api
from ..models import Cabin, ServiceCategory
from ..schemas import CabinIn, ServiceIn
from .base import CatalogTestCase


class CabinApiTests(CatalogTestCase):
    def test_create_list_update_delete(self):
        created = api.create_cabin(self.request, CabinIn(name=" Cabina piedi ", quantity=2))
        self.assertEqual((created.name, created.quantity), ("Cabina piedi", 2))
        self.assertEqual(len(api.list_cabins(self.request)), 1)
        api.update_cabin(self.request, created.id, CabinIn(name="Piedi", quantity=1))
        created.refresh_from_db()
        self.assertEqual(created.name, "Piedi")
        api.delete_cabin(self.request, created.id)
        self.assertFalse(Cabin.objects.exists())

    def test_empty_name_is_refused(self):
        with self.assertRaises(HttpError) as raised:
            api.create_cabin(self.request, CabinIn(name="  "))
        self.assertEqual(raised.exception.status_code, 400)

    def test_service_keeps_cabin_unless_told_otherwise(self):
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Piedi")
        cabin = Cabin.objects.create(salon=self.salon, name="Piedi")
        data = dict(category_id=category.id, name_it="Pedicure", duration_min=60, price=Decimal("40"))
        service = api.create_service(self.request, ServiceIn(**data, cabin_id=cabin.id))
        self.assertEqual(service.cabin_id, cabin.id)
        api.update_service(self.request, service.id, ServiceIn(**data))  # campo assente
        service.refresh_from_db()
        self.assertEqual(service.cabin_id, cabin.id)
        api.update_service(self.request, service.id, ServiceIn(**data, cabin_id=None))
        service.refresh_from_db()
        self.assertIsNone(service.cabin_id)

    def test_cabin_of_another_salon_is_not_found(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        foreign = Cabin.objects.create(salon=other, name="Loro")
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Piedi")
        with self.assertRaises(Http404):
            api.create_service(
                self.request,
                ServiceIn(
                    category_id=category.id, name_it="X", duration_min=30,
                    price=Decimal("10"), cabin_id=foreign.id,
                ),
            )
