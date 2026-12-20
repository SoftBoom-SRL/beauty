"""Profilo Master: chi ha più saloni passa dall'uno all'altro senza rifare login.

Prima `first_membership` sceglieva il salone al login e per gli altri non c'era
strada: il titolare di due centri restava chiuso nel primo. Il login resta
com'era; il cambio passa da GET /staff/salons e POST /staff/switch-salon, con
le regole della sessione di login e rinnovo.
"""

from django.test import TestCase

from apps.core.models import Salon
from common.testing import bearer, post_json

from ..models import Membership, Role, StaffRefreshToken, User


class MultiSalonTests(TestCase):
    def setUp(self):
        self.first = Salon.objects.create(name="Centro", slug="centro")
        self.second = Salon.objects.create(name="Nord", slug="nord")
        self.other = Salon.objects.create(name="Altrui", slug="altrui")
        self.user = User.objects.create_user(email="cora@parlour.it", password="Password-Cora-1")
        Membership.objects.create(user=self.user, salon=self.first, is_owner=True)
        role = Role.objects.create(salon=self.second, name="Reception di prova", scopes=["agenda"])
        Membership.objects.create(user=self.user, salon=self.second, role=role)

    def _login(self):
        return post_json(
            self.client, "/api/auth/staff/login", {"email": "cora@parlour.it", "password": "Password-Cora-1"}
        ).json()

    def test_login_still_enters_the_first_salon_and_says_how_many_there_are(self):
        session = self._login()
        self.assertEqual(session["salon"]["slug"], "centro")
        self.assertEqual(session["salons_count"], 2)
        self.assertIsNone(session["location_ids"])

    def test_one_salon_only_counts_one(self):
        solo = User.objects.create_user(email="sola@parlour.it", password="Password-Sola-1")
        Membership.objects.create(user=solo, salon=self.other, is_owner=True)
        res = post_json(
            self.client, "/api/auth/staff/login", {"email": "sola@parlour.it", "password": "Password-Sola-1"}
        )
        self.assertEqual(res.json()["salons_count"], 1)

    def test_the_list_has_the_salons_of_the_user_in_login_order(self):
        res = self.client.get("/api/auth/staff/salons", **bearer(self.user, self.first))
        self.assertEqual(res.status_code, 200, res.content)
        rows = res.json()
        self.assertEqual([r["slug"] for r in rows], ["centro", "nord"])
        self.assertEqual([r["current"] for r in rows], [True, False])
        self.assertEqual([r["is_owner"] for r in rows], [True, False])
        self.assertEqual(rows[1]["role"], "Reception di prova")

    def test_switching_gives_a_session_in_the_other_salon(self):
        session = self._login()
        res = post_json(
            self.client, "/api/auth/staff/switch-salon",
            {"salon_id": self.second.id, "refresh": session["refresh"]},
            HTTP_AUTHORIZATION=f"Bearer {session['access']}",
        )
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        self.assertEqual(data["salon"]["slug"], "nord")
        self.assertFalse(data["is_owner"])
        self.assertEqual(data["scopes"], ["agenda"])
        # Il token nuovo vale per il salone nuovo…
        me = self.client.get("/api/auth/me", HTTP_AUTHORIZATION=f"Bearer {data['access']}").json()
        self.assertEqual(me["salon"]["slug"], "nord")
        # …e il refresh nuovo si rinnova.
        renewed = post_json(self.client, "/api/auth/staff/refresh", {"refresh": data["refresh"]})
        self.assertEqual(renewed.status_code, 200, renewed.content)
        self.assertEqual(renewed.json()["salon"]["slug"], "nord")

    def test_the_session_left_behind_is_closed(self):
        session = self._login()
        post_json(
            self.client, "/api/auth/staff/switch-salon",
            {"salon_id": self.second.id, "refresh": session["refresh"]},
            HTTP_AUTHORIZATION=f"Bearer {session['access']}",
        )
        live = StaffRefreshToken.objects.filter(user=self.user, salon=self.first, revoked_at__isnull=True)
        self.assertFalse(live.exists())

    def test_a_salon_she_is_not_part_of_is_a_404(self):
        res = post_json(
            self.client, "/api/auth/staff/switch-salon", {"salon_id": self.other.id},
            **bearer(self.user, self.first),
        )
        self.assertEqual(res.status_code, 404)

    def test_a_removed_membership_cannot_be_entered(self):
        Membership.objects.filter(user=self.user, salon=self.second).delete()
        res = post_json(
            self.client, "/api/auth/staff/switch-salon", {"salon_id": self.second.id},
            **bearer(self.user, self.first),
        )
        self.assertEqual(res.status_code, 404)

    def test_someone_elses_refresh_is_not_touched(self):
        stranger = User.objects.create_user(email="altra@parlour.it", password="Password-Altra-1")
        Membership.objects.create(user=stranger, salon=self.other, is_owner=True)
        theirs = post_json(
            self.client, "/api/auth/staff/login", {"email": "altra@parlour.it", "password": "Password-Altra-1"}
        ).json()
        post_json(
            self.client, "/api/auth/staff/switch-salon",
            {"salon_id": self.second.id, "refresh": theirs["refresh"]},
            **bearer(self.user, self.first),
        )
        renewed = post_json(self.client, "/api/auth/staff/refresh", {"refresh": theirs["refresh"]})
        self.assertEqual(renewed.status_code, 200)


