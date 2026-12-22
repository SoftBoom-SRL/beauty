"""Dichiarazione di salute: revisioni, conflitti, registro senza contenuti sanitari."""

from apps.core.models import ActivityLog

from ..models import HealthProfile, HealthProfileRevision
from .base import ConsentsTestCase


class HealthTests(ConsentsTestCase):
    def url(self):
        return f"/api/consents/clients/{self.client_obj.id}/health"

    def test_a_client_without_a_declaration_reads_empty(self):
        data = self.get(f"/api/consents/clients/{self.client_obj.id}").json()["health"]
        self.assertFalse(data["declared"])
        self.assertFalse(data["has_alerts"])
        self.assertEqual(data["allergies"], "")
        self.assertFalse(HealthProfile.objects.exists())

    def test_every_change_leaves_a_revision(self):
        res = self.put(self.url(), {"allergies": "Nichel", "pregnancy": "breastfeeding"})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["has_alerts"])
        self.assertEqual(res.json()["updated_via"], "dashboard")
        self.put(self.url(), {"medications": "Antistaminici"})
        revisions = self.get(self.url() + "/revisions").json()
        self.assertEqual(len(revisions), 2)
        self.assertEqual(revisions[0]["changed_fields"], ["medications"])
        self.assertEqual(revisions[0]["data"]["allergies"], "Nichel")
        self.assertEqual(sorted(revisions[1]["changed_fields"]), ["allergies", "pregnancy"])

    def test_an_unchanged_save_leaves_no_revision(self):
        self.put(self.url(), {"allergies": "Nichel"})
        self.put(self.url(), {"allergies": "Nichel"})
        self.assertEqual(HealthProfileRevision.objects.count(), 1)

    def test_the_activity_log_names_the_fields_not_their_content(self):
        """Il registro attività lo legge anche chi non vede le schede."""
        self.put(self.url(), {"allergies": "Nichel"})
        log = ActivityLog.objects.get(type="client.health_updated")
        self.assertNotIn("Nichel", log.summary)
        self.assertNotIn("Nichel", str(log.payload))
        self.assertEqual(log.payload["fields"], ["allergies"])

    def test_a_stale_copy_gets_412(self):
        first = self.put(self.url(), {"allergies": "Nichel"}).json()
        self.put(self.url(), {"allergies": "Nichel, lattice"})
        res = self.put(self.url(), {"allergies": "Niente", "expected_updated_at": first["updated_at"]})
        self.assertEqual(res.status_code, 412)
        current = self.put(self.url(), {"notes": "ok"}).json()
        res = self.put(self.url(), {"notes": "ok 2", "expected_updated_at": current["updated_at"]})
        self.assertEqual(res.status_code, 200, res.content)

    def test_the_first_declaration_does_not_overwrite_one_born_meanwhile(self):
        """11-02 della revisione del 22/12/2026: chi compilava una dichiarazione
        ancora vuota non diceva di averla vista vuota, e se la cliente l'aveva
        appena data dall'app la sovrascriveva senza saperlo."""
        self.put(self.url(), {"allergies": "Lattice"})
        res = self.put(self.url(), {"allergies": "Nichel", "expected_updated_at": None})
        self.assertEqual(res.status_code, 412)
        self.assertEqual(HealthProfile.objects.get().allergies, "Lattice")

    def test_null_is_right_when_there_is_no_declaration_yet(self):
        res = self.put(self.url(), {"allergies": "Nichel", "expected_updated_at": None})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(HealthProfile.objects.get().allergies, "Nichel")

    def test_an_unknown_pregnancy_value_is_refused(self):
        res = self.put(self.url(), {"pregnancy": "forse"})
        self.assertIn(res.status_code, (400, 422))
        self.assertFalse(HealthProfile.objects.exists())

    def test_health_needs_the_clients_permission(self):
        auth = self.staff_with(["agenda"])
        self.assertEqual(self.put(self.url(), {"allergies": "X"}, auth=auth).status_code, 403)
        self.assertEqual(self.get(self.url() + "/revisions", auth=auth).status_code, 403)
