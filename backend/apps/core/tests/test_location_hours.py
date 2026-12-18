"""Orari di apertura per sede (Impostazioni → Sedi), rilievo 11 della verifica generale.

Gli orari del centro erano gli stessi in ogni sede: se Mare apre la domenica e
il Centro no, la domenica era chiusa ovunque o aperta ovunque. Ora una sede può
avere orari suoi; senza, segue quelli del salone come sempre.
"""

from django.test import TestCase

from apps.core.models import ActivityLog, Location, Salon, SalonSettings
from common.testing import post_json, put_json

from .base import _owner

WEEK = {str(d): [["09:00", "19:00"]] for d in range(6)} | {"6": [["10:00", "14:00"]]}


class LocationOpeningHoursApiTests(TestCase):
    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        SalonSettings.objects.create(salon=self.salon, opening_hours_week={"0": [["09:00", "19:00"]]})
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.mare = Location.objects.create(salon=self.salon, name="Mare")
        self.auth = _owner(self.salon)

    def put(self, location, **body):
        return put_json(
            self.client, f"/api/core/locations/{location.id}", {"name": location.name, **body}, **self.auth
        )

    def listed(self):
        return {loc["id"]: loc for loc in self.client.get("/api/core/locations", **self.auth).json()}

    def test_without_own_hours_every_location_follows_the_salon(self):
        self.assertEqual({loc["opening_hours_week"] for loc in self.listed().values()}, {None})
        salon = self.client.get("/api/core/salon", **self.auth).json()
        self.assertEqual([loc["opening_hours_week"] for loc in salon["locations"]], [None, None])
        self.assertIsNone(SalonSettings.objects.get(salon=self.salon).location_opening_hours)

    def test_own_hours_are_saved_listed_and_kept_when_the_body_does_not_bring_them(self):
        res = self.put(self.mare, opening_hours_week=WEEK)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["opening_hours_week"]["6"], [["10:00", "14:00"]])
        self.assertEqual(self.listed()[self.mare.id]["opening_hours_week"]["6"], [["10:00", "14:00"]])
        self.assertIsNone(self.listed()[self.centro.id]["opening_hours_week"])
        # la dashboard di prima rimanda la sede senza gli orari: restano
        res = self.put(self.mare, address="Lungomare 5")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["opening_hours_week"]["6"], [["10:00", "14:00"]])
        self.assertTrue(ActivityLog.objects.filter(type="settings.updated", summary__contains="Mare").exists())

    def test_null_or_empty_hours_go_back_to_the_salon(self):
        self.put(self.mare, opening_hours_week=WEEK)
        self.put(self.centro, opening_hours_week=WEEK)
        res = self.put(self.mare, opening_hours_week=None)
        self.assertIsNone(res.json()["opening_hours_week"])
        self.put(self.centro, opening_hours_week={})
        self.assertIsNone(SalonSettings.objects.get(salon=self.salon).location_opening_hours)

    def test_invalid_hours_are_400_and_change_nothing(self):
        res = self.put(self.mare, opening_hours_week={"6": [["14:00", "10:00"]]}, address="Nuovo")
        self.assertEqual(res.status_code, 400)
        self.assertIn("Dom", res.json()["detail"])
        self.mare.refresh_from_db()
        self.assertEqual(self.mare.address, "", "con il 400 non si salva niente")
        self.assertIsNone(SalonSettings.objects.get(salon=self.salon).location_opening_hours)

    def test_a_new_location_can_be_created_with_its_hours(self):
        res = post_json(self.client, "/api/core/locations", {"name": "Lago", "opening_hours_week": WEEK}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["opening_hours_week"]["6"], [["10:00", "14:00"]])
        lago = Location.objects.get(name="Lago")
        hours = SalonSettings.objects.get(salon=self.salon).location_opening_hours
        self.assertEqual(list(hours), [str(lago.id)])

    def test_only_the_owner_changes_them(self):
        from apps.accounts.models import Membership, Role, User
        from common.testing import bearer

        user = User.objects.create_user(email="desk@theparlour.it", password="x" * 10)
        role = Role.objects.create(salon=self.salon, name="Banco di prova", scopes=["team", "agenda"])
        Membership.objects.create(user=user, salon=self.salon, role=role)
        res = put_json(
            self.client, f"/api/core/locations/{self.mare.id}", {"name": "Mare", "opening_hours_week": WEEK},
            **bearer(user, self.salon),
        )
        self.assertEqual(res.status_code, 403)


class LocationHoursAdminFormTests(TestCase):
    """Da /admin/ gli orari delle sedi passano dalla stessa validazione."""

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")

    def form(self, value):
        from apps.core.admin import SalonSettingsAdminForm

        instance = SalonSettings(salon=self.salon)
        form = SalonSettingsAdminForm(instance=instance)
        form.cleaned_data = {"location_opening_hours": value}
        return form

    def test_each_location_is_normalized_and_bad_hours_are_refused(self):
        from django import forms

        self.assertEqual(
            self.form({"7": {"6": [["9:00", "13:00"]]}}).clean_location_opening_hours()["7"]["6"],
            [["09:00", "13:00"]],
        )
        self.assertIsNone(self.form({}).clean_location_opening_hours())
        with self.assertRaises(forms.ValidationError):
            self.form({"7": {"6": [["13:00", "9:00"]]}}).clean_location_opening_hours()
        with self.assertRaises(forms.ValidationError):
            self.form({"mare": WEEK}).clean_location_opening_hours()
