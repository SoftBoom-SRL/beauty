"""Firme: la prova (immagine, impronta, data, IP), i flag della scheda, la revoca."""

import base64
from unittest import mock

from apps.core.models import ActivityLog, OutboxEvent

from ..models import ConsentEvent, ConsentSignature, HealthProfile
from .base import ConsentsTestCase, png_data_url


class SignatureTests(ConsentsTestCase):
    def test_tablet_signature_keeps_the_proof(self):
        doc = self.make_doc()
        res = self.sign(doc, lang="en", signer_name="Sofia Ricci")
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        sig = ConsentSignature.objects.get(pk=data["id"])
        self.assertEqual(sig.content_hash, doc.content_hash)
        self.assertTrue(data["hash_matches"])
        self.assertEqual(sig.channel, "tablet")
        self.assertEqual(sig.lang, "en")
        self.assertEqual(sig.actor_id, self.owner.id)
        self.assertEqual(sig.ip, "127.0.0.1")
        # L'immagine sta sotto il prefisso riservato e si apre solo con il token.
        self.assertTrue(sig.signature_image.name.startswith(f"consent_signatures/{self.salon.id}/{self.client_obj.id}/"))
        self.assertIn("?t=", data["image_url"])
        bare = sig.signature_image.url
        self.assertEqual(self.client.get(bare).status_code, 403)
        self.assertEqual(self.client.get(data["image_url"]).status_code, 200)
        event = ConsentEvent.objects.get(client=self.client_obj, kind="document")
        self.assertTrue(event.granted)
        self.assertEqual(event.document_id, doc.id)
        self.assertTrue(ActivityLog.objects.filter(type="client.consent_signed").exists())

    def test_a_document_that_requires_a_signature_needs_the_drawing(self):
        doc = self.make_doc()
        res = self.sign(doc, signature_png="")
        self.assertEqual(res.status_code, 400)
        self.assertIn("firma", res.json()["detail"])

    def test_paper_needs_no_drawing(self):
        """Il cartaceo: la firma è sul foglio, lo staff conferma con la spunta che c'è."""
        doc = self.make_doc()
        self.assertEqual(self.sign(doc, channel="paper", signature_png="").status_code, 400)
        res = self.sign(doc, channel="paper", signature_png="", accepted=True)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(res.json()["has_image"])

    def test_an_acceptance_only_document_needs_the_tick(self):
        doc = self.make_doc(requires_signature=False, kind="other")
        self.assertEqual(self.sign(doc, channel="staff", signature_png="").status_code, 400)
        res = self.sign(doc, channel="staff", signature_png="", accepted=True)
        self.assertEqual(res.status_code, 200, res.content)

    def test_a_fake_png_is_refused(self):
        doc = self.make_doc()
        fake = "data:image/png;base64," + base64.b64encode(b"<html><script>alert(1)</script>").decode()
        self.assertEqual(self.sign(doc, signature_png=fake).status_code, 400)
        jpeg = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff").decode()
        self.assertEqual(self.sign(doc, signature_png=jpeg).status_code, 400)
        self.assertFalse(ConsentSignature.objects.exists())

    def test_only_the_png_reader_opens_it(self):
        """L'immagine arriva da fuori: senza elenco Pillow prova tutti i formati, dove stanno quasi tutte le sue falle."""
        from PIL import Image

        from ..signatures import decode_signature_png

        with mock.patch("PIL.Image.open", wraps=Image.open) as opened:
            decode_signature_png(png_data_url())
        opened.assert_called_once()
        self.assertEqual(opened.call_args.kwargs["formats"], ["PNG"])

    def test_a_tiny_png_declaring_huge_sides_is_a_400_not_a_500(self):
        """Rilievo 19: 66 byte con un'intestazione 50000×50000 (bomba di decompressione)."""
        import struct
        import zlib

        def chunk(kind, payload):
            return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

        bomb = (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 50000, 50000, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00"))
            + chunk(b"IEND", b"")
        )
        data_url = "data:image/png;base64," + base64.b64encode(bomb).decode()
        res = self.sign(self.make_doc(), signature_png=data_url)
        self.assertEqual(res.status_code, 400)
        self.assertIn("Dimensioni", res.json()["detail"])
        self.assertFalse(ConsentSignature.objects.exists())

    def test_an_old_version_cannot_be_signed(self):
        doc = self.make_doc()
        self.sign(doc)
        self.put(f"/api/consents/documents/{doc.id}", {"body_it": "Testo v2"})
        res = self.sign(doc)
        self.assertEqual(res.status_code, 409)

    def test_health_confirmed_with_the_signature_is_copied_into_it(self):
        doc = self.make_doc()
        res = self.sign(doc, health={"allergies": "Nichel", "pregnancy": "no"})
        self.assertEqual(res.status_code, 200, res.content)
        snapshot = res.json()["health_snapshot"]
        self.assertEqual(snapshot["allergies"], "Nichel")
        # Cambiata dopo, la copia nella firma resta quella firmata.
        self.put(f"/api/consents/clients/{self.client_obj.id}/health", {"allergies": "Nichel, lattice"})
        detail = self.get(f"/api/consents/clients/{self.client_obj.id}/signatures/{res.json()['id']}").json()
        self.assertEqual(detail["health_snapshot"]["allergies"], "Nichel")

    def test_a_declaration_changed_meanwhile_stops_the_signature(self):
        """11-02 della revisione del 22/12/2026: la firma non diceva quale
        dichiarazione la cliente aveva davanti. Se intanto ne arrivava un'altra,
        si firmava senza averla vista, e quella finiva nella copia della firma."""
        doc = self.make_doc()
        health_url = f"/api/consents/clients/{self.client_obj.id}/health"
        seen = self.put(health_url, {"medications": "Eutirox"}).json()["updated_at"]
        newer = self.put(health_url, {"allergies": "Lattice"}).json()["updated_at"]
        # con una modifica, e anche senza toccare niente: firmando si conferma ciò che si è letto
        for health in ({"allergies": "Nichel", "expected_updated_at": seen}, {"expected_updated_at": seen},
                       {"expected_updated_at": None}):
            res = self.sign(doc, health=health)
            self.assertEqual(res.status_code, 412, res.content)
        self.assertFalse(ConsentSignature.objects.exists())
        self.assertEqual(HealthProfile.objects.get().allergies, "Lattice")
        # riletta la versione nuova, si firma e la copia è quella
        res = self.sign(doc, health={"expected_updated_at": newer})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["health_snapshot"]["allergies"], "Lattice")
        self.assertEqual(res.json()["health_snapshot"]["medications"], "Eutirox")

    def test_confirming_an_empty_declaration_does_not_create_one(self):
        res = self.sign(self.make_doc(), health={"expected_updated_at": None})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["health_snapshot"], {})
        self.assertFalse(HealthProfile.objects.exists())

    def test_an_appointment_of_another_client_is_refused(self):
        from apps.clients.models import Client

        other = Client.objects.create(salon=self.salon, first_name="Marta", phone="+393339998888")
        appt = self.appointment([self.laser], client=other)
        res = self.sign(self.make_doc(), appointment_id=appt.id)
        self.assertEqual(res.status_code, 404)


