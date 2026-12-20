"""Profili sede nei consensi: il controllo e la firma legata a una visita.

Le clienti, i loro moduli e la loro dichiarazione di salute sono condivisi fra
le sedi. La visita invece è della sua sede: per chi è limitato ad alcune sedi,
la visita di un'altra sede risponde 404 come negli endpoint dell'agenda, anche
quando la si chiede dal controllo dei consensi o la si lega a una firma. Chi
non ha sedi assegnate (tutti, finché il titolare non sceglie) vede come prima.
"""

from apps.core.models import Location

from .base import ConsentsTestCase, png_data_url


class ConsentsLocationAccessTests(ConsentsTestCase):
    def setUp(self):
        super().setUp()
        from apps.accounts.models import Membership

        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.nord = Location.objects.create(salon=self.salon, name="Nord")
        self.doc = self.make_doc()
        self.in_nord = self.appointment([self.laser])
        self.in_nord.location = self.nord
        self.in_nord.save(update_fields=["location"])
        self.everywhere = self.staff_with(["agenda", "clients"], email="tutte@theparlour.it")
        self.limited = self.staff_with(["agenda", "clients"], email="centro@theparlour.it")
        Membership.objects.get(user__email="centro@theparlour.it").locations.set([self.centro])

    def _check(self, appt, auth):
        return self.get(f"/api/consents/appointments/{appt.id}/check", auth=auth)

    def _sign(self, appt, auth):
        body = {
            "document_id": self.doc.id,
            "channel": "tablet",
            "signature_png": png_data_url(),
            "appointment_id": appt.id,
        }
        return self.post(f"/api/consents/clients/{self.client_obj.id}/signatures", body, auth=auth)

    # ---- senza sedi assegnate: com'era ---------------------------------------

    def test_without_locations_the_check_is_the_same_as_before(self):
        res = self._check(self.in_nord, self.everywhere)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual([m["document_id"] for m in res.json()["missing"]], [self.doc.id])

    def test_without_locations_a_signature_links_any_visit(self):
        res = self._sign(self.in_nord, self.everywhere)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.client_obj.consent_signatures.get().appointment_id, self.in_nord.id)

    # ---- limitata al Centro --------------------------------------------------

    def test_the_check_of_a_visit_of_another_location_is_404(self):
        self.assertEqual(self._check(self.in_nord, self.limited).status_code, 404)

    def test_the_check_of_her_location_and_of_a_visit_without_location_works(self):
        nowhere = self.appointment([self.laser], days=4)
        self.assertEqual(self._check(nowhere, self.limited).status_code, 200)
        self.in_nord.location = self.centro
        self.in_nord.save(update_fields=["location"])
        self.assertEqual(self._check(self.in_nord, self.limited).status_code, 200)

    def test_a_signature_cannot_be_linked_to_a_visit_of_another_location(self):
        res = self._sign(self.in_nord, self.limited)
        self.assertEqual(res.status_code, 404)
        self.assertFalse(self.client_obj.consent_signatures.exists())

    def test_the_client_consents_stay_shared(self):
        # la scheda dei consensi è della cliente, non della sede
        res = self.get(f"/api/consents/clients/{self.client_obj.id}", auth=self.limited)
        self.assertEqual(res.status_code, 200, res.content)