class RolelessMembershipTests(TestCase):
    """Una membership senza ruolo né titolarità non si raggiunge col selettore (rilievo 46).

    La collaboratrice che ha lasciato il salone A resta nel team con «Nessun
    ruolo». Il login la porta sempre nel suo salone B, e prima del selettore A
    le era irraggiungibile; con il selettore rientrava in A e leggeva le
    clienti (GET /api/clients/ non chiede permessi).
    """

    def setUp(self):
        self.own = Salon.objects.create(name="Suo", slug="suo")
        self.left = Salon.objects.create(name="Lasciato", slug="lasciato")
        self.user = User.objects.create_user(email="ex@parlour.it", password="Password-Ex-1")
        Membership.objects.create(user=self.user, salon=self.own, is_owner=True)
        Membership.objects.create(user=self.user, salon=self.left, role=None)

    def test_it_is_not_counted_nor_listed(self):
        session = post_json(
            self.client, "/api/auth/staff/login", {"email": "ex@parlour.it", "password": "Password-Ex-1"}
        ).json()
        self.assertEqual(session["salon"]["slug"], "suo")
        self.assertEqual(session["salons_count"], 1)
        rows = self.client.get("/api/auth/staff/salons", **bearer(self.user, self.own)).json()
        self.assertEqual([r["slug"] for r in rows], ["suo"])

    def test_it_cannot_be_entered(self):
        res = post_json(
            self.client, "/api/auth/staff/switch-salon", {"salon_id": self.left.id},
            **bearer(self.user, self.own),
        )
        self.assertEqual(res.status_code, 404)

    def test_with_a_role_again_it_comes_back(self):
        role = Role.objects.create(salon=self.left, name="Banco di ritorno", scopes=["agenda"])
        Membership.objects.filter(user=self.user, salon=self.left).update(role=role)
        rows = self.client.get("/api/auth/staff/salons", **bearer(self.user, self.own)).json()
        self.assertEqual([r["slug"] for r in rows], ["suo", "lasciato"])
        res = post_json(
            self.client, "/api/auth/staff/switch-salon", {"salon_id": self.left.id},
            **bearer(self.user, self.own),
        )
        self.assertEqual(res.status_code, 200, res.content)

    def test_the_salon_of_the_session_stays_listed_even_without_a_role(self):
        """Chi è già dentro il salone senza ruolo (era il suo unico) lo vede come quello attuale."""
        rows = self.client.get("/api/auth/staff/salons", **bearer(self.user, self.left)).json()
        self.assertEqual([(r["slug"], r["current"]) for r in rows], [("suo", False), ("lasciato", True)])
        me = self.client.get("/api/auth/me", **bearer(self.user, self.left)).json()
        self.assertEqual(me["salons_count"], 2)