class SignatureFlagsTests(ConsentsTestCase):
    def test_a_privacy_signature_turns_the_card_flag_on_with_its_date(self):
        doc = self.make_doc(kind="privacy", service_ids=[])
        self.sign(doc)
        self.client_obj.refresh_from_db()
        self.assertTrue(self.client_obj.consents["privacy"])
        self.assertTrue(self.client_obj.consents["privacy_at"])
        # Il consenso marketing non si tocca.
        self.assertTrue(self.client_obj.consents["marketing"])

    def test_a_marketing_signature_grants_marketing_through_the_marketing_rules(self):
        self.client_obj.consents = {"privacy": True, "marketing": False}
        self.client_obj.save()
        doc = self.make_doc(kind="marketing", service_ids=[], requires_signature=False)
        res = self.sign(doc, channel="staff", signature_png="", accepted=True)
        self.assertEqual(res.status_code, 200, res.content)
        self.client_obj.refresh_from_db()
        self.assertTrue(self.client_obj.consents["marketing"])
        event = OutboxEvent.objects.get(event_type="client.marketing_consent")
        self.assertTrue(event.payload["marketing"])
        main = ConsentEvent.objects.get(client=self.client_obj, kind="marketing")
        self.assertEqual(main.source, "signature")

    def test_revoking_a_marketing_signature_revokes_marketing(self):
        doc = self.make_doc(kind="marketing", service_ids=[], requires_signature=False)
        sig = self.sign(doc, channel="staff", signature_png="", accepted=True).json()
        res = self.post(
            f"/api/consents/clients/{self.client_obj.id}/signatures/{sig['id']}/revoke",
            {"reason": "Chiesto dalla cliente"},
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(res.json()["valid"])
        self.assertEqual(res.json()["revoked_reason"], "Chiesto dalla cliente")
        self.client_obj.refresh_from_db()
        self.assertFalse(self.client_obj.consents["marketing"])
        self.assertTrue(self.client_obj.consents["marketing_revoked_at"])
        # La firma non si cancella: resta con la revoca.
        self.assertTrue(ConsentSignature.objects.filter(pk=sig["id"]).exists())
        again = self.post(f"/api/consents/clients/{self.client_obj.id}/signatures/{sig['id']}/revoke", {})
        self.assertEqual(again.status_code, 400)

    def test_the_reason_of_the_staff_does_not_reach_the_app(self):
        """Note dell'area 07, revisione del 22/12/2026."""
        self.enable_app()
        sig = self.sign(self.make_doc(), channel="staff").json()
        url = f"/api/consents/clients/{self.client_obj.id}/signatures/{sig['id']}/revoke"
        self.assertEqual(self.post(url, {"reason": "Firma messa sulla scheda sbagliata"}).status_code, 200)
        res = self.client.get("/api/consents/client/overview", **self.client_auth)
        self.assertEqual(res.status_code, 200, res.content)
        mine = [s for s in res.json()["signatures"] if s["id"] == sig["id"]]
        self.assertEqual([(s["valid"], s["revoked_reason"]) for s in mine], [(False, "")])

    def test_revoking_an_old_marketing_signature_keeps_the_consent_of_the_one_in_use(self):
        """Rilievo 14: firmata la v1 e la v2 in uso, la revoca della v1 non toglie il marketing."""
        doc = self.make_doc(kind="marketing", service_ids=[], requires_signature=False)
        old = self.sign(doc, channel="staff", signature_png="", accepted=True).json()
        res = self.put(f"/api/consents/documents/{doc.id}", {"body_it": "Consenso marketing v2"})
        v2 = res.json()["document"]
        from ..models import ConsentDocument

        self.sign(ConsentDocument.objects.get(pk=v2["id"]), channel="staff", signature_png="", accepted=True)
        url = f"/api/consents/clients/{self.client_obj.id}/signatures/%s/revoke"
        self.assertEqual(self.post(url % old["id"], {"reason": "Doppione"}).status_code, 200)
        self.client_obj.refresh_from_db()
        self.assertTrue(self.client_obj.consents["marketing"])
        self.assertFalse(ConsentEvent.objects.filter(kind="marketing", granted=False).exists())
        status = self.get(f"/api/consents/clients/{self.client_obj.id}").json()["documents"]
        self.assertEqual([d["status"] for d in status], ["signed"])

    def test_revoking_the_marketing_signature_in_use_revokes_even_with_an_old_one_left(self):
        """Nel dubbio vale la revoca: una firma rimasta solo sulla v1 non tiene acceso il marketing."""
        from ..models import ConsentDocument

        doc = self.make_doc(kind="marketing", service_ids=[], requires_signature=False)
        self.sign(doc, channel="staff", signature_png="", accepted=True)
        v2 = ConsentDocument.objects.get(pk=self.put(f"/api/consents/documents/{doc.id}", {"body_it": "v2"}).json()["document"]["id"])
        current = self.sign(v2, channel="staff", signature_png="", accepted=True).json()
        self.post(f"/api/consents/clients/{self.client_obj.id}/signatures/{current['id']}/revoke", {})
        self.client_obj.refresh_from_db()
        self.assertFalse(self.client_obj.consents["marketing"])

    def test_a_signature_on_an_archived_form_does_not_hold_the_consent(self):
        """07-01 della revisione del 22/12/2026: il modulo vecchio firmato e poi archiviato,
        sostituito da uno nuovo e non da una sua versione: revocata la firma su quello nuovo,
        il consenso restava acceso per quella su un modulo che non è più in uso."""
        for kind in ("marketing", "privacy"):
            with self.subTest(kind):
                old = self.make_doc(kind=kind, service_ids=[], title_it=f"{kind} vecchio")
                self.sign(old)
                new = self.make_doc(kind=kind, service_ids=[], title_it=f"{kind} nuovo")
                sig = self.sign(new).json()
                self.assertTrue(self.client.delete(f"/api/consents/documents/{old.id}", **self.auth).json()["archived"])
                self.client_obj.refresh_from_db()
                self.assertTrue(self.client_obj.consents[kind])
                url = f"/api/consents/clients/{self.client_obj.id}/signatures/{sig['id']}/revoke"
                self.assertEqual(self.post(url, {"reason": "Non voglio più"}).status_code, 200)
                self.client_obj.refresh_from_db()
                self.assertFalse(self.client_obj.consents[kind])

    def test_revoking_the_last_privacy_signature_turns_the_flag_off(self):
        doc = self.make_doc(kind="privacy", service_ids=[])
        first = self.sign(doc).json()
        second = self.sign(doc).json()
        url = f"/api/consents/clients/{self.client_obj.id}/signatures/%s/revoke"
        self.post(url % first["id"], {})
        self.client_obj.refresh_from_db()
        self.assertTrue(self.client_obj.consents["privacy"])
        self.post(url % second["id"], {})
        self.client_obj.refresh_from_db()
        self.assertFalse(self.client_obj.consents["privacy"])

    def test_a_signature_of_another_client_is_not_found(self):
        from apps.clients.models import Client

        other = Client.objects.create(salon=self.salon, first_name="Marta", phone="+393339998888")
        sig = self.sign(self.make_doc(), client=other).json()
        res = self.get(f"/api/consents/clients/{self.client_obj.id}/signatures/{sig['id']}")
        self.assertEqual(res.status_code, 404)

    def test_png_helper_is_a_real_png(self):
        """Il disegno di prova passa il controllo vero (Pillow), non solo la firma del file."""
        from ..signatures import decode_signature_png

        self.assertTrue(decode_signature_png(png_data_url()).startswith(b"\x89PNG"))


class SignatureBoundToTheTextReadTests(ConsentsTestCase):
    """Rilievo 30: la firma porta l'impronta del testo letto; se nel frattempo il
    modulo (mai firmato, quindi corretto sul posto) è cambiato, 409."""

    def test_a_text_corrected_while_she_reads_it_cannot_be_signed(self):
        doc = self.make_doc()
        read_hash = doc.content_hash
        # Il titolare corregge il testo mentre la cliente lo legge sul tablet.
        self.put(f"/api/consents/documents/{doc.id}", {"body_it": "Testo corretto"})
        doc.refresh_from_db()
        self.assertNotEqual(doc.content_hash, read_hash)
        res = self.sign(doc, content_hash=read_hash)
        self.assertEqual(res.status_code, 409)
        self.assertIn("cambiato", res.json()["detail"])
        self.assertFalse(ConsentSignature.objects.exists())
        # Riletto il testo nuovo, la firma passa e porta la sua impronta.
        res = self.sign(doc, content_hash=doc.content_hash)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(ConsentSignature.objects.get().content_hash, doc.content_hash)

    def test_the_same_from_the_app(self):
        self.enable_app()
        doc = self.make_doc(kind="privacy", service_ids=[])
        read_hash = doc.content_hash
        self.put(f"/api/consents/documents/{doc.id}", {"body_it": "Informativa aggiornata"})
        body = {"document_id": doc.id, "signature_png": png_data_url(), "content_hash": read_hash}
        res = self.post("/api/consents/client/signatures", body, auth=self.client_auth)
        self.assertEqual(res.status_code, 409)
        self.assertFalse(ConsentSignature.objects.exists())

    def test_without_the_fingerprint_it_signs_as_before(self):
        """Una dashboard aperta prima di questo controllo non manda l'impronta: firma come prima."""
        doc = self.make_doc()
        self.assertEqual(self.sign(doc).status_code, 200)

    def test_the_document_row_is_locked_while_signing(self):
        """Firma e correzione sul posto bloccano la stessa riga: non si incrociano."""
        from django.db import connection

        from common.testing import postgres_row_locks

        doc = self.make_doc()
        seen = []

        def spy(execute, sql, params, many, context):
            seen.append(sql)
            return execute(sql, params, many, context)

        with connection.execute_wrapper(spy), postgres_row_locks():
            res = self.sign(doc, content_hash=doc.content_hash)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(any("FOR UPDATE" in q and "consents_consentdocument" in q.split("FOR UPDATE")[0] for q in seen))
