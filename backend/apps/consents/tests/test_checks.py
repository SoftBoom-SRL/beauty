"""Avvisi nel dettaglio della visita: consensi informati da firmare e allergie dichiarate."""

from .base import ConsentsTestCase


class AppointmentCheckTests(ConsentsTestCase):
    def check(self, appt, auth=None):
        res = self.get(f"/api/consents/appointments/{appt.id}/check", auth=auth)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_without_documents_nor_declarations_there_is_no_warning(self):
        """Il salone di oggi: nessun avviso, niente cambia nel dettaglio."""
        appt = self.appointment([self.laser])
        self.assertEqual(self.check(appt), {"missing": [], "has_alerts": False, "health": None})

    def test_an_unsigned_informed_consent_of_the_visit_is_reported(self):
        doc = self.make_doc()
        appt = self.appointment([self.laser, self.manicure])
        data = self.check(appt)
        self.assertEqual(len(data["missing"]), 1)
        self.assertEqual(data["missing"][0]["document_id"], doc.id)
        self.assertEqual(data["missing"][0]["status"], "missing")
        self.assertEqual(data["missing"][0]["service_ids"], [self.laser.id])

    def test_a_consent_for_other_services_is_not_reported(self):
        self.make_doc()
        appt = self.appointment([self.manicure])
        self.assertEqual(self.check(appt)["missing"], [])

    def test_once_signed_the_warning_goes_away_and_comes_back_as_outdated_with_a_new_version(self):
        doc = self.make_doc()
        appt = self.appointment([self.laser])
        self.sign(doc)
        self.assertEqual(self.check(appt)["missing"], [])
        new = self.put(f"/api/consents/documents/{doc.id}", {"body_it": "Testo aggiornato"}).json()["document"]
        data = self.check(appt)
        self.assertEqual(data["missing"][0]["document_id"], new["id"])
        self.assertEqual(data["missing"][0]["status"], "outdated")

    def test_a_revoked_signature_counts_as_missing(self):
        doc = self.make_doc()
        appt = self.appointment([self.laser])
        sig = self.sign(doc).json()
        self.post(f"/api/consents/clients/{self.client_obj.id}/signatures/{sig['id']}/revoke", {})
        self.assertEqual(self.check(appt)["missing"][0]["status"], "missing")

    def test_an_archived_document_is_not_reported(self):
        doc = self.make_doc()
        self.put(f"/api/consents/documents/{doc.id}", {"is_active": False})
        self.assertEqual(self.check(self.appointment([self.laser]))["missing"], [])

    def test_declared_allergies_are_reported(self):
        self.put(f"/api/consents/clients/{self.client_obj.id}/health", {"allergies": "Nichel"})
        data = self.check(self.appointment([self.manicure]))
        self.assertTrue(data["has_alerts"])
        self.assertEqual(data["health"]["allergies"], "Nichel")

    def test_a_declaration_without_alerts_is_not_reported(self):
        self.put(f"/api/consents/clients/{self.client_obj.id}/health", {"pregnancy": "no", "medications": "Nessuno"})
        data = self.check(self.appointment([self.manicure]))
        self.assertFalse(data["has_alerts"])
        self.assertIsNone(data["health"])

    def test_the_agenda_permission_is_enough(self):
        """Chi fa il trattamento deve sapere dell'allergia anche senza il permesso clienti."""
        appt = self.appointment([self.laser])
        self.check(appt, auth=self.staff_with(["agenda"]))
        res = self.get(f"/api/consents/appointments/{appt.id}/check", auth=self.staff_with(["sales"], email="cassa@theparlour.it"))
        self.assertEqual(res.status_code, 403)

    def test_with_the_agenda_permission_only_the_alert_is_shown(self):
        """Col solo permesso agenda arrivavano anche farmaci e note della dichiarazione, che
        dalla scheda cliente quella persona non può leggere: ora solo le voci dell'avviso."""
        self.put(f"/api/consents/clients/{self.client_obj.id}/health", {
            "allergies": "Nichel", "pregnancy": "pregnant", "medications": "Cardioaspirina", "notes": "Ansia dal dentista",
        })
        appt = self.appointment([self.manicure])
        agenda_only = self.check(appt, auth=self.staff_with(["agenda"]))["health"]
        self.assertEqual((agenda_only["allergies"], agenda_only["pregnancy"]), ("Nichel", "pregnant"))
        self.assertEqual((agenda_only["medications"], agenda_only["notes"], agenda_only["updated_by_name"]), ("", "", ""))
        # Chi vede le clienti legge la dichiarazione intera, come dalla scheda.
        full = self.check(appt, auth=self.staff_with(["agenda", "clients"], email="schede@theparlour.it"))["health"]
        self.assertEqual((full["medications"], full["notes"]), ("Cardioaspirina", "Ansia dal dentista"))
