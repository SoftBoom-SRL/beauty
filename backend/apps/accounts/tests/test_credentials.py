"""L'account preparato da chi invita (revisione del 22/12/2026, 04-01).

Chi invita vede il link, e poteva accettarlo al posto dell'altra persona: ne
nasceva un account con l'email di lei e una password scelta da lui. Al primo
accesso di lei con Yourang quell'account veniva riusato com'era, e chi l'aveva
preparato entrava da titolare nel salone di lei.
"""

from importlib import import_module
from unittest import mock

from django.apps import apps as django_apps
from django.test import TestCase, override_settings

from apps.core.models import ActivityLog, Salon
from common.auth import create_staff_tokens
from common.testing import bearer, post_json

from ..credentials import claim_account
from ..models import Invitation, Membership, Role, StaffRefreshToken, User

PASSWORD = "Cartellina-2026"
VICTIM = "vittima@esempio.it"


@override_settings(ENCRYPTION_KEY="chiave-solo-per-i-test")
class PreparedAccountTests(TestCase):
    def setUp(self):
        self.salon = Salon.objects.create(name="Salone di Marco", slug="salone-di-marco")
        self.marco = User.objects.create_user(email="marco@esempio.it", password="x-Segreta-1", first_name="Marco")
        Membership.objects.create(user=self.marco, salon=self.salon, is_owner=True)
        self.role = Role.objects.create(salon=self.salon, name="Banco", scopes=["agenda"])
        self.auth = bearer(self.marco, self.salon)

    def _prepare(self, email=VICTIM):
        """Marco invita, accetta lui il link e toglie la persona dal team."""
        out = post_json(self.client, "/api/auth/invitations", {"email": email, "role_id": self.role.id}, **self.auth).json()
        accepted = post_json(
            self.client, "/api/auth/invitations/accept",
            {"token": out["token"], "password": PASSWORD, "first_name": "Finta"},
        )
        self.assertEqual(accepted.status_code, 200, accepted.content)
        return accepted.json()

    def _remove(self, email=VICTIM):
        member = Membership.objects.get(salon=self.salon, user__email=email)
        self.assertEqual(self.client.delete(f"/api/auth/members/{member.id}", **self.auth).status_code, 200)

    def _yourang(self, email=VICTIM, org="org-vittima", verified=True):
        """La persona entra davvero, con la sua identità Yourang."""
        from apps.integrations.login import login_with_yourang

        identity = {"email": email, "email_verified": verified, "name": "Vera Persona"}
        access = {"org_role": "owner", "org_name": "Salone della vittima"}
        with mock.patch("apps.integrations.login.yc.exchange_code",
                        return_value={"access_token": "acc", "id_token": "idt", "refresh_token": "ref"}) as exchange, \
                mock.patch("apps.integrations.login.yc.org_id_from_access_token", return_value=org), \
                mock.patch("apps.integrations.login.yc.claims_from_token",
                           side_effect=lambda token: identity if token == "idt" else access), \
                mock.patch("apps.integrations.sync._run_in_background"):
            session = login_with_yourang("code", "verifier")
        exchange.assert_called_once()
        return session

    def _login(self, email=VICTIM, password=PASSWORD):
        return post_json(self.client, "/api/auth/staff/login", {"email": email, "password": password})

    def test_who_prepared_the_account_does_not_enter_the_salon_of_its_owner(self):
        prepared = self._prepare()
        self._remove()
        session = self._yourang()
        self.assertTrue(session["is_owner"])
        # la password preparata non apre più niente
        self.assertEqual(self._login().status_code, 401)
        # né le sessioni aperte allora: accesso e rinnovo
        old = {"HTTP_AUTHORIZATION": f"Bearer {prepared['access']}"}
        self.assertEqual(self.client.get("/api/auth/me", **old).status_code, 401)
        switch = post_json(self.client, "/api/auth/staff/switch-salon", {"salon_id": session["salon"]["id"]}, **old)
        self.assertEqual(switch.status_code, 401)
        self.assertEqual(post_json(self.client, "/api/auth/staff/refresh", {"refresh": prepared["refresh"]}).status_code, 401)
        # la sessione di chi ha l'email invece funziona
        mine = {"HTTP_AUTHORIZATION": f"Bearer {session['access']}"}
        self.assertEqual(self.client.get("/api/auth/me", **mine).json()["salon"]["name"], "Salone della vittima")
        self.assertEqual(post_json(self.client, "/api/auth/staff/refresh", {"refresh": session["refresh"]}).status_code, 200)
        # e il registro del suo salone dice che cosa è successo
        self.assertTrue(ActivityLog.objects.filter(salon_id=session["salon"]["id"], type="team.password_reset").exists())

    def test_who_was_invited_for_real_keeps_her_team(self):
        self._prepare()
        user = User.objects.get(email=VICTIM)
        self.assertFalse(user.email_proven)
        session = self._yourang(org="org-sua")
        self.assertEqual(session["salon"]["slug"], "salone-di-marco")
        user.refresh_from_db()
        self.assertTrue(user.email_proven)
        self.assertFalse(user.has_usable_password())

    def test_only_the_first_verified_login_resets_the_password(self):
        self._prepare()
        self._yourang()
        user = User.objects.get(email=VICTIM)
        user.set_password("Scelta-Da-Lei-9")
        user.save()
        self._yourang()
        self.assertEqual(self._login(password="Scelta-Da-Lei-9").status_code, 200)

    def test_an_account_that_was_not_born_from_an_invitation_keeps_its_password(self):
        lina = User.objects.create_user(email="lina@esempio.it", password="Sua-Password-9")
        Membership.objects.create(user=lina, salon=self.salon, role=self.role)
        self._yourang(email="lina@esempio.it", org="org-lina")
        self.assertEqual(self._login("lina@esempio.it", "Sua-Password-9").status_code, 200)

    def test_until_then_the_password_works_as_always(self):
        self._prepare()
        self.assertEqual(self._login().status_code, 200)

    def test_an_unverified_yourang_identity_proves_nothing(self):
        self._yourang(email="nuova@esempio.it", org="org-nuova", verified=False)
        self.assertFalse(User.objects.get(email="nuova@esempio.it").email_proven)
        self._yourang(email="nuova@esempio.it", org="org-nuova", verified=True)
        self.assertTrue(User.objects.get(email="nuova@esempio.it").email_proven)

    def test_claiming_twice_leaves_the_new_session_alone(self):
        self._prepare()
        user = User.objects.get(email=VICTIM)
        stale = User.objects.get(email=VICTIM)
        self.assertTrue(claim_account(user))
        create_staff_tokens(user, self.salon)
        self.assertFalse(claim_account(stale))
        self.assertEqual(StaffRefreshToken.objects.filter(user=user, revoked_at__isnull=True).count(), 1)


