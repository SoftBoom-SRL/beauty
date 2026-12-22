"""La pagina «Privacy e consensi» della web app: moduli, firma col dito, preferenze, salute."""

from apps.clients.models import Client
from apps.core.models import OutboxEvent

from ..models import ConsentEvent, ConsentSignature
from .base import ConsentsTestCase, png_data_url


class ClientAppTests(ConsentsTestCase):
    def setUp(self):
        super().setUp()
        self.enable_app()

    def overview(self):
        res = self.get("/api/consents/client/overview", auth=self.client_auth)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_without_documents_the_page_has_nothing_to_sign(self):
        data = self.overview()
        self.assertEqual(data["documents"], [])
        self.assertEqual(data["signatures"], [])
        self.assertTrue(data["preferences"]["marketing"])
        self.assertFalse(data["health"]["declared"])

    def test_informed_consents_appear_only_for_her_upcoming_treatments(self):
        privacy = self.make_doc(kind="privacy", service_ids=[], title_it="Informativa")
        laser = self.make_doc()
        self.assertEqual([d["document_id"] for d in self.overview()["documents"]], [privacy.id])
        self.appointment([self.laser])
        ids = {d["document_id"] for d in self.overview()["documents"]}
        self.assertEqual(ids, {privacy.id, laser.id})

    def test_she_signs_with_her_finger(self):
        doc = self.make_doc(kind="privacy", service_ids=[])
        res = self.post("/api/consents/client/signatures", {
            "document_id": doc.id, "signature_png": png_data_url(), "health": {"allergies": "Lattice"},
        }, auth=self.client_auth)
        self.assertEqual(res.status_code, 200, res.content)
        sig = ConsentSignature.objects.get(pk=res.json()["id"])
        self.assertEqual(sig.channel, "app")
        self.assertIsNone(sig.actor)
        self.assertEqual(sig.health_snapshot["allergies"], "Lattice")
        self.assertIsNone(res.json()["actor_name"])
        data = self.overview()
        self.assertEqual(data["documents"][0]["status"], "signed")
        self.assertEqual(data["health"]["updated_via"], "signature")
        detail = self.get(f"/api/consents/client/signatures/{sig.id}", auth=self.client_auth).json()
        self.assertEqual(detail["document"]["body_it"], doc.body_it)
        # IP e dispositivo restano allo staff.
        self.assertIsNone(detail["ip"])
        self.assertIsNone(detail["user_agent"])

    def test_her_signature_stops_if_the_salon_changed_the_declaration(self):
        doc = self.make_doc()
        self.appointment([self.laser])
        self.put(f"/api/consents/clients/{self.client_obj.id}/health", {"allergies": "Lattice"})
        res = self.post("/api/consents/client/signatures", {
            "document_id": doc.id, "signature_png": png_data_url(),
            "health": {"allergies": "Nichel", "expected_updated_at": None},
        }, auth=self.client_auth)
        self.assertEqual(res.status_code, 412, res.content)
        self.assertFalse(ConsentSignature.objects.exists())
        self.assertEqual(self.overview()["health"]["allergies"], "Lattice")

    def test_she_cannot_read_another_clients_signature_nor_an_archived_document(self):
        other = Client.objects.create(salon=self.salon, first_name="Marta", phone="+393339998888")
        doc = self.make_doc(kind="privacy", service_ids=[])
        sig = self.sign(doc, client=other).json()
        res = self.get(f"/api/consents/client/signatures/{sig['id']}", auth=self.client_auth)
        self.assertEqual(res.status_code, 404)
        self.put(f"/api/consents/documents/{doc.id}", {"is_active": False})
        self.assertEqual(self.get(f"/api/consents/client/documents/{doc.id}", auth=self.client_auth).status_code, 404)
        # La versione che ha firmato lei, invece, la rilegge sempre.
        self.assertEqual(self.get(f"/api/consents/client/documents/{doc.id}", auth=_auth(other)).status_code, 200)

    def test_she_revokes_a_channel_in_one_tap(self):
        res = self.put("/api/consents/client/preferences", {"channels": {"whatsapp": False}}, auth=self.client_auth)
        self.assertEqual(res.status_code, 200, res.content)
        event = ConsentEvent.objects.get(kind="channel")
        self.assertEqual((event.source, event.actor_id), ("app", None))
        self.assertEqual(event.ip, "127.0.0.1")

    def test_she_revokes_marketing_and_leaves_the_queued_sends(self):
        res = self.put("/api/consents/client/preferences", {"marketing": False}, auth=self.client_auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.client_obj.refresh_from_db()
        self.assertFalse(self.client_obj.consents["marketing"])
        self.assertEqual(ConsentEvent.objects.get(kind="marketing").source, "app")
        self.assertFalse(OutboxEvent.objects.get(event_type="client.marketing_consent").payload["marketing"])

    def test_the_old_app_toggle_is_recorded_as_app(self):
        """L'interruttore «Offerte e promozioni» del Profilo resta quello di sempre e va nel registro."""
        res = self.post("/api/marketing/client/marketing-consent", {"accepted": False}, auth=self.client_auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(ConsentEvent.objects.get(kind="marketing").source, "app")

    def test_she_updates_her_health_declaration(self):
        res = self.put("/api/consents/client/health", {"allergies": "Nichel"}, auth=self.client_auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["updated_via"], "app")
        self.assertTrue(res.json()["has_alerts"])

    def test_a_staff_token_is_not_a_client_session(self):
        self.assertEqual(self.get("/api/consents/client/overview").status_code, 401)


def _auth(client):
    from common.testing import client_bearer

    return client_bearer(client)
