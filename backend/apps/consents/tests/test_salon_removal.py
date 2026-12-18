"""Un salone cancellato per intero porta via moduli e firme (RESTRICT, non PROTECT)."""

from django.test import TestCase

from apps.clients.models import Client
from apps.core.models import Salon

from ..models import ConsentDocument, ConsentSignature


class SalonRemovalTests(TestCase):
    def test_deleting_the_salon_is_not_stopped_by_signed_documents(self):
        """`seed_demo --reset` e l'admin cancellano il salone: con PROTECT si fermavano
        su un ProtectedError appena c'era una firma."""
        salon = Salon.objects.create(name="Demo", slug="demo")
        client = Client.objects.create(salon=salon, first_name="Ada", phone="+393330000001")
        doc = ConsentDocument.objects.create(salon=salon, title_it="Privacy", body_it="Testo")
        ConsentSignature.objects.create(salon=salon, client=client, document=doc, channel="staff", content_hash="x")
        salon.delete()
        self.assertFalse(ConsentSignature.objects.exists())
        self.assertFalse(ConsentDocument.objects.exists())

    def test_a_signed_document_alone_cannot_be_deleted(self):
        from django.db.models import RestrictedError

        salon = Salon.objects.create(name="Demo", slug="demo")
        client = Client.objects.create(salon=salon, first_name="Ada", phone="+393330000001")
        doc = ConsentDocument.objects.create(salon=salon, title_it="Privacy", body_it="Testo")
        ConsentSignature.objects.create(salon=salon, client=client, document=doc, channel="staff", content_hash="x")
        with self.assertRaises(RestrictedError):
            doc.delete()
