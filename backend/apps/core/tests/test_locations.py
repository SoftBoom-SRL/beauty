"""Togliere una sede: la regola unica di API e admin (`services.location_delete_blocker`),
e la sede con una storia che si chiude invece di sparire (`core.locations`).

Le regole stavano dentro l'endpoint `DELETE /api/core/locations/{id}`: l'admin
di Django chiamava `delete()` direttamente, e da /admin/ si eliminava la sede
con le sue cabine (che tornavano «per tutte le sedi» e vincolavano le altre),
quella collegata a Treatwell o l'unica sede di un membro del team.
"""

import datetime as dt
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.catalog.models import Cabin
from common.testing import aware, bearer, post_json, put_json

from ..models import ActivityLog, Location, Salon
from ..services import default_location, location_delete_blocker, online_locations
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

    def test_the_admin_does_not_delete_a_location_with_a_history(self):
        """Dove l'API chiude la sede, l'admin cancellerebbe la riga: i suoi dati andrebbero a tutte le altre."""
        ActivityLog.objects.create(salon=self.salon, location=self.nord, type="sale.created", summary="Vendita")
        self.assertIsNone(location_delete_blocker(self.nord))
        url = f"/admin/core/location/{self.nord.pk}/delete/"
        self.assertContains(self.client.get(url), "si chiude da Impostazioni → Sedi")
        self.client.post(url, {"post": "yes"})
        self.assertTrue(Location.objects.filter(pk=self.nord.pk).exists())


