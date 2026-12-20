"""Eliminare una sede: la regola unica di API e admin (`services.location_delete_blocker`).

Le regole stavano dentro l'endpoint `DELETE /api/core/locations/{id}`: l'admin
di Django chiamava `delete()` direttamente, e da /admin/ si eliminava la sede
con le sue cabine (che tornavano «per tutte le sedi» e vincolavano le altre),
quella collegata a Treatwell o l'unica sede di un membro del team.
"""

from django.test import TestCase

from apps.catalog.models import Cabin

from ..models import Location, Salon
from ..services import location_delete_blocker
from .base import _owner


class _Locations(TestCase):
    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.nord = Location.objects.create(salon=self.salon, name="Nord")


class LocationDeleteBlockerTests(_Locations):
    def test_a_free_location_can_go(self):
        self.assertIsNone(location_delete_blocker(self.nord))

    def test_the_last_location_stays(self):
        self.nord.delete()
        self.assertEqual(location_delete_blocker(self.centro), "Impossibile eliminare l'unica sede")

    def test_deleting_every_location_together_is_stopped(self):
        self.assertEqual(
            location_delete_blocker(self.nord, deleting=[self.centro.id, self.nord.id]),
            "Il salone resterebbe senza sedi",
        )

    def test_a_location_with_its_cabins_stays(self):
        Cabin.objects.create(salon=self.salon, name="Cabina laser", location=self.nord)
        self.assertIn("Cabina laser", location_delete_blocker(self.nord))

    def test_the_only_location_of_a_member_stays(self):
        from apps.accounts.models import Membership, User

        user = User.objects.create_user(email="banco@parlour.it", password="pw-lunga-123")
        Membership.objects.create(user=user, salon=self.salon).locations.set([self.nord])
        self.assertIn("banco@parlour.it", location_delete_blocker(self.nord))

    def test_the_api_answers_with_the_same_reason(self):
        Cabin.objects.create(salon=self.salon, name="Cabina laser", location=self.nord)
        res = self.client.delete(f"/api/core/locations/{self.nord.id}", **_owner(self.salon))
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["detail"], location_delete_blocker(self.nord))


class LocationAdminDeleteTests(_Locations):
    def setUp(self):
        super().setUp()
        from apps.accounts.models import User

        self.client.force_login(User.objects.create_superuser(email="root@x.it", password="pw-lunga-123"))

    def test_the_admin_does_not_delete_a_location_with_its_cabins(self):
        cabin = Cabin.objects.create(salon=self.salon, name="Cabina laser", location=self.nord)
        url = f"/admin/core/location/{self.nord.pk}/delete/"
        page = self.client.get(url)
        self.assertContains(page, "Cabina laser")
        self.client.post(url, {"post": "yes"})
        self.assertTrue(Location.objects.filter(pk=self.nord.pk).exists())
        cabin.refresh_from_db()
        self.assertEqual(cabin.location, self.nord)

    def test_the_admin_does_not_delete_every_location_of_a_salon(self):
        self.client.post("/admin/core/location/", {
            "action": "delete_selected", "_selected_action": [self.centro.pk, self.nord.pk], "post": "yes",
        })
        self.assertEqual(Location.objects.filter(salon=self.salon).count(), 2)

    def test_the_admin_does_not_delete_together_every_location_of_a_member_or_an_invitation(self):
        # Eliminate insieme Nord e Sud, la receptionist limitata a Nord e Sud (e
        # l'invito in attesa con le stesse sedi) restava senza sedi, cioè con
        # tutte: la regola guardava una sede alla volta, e nessuna delle due era
        # «l'unica» sua. Centro resta, quindi il salone una sede ce l'ha.
        from apps.accounts.models import Invitation, Membership, Role, User

        sud = Location.objects.create(salon=self.salon, name="Sud")
        user = User.objects.create_user(email="banco@parlour.it", password="pw-lunga-123")
        Membership.objects.create(user=user, salon=self.salon).locations.set([self.nord, sud])
        role = Role.objects.create(salon=self.salon, name="Reception", scopes=["agenda"])
        Invitation.objects.create(salon=self.salon, email="nuova@parlour.it", role=role).locations.set(
            [self.nord, sud]
        )
        self.assertIsNone(location_delete_blocker(self.nord))  # da sola si può: le resta Sud
        reason = location_delete_blocker(self.nord, deleting=[self.nord.id, sud.id])
        self.assertIn("banco@parlour.it", reason)
        self.assertIn("nuova@parlour.it (invito)", reason)
        self.client.post("/admin/core/location/", {
            "action": "delete_selected", "_selected_action": [self.nord.pk, sud.pk], "post": "yes",
        })
        self.assertEqual(Location.objects.filter(salon=self.salon).count(), 3)

    def test_the_admin_deletes_a_free_location_as_before(self):
        res = self.client.post(f"/admin/core/location/{self.nord.pk}/delete/", {"post": "yes"})
        self.assertEqual(res.status_code, 302, res.content)
        self.assertFalse(Location.objects.filter(pk=self.nord.pk).exists())
