"""Preferenze marketing per canale: il consenso principale resta il cancello, i canali restringono."""

from apps.core.models import OutboxEvent

from ..models import ConsentEvent, MarketingPreference
from ..preferences import channel_allowed
from .base import ConsentsTestCase


class WithoutPreferencesTests(ConsentsTestCase):
    """Le clienti di oggi non hanno preferenze: tutto come prima."""

    def test_every_channel_follows_the_main_consent(self):
        self.assertTrue(channel_allowed(self.client_obj, "whatsapp"))
        self.client_obj.consents = {"marketing": False}
        self.client_obj.save()
        self.assertFalse(channel_allowed(self.client_obj, "whatsapp"))

    def test_the_yourang_consent_event_keeps_its_old_shape(self):
        from apps.marketing.consent import marketing_consent_changed

        marketing_consent_changed(self.client_obj, accepted=False)
        event = OutboxEvent.objects.get(event_type="client.marketing_consent")
        self.assertEqual(event.payload, {
            "client_id": self.client_obj.id, "phone": self.client_obj.phone, "lang": "it", "marketing": False,
        })

    def test_the_whatsapp_marketing_automation_is_unchanged(self):
        from apps.automations.models import Automation
        from apps.automations.whatsapp import skip_reason

        automation = Automation(salon=self.salon, name="Promo", template_category="MARKETING", conditions={})
        self.assertEqual(skip_reason(automation, self.client_obj), "")