class ClosedLocationTests(TestCase):
    """08-01 della revisione del 22/12/2026: chiudere Mare non dà la sua storia a Centro e a Nord.

    Il titolare eliminava Mare: le sue visite e i suoi incassi restavano senza
    sede, cioè di tutte. In Analisi si sommavano a Centro e a Nord insieme, chi
    vede solo Nord apriva le visite di Mare, e la sede originale non era più
    scritta da nessuna parte.
    """

    def setUp(self):
        from apps.accounts.models import Membership, Role, User
        from apps.catalog.models import Service, ServiceCategory
        from apps.clients.models import Client
        from apps.staff.models import Operator, WeeklyShift

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.nord = Location.objects.create(salon=self.salon, name="Nord")
        self.mare = Location.objects.create(salon=self.salon, name="Mare", bookable_online=True)
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Capelli")
        self.service = Service.objects.create(
            salon=self.salon, category=category, name_it="Piega", duration_min=60, price=25
        )
        self.olga = Operator.objects.create(salon=self.salon, first_name="Olga", last_name="Neri", location=self.mare)
        self.olga.services.add(self.service)
        self.today = timezone.localdate()
        for weekday in range(7):
            WeeklyShift.objects.create(operator=self.olga, weekday=weekday, start_min=9 * 60, end_min=19 * 60)
        self.anna = Client.objects.create(salon=self.salon, first_name="Anna", phone="+393330000001")
        self.auth = _owner(self.salon)
        role = Role.objects.create(
            salon=self.salon, name="Reception", scopes=["agenda", "sales", "insights", "team"]
        )
        user = User.objects.create_user(email="nord@parlour.it", password="pw-lunga-123")
        Membership.objects.create(user=user, salon=self.salon, role=role).locations.set([self.nord])
        self.nord_auth = bearer(user, self.salon)
        yesterday = self.today - dt.timedelta(days=1)
        self.visit = self._visit(yesterday, status="closed")
        self._sale("110.00", self.centro)
        self._sale("80.00", self.nord)
        self.sale = self._sale("510.00", self.mare)

    def _visit(self, day, location=None, status="confirmed"):
        from apps.agenda.models import Appointment, AppointmentService

        visit = Appointment.objects.create(
            salon=self.salon, client=self.anna, operator=self.olga, start=aware(day, 10), status=status,
            location=location or self.mare,
        )
        AppointmentService.objects.create(
            appointment=visit, service=self.service, operator=self.olga, duration_min=60, price=25, order=0
        )
        return visit

    def _sale(self, total, location):
        from apps.sales.models import Sale

        return Sale.objects.create(
            salon=self.salon, kind="pos", location=location, client=self.anna, total=Decimal(total)
        )

    def _remove(self, location=None):
        return self.client.delete(f"/api/core/locations/{(location or self.mare).id}", **self.auth)

    def _free_mare(self):
        """Quello che il titolare fa prima di chiudere: dà a Olga un'altra sede."""
        self.olga.location = self.centro
        self.olga.save(update_fields=["location"])

    def _close(self):
        self._free_mare()
        res = self._remove()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json(), {"ok": True, "closed": True})
        self.mare.refresh_from_db()

    def _by_location(self):
        res = self.client.get("/api/insights/by-location", {"period": "month"}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        return {row["name"]: (Decimal(row["revenue"]), row["closed"]) for row in res.json()["locations"]}

    def test_its_history_stays_its_own(self):
        before = self._by_location()
        self._close()
        self.visit.refresh_from_db()
        self.sale.refresh_from_db()
        self.assertEqual((self.visit.location, self.sale.location), (self.mare, self.mare))
        self.assertEqual(before, {"Centro": (110, False), "Nord": (80, False), "Mare": (510, False)})
        self.assertEqual(self._by_location(), {"Centro": (110, False), "Nord": (80, False), "Mare": (510, True)})
        # chi vede solo Nord continua a non aprire le visite di Mare
        res = self.client.get(f"/api/agenda/appointments/{self.visit.id}", **self.nord_auth)
        self.assertEqual(res.status_code, 404)

    def test_the_comparison_skips_it_when_it_did_not_work(self):
        self._close()
        params = {"period": "custom", "date_from": "2020-01-01", "date_to": "2020-01-31"}
        res = self.client.get("/api/insights/by-location", params, **self.auth)
        self.assertEqual([row["name"] for row in res.json()["locations"]], ["Centro", "Nord"])

    def test_it_leaves_every_choice(self):
        self._close()
        self.assertEqual(online_locations(self.salon), [self.centro])
        salon = self.client.get("/api/core/salon", **self.auth).json()
        self.assertEqual([loc["name"] for loc in salon["locations"]], ["Centro", "Nord"])
        self.assertEqual([loc["name"] for loc in salon["closed_locations"]], ["Mare"])
        listed = self.client.get("/api/core/locations", **self.auth).json()
        self.assertEqual([loc["name"] for loc in listed], ["Centro", "Nord"])
        listed = self.client.get("/api/core/locations", {"closed": "true"}, **self.auth).json()
        self.assertEqual([(loc["name"], bool(loc["closed_at"])) for loc in listed],
                         [("Centro", False), ("Nord", False), ("Mare", True)])

    def test_nothing_new_goes_there(self):
        """Una dashboard rimasta aperta sulla sede chiusa: niente visite, incassi, operatrici o cabine lì."""
        self._close()
        mare = self.mare.id
        tomorrow = self.today + dt.timedelta(days=1)
        calls = [
            post_json(self.client, "/api/agenda/appointments", {
                "client_id": self.anna.id, "start": aware(tomorrow, 10).isoformat(), "location_id": mare,
                "items": [{"service_id": self.service.id, "operator_id": self.olga.id}],
            }, **self.auth),
            post_json(self.client, "/api/sales/cash-movements", {
                "amount": "10.00", "method": "cash", "reason": "Fondo cassa", "location_id": mare,
            }, **self.auth),
            put_json(self.client, f"/api/staff/{self.olga.id}", {"location_id": mare}, **self.auth),
            put_json(self.client, f"/api/staff/{self.olga.id}/days/{tomorrow}",
                     {"windows": [{"start_min": 600, "end_min": 720}], "location_id": mare}, **self.auth),
            post_json(self.client, "/api/catalog/cabins", {"name": "Laser", "location_id": mare}, **self.auth),
            put_json(self.client, f"/api/core/locations/{mare}", {"name": "Mare", "is_default": True}, **self.auth),
        ]
        self.assertEqual([res.status_code for res in calls], [400] * len(calls), [res.content for res in calls])
        for res in calls:
            self.assertIn("La sede Mare è chiusa", res.json()["detail"])
        self.assertEqual(default_location(self.salon), self.centro)

    def test_who_works_there_and_the_visits_ahead_come_first(self):
        from apps.staff.models import Operator, WeeklyShift

        self.assertIn("Lavorano in questa sede: Olga Neri", self._remove().json()["detail"])
        # anche chi gira fra le sedi e ha un turno lì
        self._free_mare()
        rita = Operator.objects.create(salon=self.salon, first_name="Rita")
        shift = WeeklyShift.objects.create(operator=rita, weekday=0, start_min=540, end_min=780, location=self.mare)
        self.assertIn("Lavorano in questa sede: Rita", self._remove().json()["detail"])
        shift.delete()
        ahead = self._visit(self.today + dt.timedelta(days=3))
        self.assertIn("C'è 1 appuntamento da fare in questa sede", self._remove().json()["detail"])
        ahead.status = "cancelled"
        ahead.save(update_fields=["status"])
        self.assertEqual(self._remove().json(), {"ok": True, "closed": True})

    def test_an_archived_operator_does_not_stop_it_and_comes_back_elsewhere(self):
        self.olga.active = False
        self.olga.save(update_fields=["active"])
        self.assertEqual(self._remove().json(), {"ok": True, "closed": True})
        self.olga.refresh_from_db()
        self.assertEqual(self.olga.location, self.mare)  # la sua storia resta di Mare
        url = f"/api/staff/{self.olga.id}"
        res = put_json(self.client, url, {"active": True}, **self.auth)
        self.assertEqual(res.status_code, 400)
        self.assertIn("scegli un'altra sede", res.json()["detail"])
        res = put_json(self.client, url, {"active": True, "location_id": self.centro.id}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)

    def test_the_default_one_is_replaced_first(self):
        self.assertIn("predefinita", self._remove(self.centro).json()["detail"])
        self._free_mare()
        Location.objects.filter(pk=self.centro.pk).update(is_default=False)
        Location.objects.filter(pk=self.nord.pk).update(is_default=True)
        self.olga.location = self.nord
        self.olga.save(update_fields=["location"])
        self.assertEqual(self._remove(self.centro).json(), {"ok": True, "closed": True})

    def test_the_last_open_one_stays(self):
        from apps.accounts.models import Membership

        self._close()
        Membership.objects.get(user__email="nord@parlour.it").locations.clear()
        self.assertEqual(self._remove(self.nord).status_code, 200)
        self.assertEqual(self._remove(self.centro).json()["detail"], "Impossibile eliminare l'unica sede")

    def test_a_member_keeps_at_least_one_open_location(self):
        """Nord e Mare, con Mare già chiusa: chiusa anche Nord non potrebbe lavorare da nessuna parte."""
        from apps.accounts.models import Membership

        membership = Membership.objects.get(user__email="nord@parlour.it")
        membership.locations.set([self.nord, self.mare])
        self._close()
        self.assertIn("nord@parlour.it", self._remove(self.nord).json()["detail"])
        url = f"/api/auth/members/{membership.id}/locations"
        res = post_json(self.client, url, {"location_ids": [self.mare.id]}, **self.auth)
        self.assertEqual((res.status_code, res.json()["detail"]), (400, "Scegli almeno una sede aperta"))
        res = post_json(self.client, url, {"location_ids": [self.mare.id, self.centro.id]}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)

    def test_who_waited_for_it_waits_for_any_location(self):
        from apps.agenda.models import WaitlistEntry

        entry = WaitlistEntry.objects.create(
            salon=self.salon, client=self.anna, service=self.service, location=self.mare
        )
        self._close()
        entry.refresh_from_db()
        self.assertIsNone(entry.location)

    def test_it_reopens_as_it_was(self):
        from apps.catalog.models import ServiceLocationOverride

        ServiceLocationOverride.objects.create(service=self.service, location=self.mare, price=40)
        self._close()
        # il servizio salvato intanto non perde il prezzo della sede chiusa, che chi salva non vede
        res = put_json(self.client, f"/api/catalog/services/{self.service.id}", {
            "name_it": "Piega", "category_id": self.service.category_id, "duration_min": 60, "price": "25.00",
            "location_prices": [],
        }, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self._remove().json()["detail"], "La sede è già chiusa")
        url = f"/api/core/locations/{self.mare.id}/reopen"
        self.assertEqual(self.client.post(url, **self.nord_auth).status_code, 403)
        res = self.client.post(url, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.json()["closed_at"], res.json()["bookable_online"]), (None, False))
        self.assertEqual(self.client.post(url, **self.auth).status_code, 400)
        names = [loc["name"] for loc in self.client.get("/api/core/locations", **self.auth).json()]
        self.assertEqual(names, ["Centro", "Nord", "Mare"])
        self.assertEqual(ServiceLocationOverride.objects.get(location=self.mare).price, 40)

    def test_an_empty_location_is_deleted(self):
        spare = Location.objects.create(salon=self.salon, name="Prova")
        self.assertEqual(self._remove(spare).json(), {"ok": True, "closed": False})
        self.assertFalse(Location.objects.filter(pk=spare.pk).exists())
