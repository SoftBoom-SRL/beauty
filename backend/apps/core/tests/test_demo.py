"""Cancellazione di un salone dimostrativo (core.demo.delete_demo_salon).

Il reset delle demo cancellava una lista di modelli scritta a mano: i modelli
nati dopo (consensi firmati, giacenze per sede, rimborsi, rettifiche di
cassa, negozio online…) o restavano orfani o fermavano la cancellazione a
metà su una chiave protetta. Qui si conta TUTTO il database prima e dopo.
"""

from decimal import Decimal
from io import StringIO

from django.apps import apps
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.agenda.models import Appointment, AppointmentService, WaitlistEntry
from apps.catalog.models import Service, ServiceCategory
from apps.clients.models import Client, ClientNote
from apps.consents.models import ConsentDocument, ConsentSignature, HealthProfile
from apps.inventory import locations as stock_locations
from apps.inventory.models import Product, StockLevel
from apps.sales.models import CashAdjustment, CashCorrection, Payment, Sale, SaleLine, SaleRefund
from apps.shop.models import ShopSettings
from apps.staff.models import Operator

from ..demo import NotADemoSalon, delete_demo_salon
from ..models import ExternalRef, Location, Salon


def row_counts() -> dict:
    """Quante righe ha ogni modello del database (gli utenti a parte: restano)."""
    return {
        model._meta.label: model._base_manager.count()
        for model in apps.get_models(include_auto_created=True)
        if model is not User
    }


def _real_salon():
    salon = Salon.objects.create(name="Salone vero", slug="vero")
    client = Client.objects.create(salon=salon, first_name="Cliente", last_name="Vera", phone="+393331110000")
    operator = Operator.objects.create(salon=salon, first_name="Anna", last_name="Vera")
    category = ServiceCategory.objects.create(salon=salon, name_it="Mani")
    service = Service.objects.create(
        salon=salon, category=category, name_it="Manicure", duration_min=30, price=Decimal("20.00"),
    )
    appointment = Appointment.objects.create(salon=salon, client=client, operator=operator, start=timezone.now())
    AppointmentService.objects.create(
        appointment=appointment, service=service, operator=operator, duration_min=30, price=Decimal("20.00"),
    )
    return salon


def _fill_the_newer_models(demo):
    """Righe dei modelli che la lista di prima non conosceva, con le loro protezioni."""
    client = Client.objects.filter(salon=demo).first()
    appointment = Appointment.objects.filter(salon=demo).first()
    second = Location.objects.create(salon=demo, name="Seconda sede")
    stock_locations.enable(demo)
    product = Product.objects.filter(salon=demo).first()
    StockLevel.objects.get_or_create(salon=demo, product=product, location=second)
    # La firma protegge il documento (RESTRICT): il documento non va via da solo.
    document = ConsentDocument.objects.create(salon=demo, title_it="Privacy", body_it="Testo")
    ConsentSignature.objects.create(
        salon=demo, client=client, document=document, channel="desk", content_hash="x" * 64,
    )
    HealthProfile.objects.create(salon=demo, client=client, allergies="Nichel")
    sale = Sale.objects.create(salon=demo, kind=Sale.Kind.POS, client=client, total=Decimal("10.00"))
    SaleLine.objects.create(sale=sale, line_type="product", product=product, unit_price=Decimal("10.00"),
                            amount=Decimal("10.00"))
    Payment.objects.create(sale=sale, method="cash", amount=Decimal("10.00"))
    SaleRefund.objects.create(salon=demo, sale=sale, key="r1", amount=Decimal("10.00"), method="cash")
    adjustment = CashAdjustment.objects.create(
        salon=demo, day=timezone.localdate(), amount=Decimal("5.00"), method="cash", reason="Fondo cassa",
    )
    CashCorrection.objects.create(salon=demo, kind="movement", adjustment=adjustment, reason="Fondo cassa")
    WaitlistEntry.objects.create(
        salon=demo, client=client, service=appointment.items.first().service, location=second,
    )
    ShopSettings.objects.create(salon=demo)
    ClientNote.objects.create(client=client, appointment=appointment, text="Preferisce la forma a mandorla")
    ExternalRef.objects.create(
        salon=demo, source="flowww", kind="cliente", external_id="1",
        content_type_id=apps.get_model("contenttypes", "ContentType").objects.get_for_model(Client).id,
        object_id=client.id,
    )


@override_settings(DEBUG=True)
class DeleteDemoSalonTests(TestCase):
    def test_everything_of_the_demo_goes_and_nothing_else(self):
        real = _real_salon()
        before = row_counts()

        call_command("seed_demo", "--password", "demo-scelta-123", stdout=StringIO())
        demo = Salon.objects.get(is_demo=True)
        _fill_the_newer_models(demo)
        self.assertGreater(Appointment.objects.filter(salon=demo).count(), 0)

        delete_demo_salon(demo)

        after = row_counts()
        leftovers = {label: (before[label], after[label]) for label in before if before[label] != after[label]}
        self.assertEqual(leftovers, {})
        self.assertFalse(Salon.objects.filter(pk=demo.pk).exists())
        # Il salone vero è intatto, e l'utente della demo resta (senza salone).
        self.assertEqual(Appointment.objects.filter(salon=real).count(), 1)
        self.assertTrue(User.objects.filter(email="sole@theparlour.it", memberships__isnull=True).exists())

    def test_a_salon_that_is_not_a_demo_is_refused(self):
        real = _real_salon()
        with self.assertRaises(NotADemoSalon):
            delete_demo_salon(real)
        self.assertTrue(Salon.objects.filter(pk=real.pk).exists())
        self.assertEqual(Client.objects.filter(salon=real).count(), 1)