class ChannelPreferenceTests(ConsentsTestCase):
    def url(self):
        return f"/api/consents/clients/{self.client_obj.id}/preferences"

    def test_revoking_a_channel_is_recorded_and_sent_to_yourang(self):
        res = self.put(self.url(), {"channels": {"whatsapp": False}})
        self.assertEqual(res.status_code, 200, res.content)
        prefs = {c["channel"]: c for c in res.json()["channels"]}
        self.assertFalse(prefs["whatsapp"]["allowed"])
        self.assertFalse(prefs["whatsapp"]["effective"])
        self.assertTrue(prefs["email"]["effective"])
        event = ConsentEvent.objects.get(kind="channel")
        self.assertEqual((event.channel, event.granted, event.source), ("whatsapp", False, "dashboard"))
        self.assertEqual(event.actor_id, self.owner.id)
        outbox = OutboxEvent.objects.get(event_type="client.marketing_consent")
        self.assertTrue(outbox.payload["marketing"])
        self.assertEqual(outbox.payload["channels"], {"whatsapp": False, "email": True, "sms": True, "phone": True})
        # Il consenso principale non cambia.
        self.client_obj.refresh_from_db()
        self.assertTrue(self.client_obj.consents["marketing"])

    def test_the_same_choice_twice_records_nothing_new(self):
        self.put(self.url(), {"channels": {"whatsapp": False}})
        self.put(self.url(), {"channels": {"whatsapp": False, "email": True}})
        self.assertEqual(ConsentEvent.objects.filter(kind="channel").count(), 1)
        self.assertEqual(OutboxEvent.objects.filter(event_type="client.marketing_consent").count(), 1)
        self.assertEqual(MarketingPreference.objects.count(), 1)

    def test_a_revoked_channel_stops_the_whatsapp_marketing_automation(self):
        from apps.automations.models import Automation
        from apps.automations.whatsapp import skip_reason

        self.put(self.url(), {"channels": {"whatsapp": False}})
        self.client_obj.refresh_from_db()
        promo = Automation(salon=self.salon, name="Promo", template_category="MARKETING", conditions={})
        self.assertIn("WhatsApp", skip_reason(promo, self.client_obj))
        # Un promemoria di servizio non è marketing: parte lo stesso.
        reminder = Automation(salon=self.salon, name="Promemoria", template_category="UTILITY", conditions={})
        self.assertEqual(skip_reason(reminder, self.client_obj), "")

    def test_revoking_the_main_consent_revokes_every_channel(self):
        """Il principale passa dal marketing: data della revoca, evento a Yourang, registro."""
        res = self.put(self.url(), {"marketing": False})
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        self.assertFalse(data["marketing"])
        self.assertTrue(data["marketing_revoked_at"])
        self.assertFalse(any(c["effective"] for c in data["channels"]))
        self.client_obj.refresh_from_db()
        self.assertFalse(self.client_obj.consents["marketing"])
        main = ConsentEvent.objects.get(kind="marketing")
        self.assertEqual((main.granted, main.source, main.actor_id), (False, "dashboard", self.owner.id))
        self.assertFalse(OutboxEvent.objects.get(event_type="client.marketing_consent").payload["marketing"])

    def test_a_channel_revoked_before_stays_revoked_when_marketing_comes_back(self):
        self.put(self.url(), {"channels": {"sms": False}})
        self.put(self.url(), {"marketing": False})
        data = self.put(self.url(), {"marketing": True}).json()
        prefs = {c["channel"]: c["effective"] for c in data["channels"]}
        self.assertEqual(prefs, {"whatsapp": True, "email": True, "sms": False, "phone": True})

    def test_an_unknown_channel_is_refused(self):
        res = self.put(self.url(), {"channels": {"piccione": False}})
        self.assertIn(res.status_code, (400, 422))
        self.assertFalse(MarketingPreference.objects.exists())

    def test_the_card_toggle_is_recorded_too_with_who_and_how(self):
        """Il consenso cambiato dalla scheda (PUT /api/clients) finisce nel registro, con fonte e autore."""
        from common.testing import put_json

        res = put_json(self.client, f"/api/clients/{self.client_obj.id}", {"consents": {"marketing": False}}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        main = ConsentEvent.objects.get(kind="marketing")
        self.assertFalse(main.granted)
        self.assertEqual((main.source, main.actor_id), ("dashboard", self.owner.id))

    def test_preferences_need_the_clients_permission(self):
        auth = self.staff_with(["agenda"])
        self.assertEqual(self.put(self.url(), {"channels": {"sms": False}}, auth=auth).status_code, 403)


class WithdrawnAfterSigningTests(ConsentsTestCase):
    """07-08 della revisione del 22/12/2026: il modulo firmato con il consenso della scheda spento."""

    def row(self, doc):
        body = self.get(f"/api/consents/clients/{self.client_obj.id}").json()
        return next(d for d in body["documents"] if d["document_id"] == doc.id)

    def test_promotions_turned_off_after_signing_show_next_to_the_form(self):
        doc = self.make_doc(kind="marketing", service_ids=[])
        self.assertEqual((self.row(doc)["status"], self.row(doc)["consent_withdrawn"]), ("missing", False))
        self.sign(doc)
        self.assertEqual((self.row(doc)["status"], self.row(doc)["consent_withdrawn"]), ("signed", False))
        self.put(f"/api/consents/clients/{self.client_obj.id}/preferences", {"marketing": False})
        row = self.row(doc)
        self.assertEqual((row["status"], row["consent_withdrawn"]), ("signed", True))
        self.client_obj.refresh_from_db()
        self.assertEqual(row["consent_withdrawn_at"], self.client_obj.consents["marketing_revoked_at"])
        # la firma resta valida (è una prova), e chi ci ripensa firma di nuovo
        self.assertTrue(self.get(f"/api/consents/clients/{self.client_obj.id}").json()["signatures"][0]["valid"])
        self.assertEqual(self.sign(doc).status_code, 200)
        self.assertEqual(self.row(doc), {**row, "consent_withdrawn": False, "consent_withdrawn_at": None})

    def test_privacy_turned_off_from_the_card_too(self):
        doc = self.make_doc(kind="privacy", service_ids=[])
        self.sign(doc)
        self.put(f"/api/clients/{self.client_obj.id}", {"consents": {"privacy": False}})
        self.assertTrue(self.row(doc)["consent_withdrawn"])

    def test_an_informed_consent_has_no_consent_on_the_card(self):
        doc = self.make_doc()
        self.sign(doc)
        self.assertFalse(self.row(doc)["consent_withdrawn"])


class ConsentRegisterTests(ConsentsTestCase):
    """Rilievo 13: il registro dice quando, come e da chi è stato raccolto ogni consenso.

    Prima la scheda creata con privacy e marketing non lasciava nessuna riga, il
    flag privacy cambiato nemmeno, e le revoche dalla scheda restavano senza
    fonte né autore.
    """

    def rows(self, client=None, **filters):
        client = client or self.client_obj
        return list(
            ConsentEvent.objects.filter(client=client, **filters)
            .order_by("id")
            .values_list("kind", "granted", "source", "actor_id")
        )

    def test_the_consents_given_when_the_card_is_created_are_recorded(self):
        from apps.clients.models import Client

        res = self.post("/api/clients/", {
            "first_name": "Maria", "phone": "+393334445566",
            "consents": {"privacy": True, "marketing": True},
        })
        self.assertEqual(res.status_code, 200, res.content)
        maria = Client.objects.get(pk=res.json()["id"])
        self.assertEqual(self.rows(maria), [
            ("privacy", True, "dashboard", self.owner.id),
            ("marketing", True, "dashboard", self.owner.id),
        ])
        self.assertEqual(ConsentEvent.objects.filter(client=maria).first().note, "Scheda creata")

    def test_a_card_created_without_consents_records_nothing(self):
        from apps.clients.models import Client

        res = self.post("/api/clients/", {"first_name": "Lia", "phone": "+393334445567"})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.rows(Client.objects.get(pk=res.json()["id"])), [])

    def test_changes_from_the_card_say_who_and_how(self):
        url = f"/api/clients/{self.client_obj.id}"
        self.assertEqual(self.put(url, {"consents": {"marketing": False}}).status_code, 200)
        self.assertEqual(self.put(url, {"consents": {"privacy": True}}).status_code, 200)
        self.assertEqual(self.put(url, {"consents": {"privacy": False}}).status_code, 200)
        self.assertEqual(self.put(url, {"whatsapp_reminders": False}).status_code, 200)
        self.assertEqual(self.rows(), [
            ("marketing", False, "dashboard", self.owner.id),
            ("privacy", True, "dashboard", self.owner.id),
            ("privacy", False, "dashboard", self.owner.id),
            ("reminders", False, "dashboard", self.owner.id),
        ])
        # Un salvataggio che non tocca i consensi non scrive righe.
        self.assertEqual(self.put(url, {"last_name": "Neri", "consents": {"privacy": False}}).status_code, 200)
        self.assertEqual(len(self.rows()), 4)

    def test_the_contact_form_records_a_new_contact_with_its_source(self):
        from apps.clients.models import Client

        res = self.client.post("/api/clients/public/hook", {
            "salon_slug": "the-parlour", "first_name": "Gaia", "phone": "3337778888",
            "marketing": True, "privacy": True,
        }, content_type="application/json")
        self.assertEqual(res.status_code, 200, res.content)
        gaia = Client.objects.get(salon=self.salon, first_name="Gaia")
        self.assertEqual(self.rows(gaia), [("privacy", True, "form", None), ("marketing", True, "form", None)])
        self.assertEqual(ConsentEvent.objects.filter(client=gaia).first().ip, "127.0.0.1")

    def test_the_contact_form_records_the_consents_it_gives_to_a_known_client(self):
        self.client_obj.consents = {"privacy": False, "marketing": False}
        self.client_obj.save()
        res = self.client.post("/api/clients/public/hook", {
            "salon_slug": "the-parlour", "first_name": "Sofia", "phone": self.client_obj.phone,
            "marketing": True, "privacy": True,
        }, content_type="application/json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.rows(), [("privacy", True, "form", None), ("marketing", True, "form", None)])

    def test_the_reminders_toggle_of_the_app_is_recorded(self):
        res = self.put("/api/auth/client/me", {"whatsapp_reminders": False}, auth=self.client_auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.rows(), [("reminders", False, "app", None)])
        self.assertEqual(ConsentEvent.objects.get(client=self.client_obj).ip, "127.0.0.1")

    def test_the_privacy_flag_set_by_a_signature_is_recorded(self):
        doc = self.make_doc(kind="privacy", service_ids=[])
        sig = self.sign(doc).json()
        self.assertIn(("privacy", True, "signature", self.owner.id), self.rows())
        self.post(f"/api/consents/clients/{self.client_obj.id}/signatures/{sig['id']}/revoke", {})
        self.assertEqual(self.rows(kind="privacy"), [
            ("privacy", True, "signature", self.owner.id),
            ("privacy", False, "dashboard", self.owner.id),
        ])

    def test_an_ip_that_is_not_an_address_is_not_stored(self):
        """«unknown» (nessun REMOTE_ADDR) nella colonna inet di PostgreSQL farebbe fallire il salvataggio."""
        from ..preferences import record_event

        event = record_event(self.client_obj, "privacy", True, source="form", ip="unknown")
        event.refresh_from_db()
        self.assertIsNone(event.ip)


class ChannelFieldsTests(ConsentsTestCase):
    """I canali per gli strumenti esterni: tutte le clienti di un elenco in una query sola."""

    def test_one_query_for_the_whole_list(self):
        from apps.clients.models import Client

        from ..preferences import channel_fields

        others = [
            Client.objects.create(salon=self.salon, first_name=f"C{i}", phone=f"+39333000010{i}", consents={"marketing": True})
            for i in range(5)
        ]
        MarketingPreference.objects.create(salon=self.salon, client=others[0], channel="sms", allowed=False)
        with self.assertNumQueries(1):
            fields = channel_fields([self.client_obj, *others])
        self.assertFalse(fields[others[0].id]["marketing_sms"])
        self.assertTrue(fields[others[1].id]["marketing_sms"])
        self.assertTrue(fields[self.client_obj.id]["marketing_whatsapp"])
        with self.assertNumQueries(0):
            self.assertEqual(channel_fields([]), {})
