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

    def test_the_card_toggle_is_recorded_too_without_a_source(self):
        """Il consenso cambiato dalla scheda (PUT /api/clients) finisce nel registro."""
        from common.testing import put_json

        res = put_json(self.client, f"/api/clients/{self.client_obj.id}", {"consents": {"marketing": False}}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        main = ConsentEvent.objects.get(kind="marketing")
        self.assertFalse(main.granted)
        self.assertEqual(main.source, "")

    def test_preferences_need_the_clients_permission(self):
        auth = self.staff_with(["agenda"])
        self.assertEqual(self.put(self.url(), {"channels": {"sms": False}}, auth=auth).status_code, 403)
