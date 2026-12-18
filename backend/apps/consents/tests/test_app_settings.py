"""Gli interruttori della web app (rilievo 45): spenti di serie, la web app è quella di prima.

Senza configurazione un salone si ritrovava nell'app delle clienti «Privacy e
consensi» con la dichiarazione di salute (dati sanitari, art. 9 GDPR) e i
quattro canali marketing, senza averlo deciso.
"""

from apps.core.models import ActivityLog

from ..models import ConsentEvent, ConsentSettings, ConsentSignature, HealthProfile, MarketingPreference
from .base import ConsentsTestCase, png_data_url


class WithoutConfigurationTests(ConsentsTestCase):
    """Il salone che non accende niente: la web app non offre né salute né canali."""

    def test_the_app_is_told_that_nothing_is_on(self):
        res = self.get("/api/consents/client/settings", auth=self.client_auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json(), {"app_enabled": False, "health_enabled": False})
        # Leggere non crea la riga delle impostazioni.
        self.assertFalse(ConsentSettings.objects.exists())

    def test_the_client_endpoints_answer_404(self):
        doc = self.make_doc(kind="privacy", service_ids=[])
        sig = self.sign(doc).json()
        reads = [
            "/api/consents/client/overview",
            f"/api/consents/client/documents/{doc.id}",
            f"/api/consents/client/signatures/{sig['id']}",
        ]
        for url in reads:
            res = self.get(url, auth=self.client_auth)
            self.assertEqual(res.status_code, 404, url)
            self.assertIn("non sono attivi", res.json()["detail"])

    def test_the_app_does_not_offer_the_health_declaration(self):
        res = self.put("/api/consents/client/health", {"allergies": "Nichel", "pregnancy": "pregnant"}, auth=self.client_auth)
        self.assertEqual(res.status_code, 404)
        self.assertFalse(HealthProfile.objects.exists())

    def test_the_client_cannot_write_channels_nor_sign(self):
        res = self.put("/api/consents/client/preferences", {"channels": {"sms": False}}, auth=self.client_auth)
        self.assertEqual(res.status_code, 404)
        self.assertFalse(MarketingPreference.objects.exists())
        doc = self.make_doc(kind="privacy", service_ids=[])
        res = self.post("/api/consents/client/signatures", {"document_id": doc.id, "signature_png": png_data_url()}, auth=self.client_auth)
        self.assertEqual(res.status_code, 404)
        self.assertFalse(ConsentSignature.objects.exists())
        self.assertFalse(ConsentEvent.objects.exists())

    def test_the_old_app_marketing_toggle_still_works(self):
        """L'interruttore «Offerte e promozioni» del Profilo c'era già: resta com'era."""
        res = self.post("/api/marketing/client/marketing-consent", {"accepted": False}, auth=self.client_auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.client_obj.refresh_from_db()
        self.assertFalse(self.client_obj.consents["marketing"])

    def test_the_staff_side_does_not_depend_on_it(self):
        doc = self.make_doc()
        self.assertEqual(self.sign(doc).status_code, 200)
        res = self.put(f"/api/consents/clients/{self.client_obj.id}/health", {"allergies": "Nichel"})
        self.assertEqual(res.status_code, 200, res.content)
        data = self.get(f"/api/consents/clients/{self.client_obj.id}").json()
        self.assertEqual(data["health"]["allergies"], "Nichel")
        self.assertFalse(data["app_enabled"])
        self.assertFalse(data["app_health"])


class AppWithoutHealthTests(ConsentsTestCase):
    """«Privacy e consensi» acceso, la dichiarazione di salute no."""

    def setUp(self):
        super().setUp()
        self.enable_app(health=False)

    def test_the_overview_has_no_health_and_writing_it_is_refused(self):
        data = self.get("/api/consents/client/overview", auth=self.client_auth).json()
        self.assertIsNone(data["health"])
        self.assertTrue(data["preferences"]["marketing"])
        res = self.put("/api/consents/client/health", {"allergies": "Nichel"}, auth=self.client_auth)
        self.assertEqual(res.status_code, 404)
        self.assertFalse(HealthProfile.objects.exists())
        settings = self.get("/api/consents/client/settings", auth=self.client_auth).json()
        self.assertEqual(settings, {"app_enabled": True, "health_enabled": False})

    def test_she_signs_but_cannot_slip_in_a_health_declaration(self):
        doc = self.make_doc(service_ids=[])
        body = {"document_id": doc.id, "signature_png": png_data_url(), "health": {"allergies": "Nichel"}}
        res = self.post("/api/consents/client/signatures", body, auth=self.client_auth)
        self.assertEqual(res.status_code, 400)
        self.assertFalse(HealthProfile.objects.exists())
        del body["health"]
        res = self.post("/api/consents/client/signatures", body, auth=self.client_auth)
        self.assertEqual(res.status_code, 200, res.content)

    def test_the_health_switch_alone_does_nothing(self):
        ConsentSettings.objects.filter(salon=self.salon).update(app_enabled=False, app_health=True)
        self.assertEqual(self.get("/api/consents/client/overview", auth=self.client_auth).status_code, 404)
        self.assertEqual(self.put("/api/consents/client/health", {"allergies": "x"}, auth=self.client_auth).status_code, 404)


class SettingsEndpointTests(ConsentsTestCase):
    url = "/api/consents/settings"

    def test_defaults_are_off_and_reading_writes_nothing(self):
        res = self.get(self.url)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json(), {"app_enabled": False, "app_health": False, "updated_at": None})
        self.assertFalse(ConsentSettings.objects.exists())

    def test_the_owner_turns_them_on_one_at_a_time(self):
        res = self.put(self.url, {"app_enabled": True})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.json()["app_enabled"], res.json()["app_health"]), (True, False))
        # Un campo assente resta com'è (una dashboard vecchia manda solo quello che conosce).
        res = self.put(self.url, {"app_health": True})
        self.assertEqual((res.json()["app_enabled"], res.json()["app_health"]), (True, True))
        current = ConsentSettings.objects.get(salon=self.salon)
        self.assertEqual(current.updated_by_id, self.owner.id)
        self.assertEqual(ActivityLog.objects.filter(type="consent_settings.updated").count(), 2)
        overview = self.get("/api/consents/client/overview", auth=self.client_auth)
        self.assertEqual(overview.status_code, 200)
        self.assertFalse(overview.json()["health"]["declared"])

    def test_only_the_owner_writes_them(self):
        auth = self.staff_with(["clients"])
        self.assertEqual(self.get(self.url, auth=auth).status_code, 200)
        res = self.put(self.url, {"app_enabled": True}, auth=auth)
        self.assertEqual(res.status_code, 403)
        self.assertFalse(ConsentSettings.objects.exists())

    def test_without_the_clients_permission_they_are_not_readable(self):
        auth = self.staff_with(["agenda"])
        self.assertEqual(self.get(self.url, auth=auth).status_code, 403)
