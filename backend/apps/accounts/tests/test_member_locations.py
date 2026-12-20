"""Profili sede: il titolare assegna a un membro le sedi di cui vede i dati.

Vuoto = tutte le sedi, ed è lo stato di chi c'era prima: finché il titolare
non sceglie, nessuno vede meno di prima. Le regole di concessione sono quelle
dei ruoli: nessuno allarga a sé o agli altri quello che non ha.
"""

from django.test import TestCase

from apps.core.models import Location, Salon
from common.testing import bearer, post_json

from ..models import Membership, Role, User


class MemberLocationsTests(TestCase):
    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.nord = Location.objects.create(salon=self.salon, name="Nord")
        self.sud = Location.objects.create(salon=self.salon, name="Sud")
        self.owner = User.objects.create_user(email="sole@parlour.it", password="x")
        self.owner_m = Membership.objects.create(user=self.owner, salon=self.salon, is_owner=True)
        self.manager_role = Role.objects.create(salon=self.salon, name="Capo sede di prova", scopes=["team", "agenda"])
        self.desk_role = Role.objects.create(salon=self.salon, name="Banco di prova", scopes=["agenda"])
        self.manager = User.objects.create_user(email="capo@parlour.it", password="x")
        self.manager_m = Membership.objects.create(user=self.manager, salon=self.salon, role=self.manager_role)
        self.desk = User.objects.create_user(email="banco@parlour.it", password="x")
        self.desk_m = Membership.objects.create(user=self.desk, salon=self.salon, role=self.desk_role)

    def _set(self, actor, membership, ids):
        return post_json(
            self.client, f"/api/auth/members/{membership.id}/locations", {"location_ids": ids},
            **bearer(actor, self.salon),
        )

    def test_nobody_has_locations_until_the_owner_chooses(self):
        members = self.client.get("/api/auth/members", **bearer(self.owner, self.salon)).json()
        self.assertEqual({m["id"]: m["location_ids"] for m in members}, {
            self.owner_m.id: [], self.manager_m.id: [], self.desk_m.id: [],
        })
        me = self.client.get("/api/auth/me", **bearer(self.desk, self.salon)).json()
        self.assertIsNone(me["location_ids"])

    def test_the_owner_assigns_and_the_session_says_so(self):
        res = self._set(self.owner, self.desk_m, [self.nord.id])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location_ids"], [self.nord.id])
        me = self.client.get("/api/auth/me", **bearer(self.desk, self.salon)).json()
        self.assertEqual(me["location_ids"], [self.nord.id])
        # e lista vuota = di nuovo tutte
        self.assertEqual(self._set(self.owner, self.desk_m, []).json()["location_ids"], [])
        me = self.client.get("/api/auth/me", **bearer(self.desk, self.salon)).json()
        self.assertIsNone(me["location_ids"])

    def test_the_owner_is_never_limited(self):
        self.assertEqual(self._set(self.owner, self.owner_m, [self.nord.id]).status_code, 400)
        self.owner_m.locations.set([self.nord])  # scritto a mano: non conta
        me = self.client.get("/api/auth/me", **bearer(self.owner, self.salon)).json()
        self.assertIsNone(me["location_ids"])

    def test_a_location_of_another_salon_is_refused(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        elsewhere = Location.objects.create(salon=other, name="Fuori")
        self.assertEqual(self._set(self.owner, self.desk_m, [elsewhere.id]).status_code, 400)

    def test_without_team_scope_it_is_refused(self):
        self.assertEqual(self._set(self.desk, self.manager_m, [self.nord.id]).status_code, 403)

    def test_nobody_widens_their_own_locations(self):
        self.manager_m.locations.set([self.nord])
        self.assertEqual(self._set(self.manager, self.manager_m, []).status_code, 403)

    def test_a_limited_manager_gives_only_her_locations(self):
        self.manager_m.locations.set([self.nord])
        self.assertEqual(self._set(self.manager, self.desk_m, [self.nord.id]).status_code, 403)  # la collega ha tutte
        self.desk_m.locations.set([self.nord])
        self.assertEqual(self._set(self.manager, self.desk_m, [self.sud.id]).status_code, 403)
        self.assertEqual(self._set(self.manager, self.desk_m, []).status_code, 403)  # «tutte» è più di quanto ha
        res = self._set(self.manager, self.desk_m, [self.nord.id])
        self.assertEqual(res.status_code, 200, res.content)

    # ---- rilievo 4: l'invito porta le sedi ------------------------------------

    def _invite(self, actor, **extra):
        body = {"email": "secondo@parlour.it", "role_id": self.desk_role.id, **extra}
        return post_json(self.client, "/api/auth/invitations", body, **bearer(actor, self.salon))

    def _accept(self, token):
        return post_json(self.client, "/api/auth/invitations/accept", {
            "token": token, "password": "Una-Password-Lunga-1", "first_name": "Seconda",
        })

    def test_a_limited_manager_invites_only_within_her_locations(self):
        """Chi entrava con un invito non aveva sedi, cioè le vedeva tutte: dall'invito la manager
        limitata a Nord si apriva (con un suo secondo indirizzo) agenda e cassa di ogni sede."""
        from ..models import Invitation

        self.manager_m.locations.set([self.nord])
        res = self._invite(self.manager)
        self.assertEqual(res.status_code, 403)
        self.assertIn("fra quelle a cui hai accesso", res.json()["detail"])
        self.assertEqual(self._invite(self.manager, location_ids=[]).status_code, 403)
        self.assertEqual(self._invite(self.manager, location_ids=[self.nord.id, self.sud.id]).status_code, 403)
        self.assertFalse(Invitation.objects.exists())
        res = self._invite(self.manager, location_ids=[self.nord.id])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location_ids"], [self.nord.id])
        # …e chi accetta vede solo Nord, da subito
        accepted = self._accept(res.json()["token"])
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self.assertEqual(accepted.json()["location_ids"], [self.nord.id])
        joined = Membership.objects.get(user__email="secondo@parlour.it")
        self.assertEqual(list(joined.locations.values_list("id", flat=True)), [self.nord.id])
        # e la manager di Nord la gestisce come le altre di Nord
        listed = self.client.get("/api/auth/invitations", **bearer(self.manager, self.salon)).json()
        self.assertEqual(listed[0]["status"], "accepted")

    def test_a_limited_manager_links_only_stylists_of_her_locations(self):
        """Accettando, l'invito scrive sulla scheda: Lia gira su tutte le sedi, Marta è di Nord."""
        from apps.staff.models import Operator

        lia = Operator.objects.create(salon=self.salon, first_name="Lia", last_name="G")
        marta = Operator.objects.create(salon=self.salon, first_name="Marta", last_name="N", location=self.nord)
        self.manager_m.locations.set([self.nord])
        res = self._invite(self.manager, location_ids=[self.nord.id], operator_id=lia.id)
        self.assertEqual(res.status_code, 403)
        res = self._invite(self.manager, location_ids=[self.nord.id], operator_id=marta.id)
        self.assertEqual(res.status_code, 200, res.content)
        # chi vede tutte le sedi collega anche chi gira, come prima
        res = post_json(
            self.client, "/api/auth/invitations",
            {"email": "terza@parlour.it", "role_id": self.desk_role.id, "operator_id": lia.id},
            **bearer(self.owner, self.salon),
        )
        self.assertEqual(res.status_code, 200, res.content)

    def test_the_owner_chooses_the_locations_of_the_invitation(self):
        res = self._invite(self.owner, location_ids=[self.sud.id, self.nord.id])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location_ids"], sorted([self.nord.id, self.sud.id]))
        listed = self.client.get("/api/auth/invitations", **bearer(self.owner, self.salon)).json()
        self.assertEqual(listed[0]["location_ids"], sorted([self.nord.id, self.sud.id]))
        accepted = self._accept(res.json()["token"]).json()
        self.assertEqual(accepted["location_ids"], sorted([self.nord.id, self.sud.id]))

    def test_without_locations_the_invitation_works_as_before(self):
        """Senza `location_ids` (la dashboard di prima) chi accetta vede tutte le sedi, come oggi."""
        res = self._invite(self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location_ids"], [])
        accepted = self._accept(res.json()["token"]).json()
        self.assertIsNone(accepted["location_ids"])
        # e chi vede tutte le sedi senza essere titolare invita come prima
        res = post_json(
            self.client, "/api/auth/invitations", {"email": "terza@parlour.it", "role_id": self.desk_role.id},
            **bearer(self.manager, self.salon),
        )
        self.assertEqual(res.status_code, 200, res.content)

    def test_a_location_of_another_salon_is_refused_in_the_invitation(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        elsewhere = Location.objects.create(salon=other, name="Fuori")
        self.assertEqual(self._invite(self.owner, location_ids=[elsewhere.id]).status_code, 400)

    def test_an_invitation_keeps_its_only_location_from_being_deleted(self):
        """Eliminata la sede, l'invito resterebbe senza sedi: chi accetta le vedrebbe tutte."""
        self._invite(self.owner, location_ids=[self.nord.id])
        res = self.client.delete(f"/api/core/locations/{self.nord.id}", **bearer(self.owner, self.salon))
        self.assertEqual(res.status_code, 400)
        self.assertIn("secondo@parlour.it (invito)", res.json()["detail"])

    def test_who_joins_through_yourang_gets_role_and_locations_of_the_invitation(self):
        """Entrata senza ruolo (Accedi con Yourang): l'invito le dà ruolo e sedi."""
        from ..models import Invitation

        user = User.objects.create_user(email="yr@parlour.it", password=None)
        Membership.objects.create(user=user, salon=self.salon)
        invitation = Invitation.objects.create(salon=self.salon, email="yr@parlour.it", role=self.desk_role)
        invitation.locations.set([self.sud])
        res = post_json(
            self.client, "/api/auth/invitations/accept-session", {"token": str(invitation.token)},
            **bearer(user, self.salon),
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location_ids"], [self.sud.id])

    # ---- rilievo 16: ruoli, rimozioni e inviti dentro le proprie sedi ---------

    def _limited_manager(self):
        """La manager vede solo Nord e ha team+agenda+sales; la receptionist ha solo agenda."""
        self.manager_role.scopes = ["team", "agenda", "sales"]
        self.manager_role.save()
        self.manager_m.locations.set([self.nord])

    def test_a_limited_manager_does_not_give_her_role_to_who_sees_all_locations(self):
        self._limited_manager()
        res = post_json(
            self.client, f"/api/auth/members/{self.desk_m.id}/role", {"role_id": self.manager_role.id},
            **bearer(self.manager, self.salon),
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn("sedi a cui non hai accesso", res.json()["detail"])
        self.desk_m.refresh_from_db()
        self.assertEqual(self.desk_m.role_id, self.desk_role.id)

    def test_a_limited_manager_does_not_touch_the_members_of_another_location(self):
        self._limited_manager()
        self.desk_m.locations.set([self.sud])
        auth = bearer(self.manager, self.salon)
        res = post_json(self.client, f"/api/auth/members/{self.desk_m.id}/role", {"role_id": None}, **auth)
        self.assertEqual(res.status_code, 403)
        self.assertEqual(self.client.delete(f"/api/auth/members/{self.desk_m.id}", **auth).status_code, 403)
        self.assertTrue(Membership.objects.filter(pk=self.desk_m.pk, role=self.desk_role).exists())
        # anche chi vede Nord e Sud: Sud non è sua
        self.desk_m.locations.set([self.nord, self.sud])
        self.assertEqual(self.client.delete(f"/api/auth/members/{self.desk_m.id}", **auth).status_code, 403)

    def test_a_limited_manager_manages_the_members_of_her_location(self):
        self._limited_manager()
        self.desk_m.locations.set([self.nord])
        auth = bearer(self.manager, self.salon)
        res = post_json(self.client, f"/api/auth/members/{self.desk_m.id}/role", {"role_id": None}, **auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.client.delete(f"/api/auth/members/{self.desk_m.id}", **auth).status_code, 200)

    def test_a_limited_manager_does_not_rewrite_a_role_used_elsewhere(self):
        self._limited_manager()
        self.desk_m.locations.set([self.sud])
        auth = bearer(self.manager, self.salon)
        body = {"name": "Banco ritoccato", "scopes": []}
        res = self.client.put(
            f"/api/auth/roles/{self.desk_role.id}", body, content_type="application/json", **auth
        )
        self.assertEqual(res.status_code, 403)
        self.assertEqual(self.client.delete(f"/api/auth/roles/{self.desk_role.id}", **auth).status_code, 403)
        self.desk_role.refresh_from_db()
        self.assertEqual(self.desk_role.scopes, ["agenda"])
        # usato solo a Nord, invece, è suo
        self.desk_m.locations.set([self.nord])
        res = self.client.put(
            f"/api/auth/roles/{self.desk_role.id}", body, content_type="application/json", **auth
        )
        self.assertEqual(res.status_code, 200, res.content)

    def test_a_limited_manager_does_not_handle_invitations_to_all_locations(self):
        from ..models import Invitation

        self._limited_manager()
        invitation = Invitation.objects.create(salon=self.salon, email="nuova@parlour.it", role=self.desk_role)
        auth = bearer(self.manager, self.salon)
        listed = self.client.get("/api/auth/invitations", **auth).json()
        self.assertIsNone(listed[0]["token"])
        self.assertIsNone(listed[0]["link"])
        self.assertEqual(post_json(self.client, f"/api/auth/invitations/{invitation.id}/resend", {}, **auth).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/auth/invitations/{invitation.id}", **auth).status_code, 403)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, Invitation.Status.PENDING)

    def test_who_sees_all_locations_manages_the_team_as_before(self):
        self.desk_m.locations.set([self.sud])
        auth = bearer(self.manager, self.salon)
        res = post_json(self.client, f"/api/auth/members/{self.desk_m.id}/role", {"role_id": None}, **auth)
        self.assertEqual(res.status_code, 200, res.content)
        res = self.client.put(
            f"/api/auth/roles/{self.desk_role.id}", {"name": "Banco 2", "scopes": []},
            content_type="application/json", **auth,
        )
        self.assertEqual(res.status_code, 200, res.content)

    def test_deleting_the_only_location_of_a_member_is_stopped(self):
        """Eliminata la sua unica sede, resterebbe senza sedi, cioè con tutte."""
        self.desk_m.locations.set([self.nord])
        res = self.client.delete(f"/api/core/locations/{self.nord.id}", **bearer(self.owner, self.salon))
        self.assertEqual(res.status_code, 400)
        self.assertIn("banco@parlour.it", res.json()["detail"])
        self.desk_m.locations.set([self.nord, self.sud])
        res = self.client.delete(f"/api/core/locations/{self.nord.id}", **bearer(self.owner, self.salon))
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(list(self.desk_m.locations.values_list("id", flat=True)), [self.sud.id])

    def test_deleting_a_location_nobody_is_limited_to_works_as_before(self):
        res = self.client.delete(f"/api/core/locations/{self.sud.id}", **bearer(self.owner, self.salon))
        self.assertEqual(res.status_code, 200, res.content)
