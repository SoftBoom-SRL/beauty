"""L'admin dei consensi (rilievo 23): righe in sola lettura, ma la cascata da cliente e salone passa."""

from django.test import override_settings

from apps.accounts.models import User
from apps.clients.models import Client
from apps.core.models import Salon

from ..models import ConsentDocument, ConsentEvent, ConsentSignature, HealthProfile
from .base import ConsentsTestCase


@override_settings(SECURE_SSL_REDIRECT=False)
class AdminTests(ConsentsTestCase):
    def setUp(self):
        super().setUp()
        self.root = User.objects.create_superuser(email="root@x.it", password="pw-lunga-123")
        self.client.force_login(self.root)
        # Le prove che una cliente vera ha dopo qualche settimana: registro, firma, salute.
        doc = self.make_doc(kind="privacy", service_ids=[])
        self.assertEqual(self.sign(doc).status_code, 200)
        self.put(f"/api/consents/clients/{self.client_obj.id}/health", {"allergies": "Nichel"})
        self.assertTrue(ConsentEvent.objects.filter(client=self.client_obj).exists())

    def test_a_client_with_consent_rows_can_be_erased(self):
        """Diritto all'oblio: la cliente si elimina dall'admin con le sue prove."""
        url = f"/admin/clients/client/{self.client_obj.id}/delete/"
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["perms_lacking"], set())
        res = self.client.post(url, {"post": "yes"})
        self.assertEqual(res.status_code, 302, res.content[:300])
        self.assertFalse(Client.objects.filter(pk=self.client_obj.pk).exists())
        self.assertFalse(ConsentEvent.objects.exists())
        self.assertFalse(ConsentSignature.objects.exists())
        self.assertFalse(HealthProfile.objects.exists())

    def test_erasing_the_client_removes_the_signature_images(self):
        """Diritto all'oblio: le righe delle firme sparivano in cascata, ma i PNG
        con la firma della cliente restavano su disco."""
        import os

        image = ConsentSignature.objects.get(client=self.client_obj).signature_image
        self.assertTrue(image.name)
        path = image.path
        self.assertTrue(os.path.exists(path))
        with self.captureOnCommitCallbacks(execute=True):
            res = self.client.post(f"/admin/clients/client/{self.client_obj.id}/delete/", {"post": "yes"})
        self.assertEqual(res.status_code, 302, res.content[:300])
        self.assertFalse(os.path.exists(path))

    def test_a_signature_deleted_in_a_transaction_that_fails_keeps_its_image(self):
        import os

        from django.db import transaction

        signature = ConsentSignature.objects.get(client=self.client_obj)
        pk, path = signature.pk, signature.signature_image.path
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    signature.delete()
                    raise RuntimeError("annullata")
            except RuntimeError:
                pass
        self.assertTrue(ConsentSignature.objects.filter(pk=pk).exists())
        self.assertTrue(os.path.exists(path))

    def test_a_test_salon_with_consent_rows_can_be_deleted(self):
        """Un salone di prova (senza listino: i servizi hanno vincoli loro) si pulisce dall'admin."""
        from ..preferences import record_event

        salon = Salon.objects.create(name="Prova", slug="prova")
        ada = Client.objects.create(salon=salon, first_name="Ada", phone="+393330000009")
        doc = ConsentDocument.objects.create(salon=salon, title_it="Privacy", body_it="Testo")
        ConsentSignature.objects.create(salon=salon, client=ada, document=doc, channel="staff", content_hash="x")
        record_event(ada, "marketing", True, source="dashboard")
        url = f"/admin/core/salon/{salon.id}/delete/"
        page = self.client.get(url)
        self.assertEqual(page.context["perms_lacking"], set())
        res = self.client.post(url, {"post": "yes"})
        self.assertEqual(res.status_code, 302, res.content[:300])
        self.assertFalse(Salon.objects.filter(pk=salon.pk).exists())
        self.assertFalse(ConsentEvent.objects.filter(client_id=ada.id).exists())
        self.assertFalse(ConsentDocument.objects.filter(pk=doc.pk).exists())

    def test_a_single_consent_row_cannot_be_deleted_by_hand(self):
        event = ConsentEvent.objects.filter(client=self.client_obj).first()
        res = self.client.post(f"/admin/consents/consentevent/{event.id}/delete/", {"post": "yes"})
        self.assertEqual(res.status_code, 403)
        self.assertTrue(ConsentEvent.objects.filter(pk=event.pk).exists())
        sig = ConsentSignature.objects.first()
        res = self.client.post(f"/admin/consents/consentsignature/{sig.id}/delete/", {"post": "yes"})
        self.assertEqual(res.status_code, 403)
        # Nemmeno dalla lista, con l'azione «cancella selezionati».
        res = self.client.post("/admin/consents/consentevent/", {
            "action": "delete_selected", "_selected_action": [event.id], "post": "yes",
        })
        self.assertTrue(ConsentEvent.objects.filter(pk=event.pk).exists())

    def test_the_rows_are_still_readable_and_not_editable(self):
        event = ConsentEvent.objects.filter(client=self.client_obj).first()
        self.assertEqual(self.client.get("/admin/consents/consentevent/").status_code, 200)
        page = self.client.get(f"/admin/consents/consentevent/{event.id}/change/")
        self.assertEqual(page.status_code, 200)
        res = self.client.post(f"/admin/consents/consentevent/{event.id}/change/", {"granted": "on", "kind": "privacy"})
        self.assertEqual(res.status_code, 403)