class EmailProvenMigrationTests(TestCase):
    """La 0010 mette in dubbio solo gli account che possono avere una password altrui."""

    def _proven_after(self, email):
        import_module("apps.accounts.migrations.0010_email_verificata").forwards(django_apps, None)
        return User.objects.get(email=email).email_proven

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.role = Role.objects.create(salon=self.salon, name="Banco", scopes=["agenda"])

    def _member(self, email, password="x-Segreta-1", **extra):
        user = User.objects.create_user(email=email, password=password, **extra)
        Membership.objects.create(user=user, salon=self.salon, role=self.role)
        return user

    def _invited(self, email, status=Invitation.Status.ACCEPTED):
        Invitation.objects.create(salon=self.salon, email=email, role=self.role, status=status)

    def test_an_account_from_an_accepted_invitation_is_in_doubt(self):
        self._member("Mara@parlour.it")
        self._invited("mara@parlour.it")
        self.assertFalse(self._proven_after("Mara@parlour.it"))

    def test_an_account_left_without_a_salon_is_in_doubt(self):
        User.objects.create_user(email="orfana@parlour.it", password="x-Segreta-1")
        self.assertFalse(self._proven_after("orfana@parlour.it"))

    def test_the_others_stay_as_they_are(self):
        self._member("titolare@parlour.it")
        self._member("revocata@parlour.it")
        self._invited("revocata@parlour.it", Invitation.Status.REVOKED)
        self._member("yourang@parlour.it", password=None)
        self._invited("yourang@parlour.it")
        User.objects.create_user(email="admin@parlour.it", password="x-Segreta-1", is_staff=True)
        for email in ("titolare@parlour.it", "revocata@parlour.it", "yourang@parlour.it", "admin@parlour.it"):
            with self.subTest(email):
                self.assertTrue(self._proven_after(email))
