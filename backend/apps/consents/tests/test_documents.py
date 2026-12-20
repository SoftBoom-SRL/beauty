"""Moduli di consenso: creazione, versioni, archivio, permessi."""

from apps.core.models import ActivityLog, Salon

from ..models import ConsentDocument
from .base import ConsentsTestCase


class DocumentsWithoutConfigurationTests(ConsentsTestCase):
    def test_a_salon_without_documents_lists_nothing(self):
        """Il salone di oggi non ha moduli: l'elenco è vuoto, niente compare da solo."""
        res = self.get("/api/consents/documents")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), [])


class DocumentCreateTests(ConsentsTestCase):
    def test_create_links_services_and_stores_the_text_fingerprint(self):
        doc = self.make_doc()
        self.assertEqual(doc.version, 1)
        self.assertTrue(doc.is_current)
        self.assertEqual(len(doc.content_hash), 64)
        self.assertEqual(list(doc.services.values_list("id", flat=True)), [self.laser.id])
        self.assertTrue(ActivityLog.objects.filter(type="consent_document.created").exists())

    def test_title_and_text_are_required(self):
        res = self.post("/api/consents/documents", {"title_it": "  ", "body_it": "x"})
        self.assertEqual(res.status_code, 400)
        self.assertIn("titolo", res.json()["detail"])

    def test_a_service_of_another_salon_is_refused(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        from apps.catalog.models import Service, ServiceCategory

        cat = ServiceCategory.objects.create(salon=other, name_it="X")
        foreign = Service.objects.create(salon=other, category=cat, name_it="Y", duration_min=10, price="1.00")
        res = self.post("/api/consents/documents", {
            "title_it": "Consenso", "body_it": "Testo", "service_ids": [foreign.id],
        })
        self.assertEqual(res.status_code, 400)
        self.assertFalse(ConsentDocument.objects.exists())

    def test_without_the_clients_permission_nothing_is_readable_or_writable(self):
        auth = self.staff_with(["agenda"])
        self.assertEqual(self.get("/api/consents/documents", auth=auth).status_code, 403)
        res = self.post("/api/consents/documents", {"title_it": "A", "body_it": "B"}, auth=auth)
        self.assertEqual(res.status_code, 403)

    def test_a_member_with_the_clients_permission_manages_documents(self):
        auth = self.staff_with(["clients"])
        res = self.post("/api/consents/documents", {"title_it": "Privacy", "body_it": "Testo", "kind": "privacy"}, auth=auth)
        self.assertEqual(res.status_code, 200, res.content)


class DocumentVersionTests(ConsentsTestCase):
    def test_an_unsigned_document_is_corrected_in_place(self):
        """Un refuso trovato prima della prima firma non moltiplica le versioni."""
        doc = self.make_doc()
        res = self.put(f"/api/consents/documents/{doc.id}", {"body_it": "Testo corretto"})
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        self.assertFalse(data["new_version"])
        self.assertEqual(data["document"]["id"], doc.id)
        self.assertEqual(data["document"]["version"], 1)
        doc.refresh_from_db()
        self.assertEqual(doc.body_it, "Testo corretto")

    def test_a_signed_document_is_immutable_and_editing_creates_the_next_version(self):
        doc = self.make_doc()
        old_hash = doc.content_hash
        self.assertEqual(self.sign(doc).status_code, 200)
        res = self.put(f"/api/consents/documents/{doc.id}", {"warnings_it": "Avvertenza nuova"})
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        self.assertTrue(data["new_version"])
        new_id = data["document"]["id"]
        self.assertNotEqual(new_id, doc.id)
        self.assertEqual(data["document"]["version"], 2)
        self.assertEqual(data["document"]["service_ids"], [self.laser.id])
        # La versione firmata resta com'era, leggibile per sempre.
        doc.refresh_from_db()
        self.assertFalse(doc.is_current)
        self.assertEqual(doc.warnings_it, "Non esporsi al sole per 15 giorni.")
        self.assertEqual(doc.content_hash, old_hash)
        old = self.get(f"/api/consents/documents/{doc.id}").json()
        self.assertEqual(old["warnings_it"], "Non esporsi al sole per 15 giorni.")
        versions = self.get(f"/api/consents/documents/{new_id}/versions").json()
        self.assertEqual([v["version"] for v in versions], [2, 1])
        self.assertEqual([v["signatures_count"] for v in versions], [0, 1])

    def test_the_list_shows_only_the_version_in_use(self):
        doc = self.make_doc()
        self.sign(doc)
        self.put(f"/api/consents/documents/{doc.id}", {"body_it": "Testo v2"})
        listed = self.get("/api/consents/documents").json()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["version"], 2)

    def test_an_old_version_cannot_be_edited(self):
        doc = self.make_doc()
        self.sign(doc)
        self.put(f"/api/consents/documents/{doc.id}", {"body_it": "Testo v2"})
        res = self.put(f"/api/consents/documents/{doc.id}", {"body_it": "Testo v3"})
        self.assertEqual(res.status_code, 409)

    def test_linked_services_change_without_a_new_version(self):
        """I servizi collegati non sono il testo firmato."""
        doc = self.make_doc()
        self.sign(doc)
        res = self.put(f"/api/consents/documents/{doc.id}", {"service_ids": [self.laser.id, self.manicure.id]})
        data = res.json()
        self.assertFalse(data["new_version"])
        self.assertEqual(data["document"]["id"], doc.id)
        self.assertEqual(sorted(data["document"]["service_ids"]), sorted([self.laser.id, self.manicure.id]))


class DocumentRemoveTests(ConsentsTestCase):
    def test_an_unsigned_document_is_deleted(self):
        doc = self.make_doc()
        res = self.client.delete(f"/api/consents/documents/{doc.id}", **self.auth)
        self.assertEqual(res.json(), {"ok": True, "archived": False})
        self.assertFalse(ConsentDocument.objects.exists())

    def test_a_signed_document_is_archived_with_its_signatures(self):
        doc = self.make_doc()
        self.sign(doc)
        res = self.client.delete(f"/api/consents/documents/{doc.id}", **self.auth)
        self.assertEqual(res.json(), {"ok": True, "archived": True})
        doc.refresh_from_db()
        self.assertFalse(doc.is_active)
        self.assertEqual(doc.signatures.count(), 1)
        self.assertEqual(self.get("/api/consents/documents").json(), [])
        self.assertEqual(len(self.get("/api/consents/documents", archived=True).json()), 1)

    def test_a_document_of_another_salon_is_not_found(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        foreign = ConsentDocument.objects.create(salon=other, title_it="X", body_it="Y")
        self.assertEqual(self.get(f"/api/consents/documents/{foreign.id}").status_code, 404)
        res = self.client.delete(f"/api/consents/documents/{foreign.id}", **self.auth)
        self.assertEqual(res.status_code, 404)
