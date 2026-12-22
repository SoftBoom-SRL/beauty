"""Profili sede nello Staff: chi è limitato ad alcune sedi vede le loro operatrici.

Le operatrici senza sede (chi gira fra le sedi) restano visibili a tutti; la
scheda di un'operatrice di un'altra sede è un 404, anche dall'orario del giorno
e dall'area HR (contratti, monte ferie, riepilogo). Chi non ha sedi assegnate
vede l'elenco di sempre.
"""

from decimal import Decimal

from django.test import TestCase

from apps.accounts.models import Membership, Role, User
from apps.core.models import Location, Salon
from apps.sales.models import Sale, SaleLine
from common.testing import bearer, post_json, put_json

from ..models import Absence, LeaveAllowance, Operator, OperatorContract, ShiftOverride


class StaffLocationAccessTests(TestCase):
    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.nord = Location.objects.create(salon=self.salon, name="Nord")
        self.giulia = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="A", location=self.centro)
        self.marta = Operator.objects.create(salon=self.salon, first_name="Marta", last_name="B", location=self.nord)
        self.lia = Operator.objects.create(salon=self.salon, first_name="Lia", last_name="C")
        role = Role.objects.create(salon=self.salon, name="Capo sede di prova", scopes=["team", "agenda", "sales"])
        self.all_user = User.objects.create_user(email="tutte@parlour.it", password="x")
        Membership.objects.create(user=self.all_user, salon=self.salon, role=role)
        self.centro_user = User.objects.create_user(email="centro@parlour.it", password="x")
        Membership.objects.create(user=self.centro_user, salon=self.salon, role=role).locations.set([self.centro])

    def _get(self, user, url, **params):
        return self.client.get(url, params, **bearer(user, self.salon))

    def test_without_locations_the_list_is_the_same_as_before(self):
        ids = {o["id"] for o in self._get(self.all_user, "/api/staff/").json()}
        self.assertEqual(ids, {self.giulia.id, self.marta.id, self.lia.id})

    def test_she_sees_the_stylists_of_her_location_and_the_floating_ones(self):
        ids = {o["id"] for o in self._get(self.centro_user, "/api/staff/").json()}
        self.assertEqual(ids, {self.giulia.id, self.lia.id})
        roster = self._get(self.centro_user, "/api/staff/roster", start="2026-12-07", days=7).json()
        self.assertEqual({o["id"] for o in roster["operators"]}, {self.giulia.id, self.lia.id})
        res = self._get(self.centro_user, "/api/staff/roster", start="2026-12-07", days=7, location_id=self.nord.id)
        self.assertEqual(res.status_code, 403)

    def test_the_card_of_a_stylist_of_another_location_does_not_exist_for_her(self):
        self.assertEqual(self._get(self.centro_user, f"/api/staff/{self.marta.id}").status_code, 404)
        self.assertEqual(self._get(self.centro_user, f"/api/staff/{self.marta.id}/performance").status_code, 404)
        res = put_json(
            self.client, f"/api/staff/{self.marta.id}", {"role_title": "Capo"}, **bearer(self.centro_user, self.salon)
        )
        self.assertEqual(res.status_code, 404)
        self.assertEqual(self._get(self.centro_user, f"/api/staff/{self.giulia.id}").status_code, 200)
        self.assertEqual(self._get(self.all_user, f"/api/staff/{self.marta.id}").status_code, 200)

    def test_she_cannot_move_a_stylist_to_another_location(self):
        res = put_json(
            self.client, f"/api/staff/{self.giulia.id}", {"location_id": self.nord.id},
            **bearer(self.centro_user, self.salon),
        )
        self.assertEqual(res.status_code, 403)

    def test_she_cannot_take_a_floating_stylist_to_her_location(self):
        """Rilievo 17: Lia gira su tutte le sedi; spostandola al Centro sparirebbe dall'agenda di Nord."""
        auth = bearer(self.centro_user, self.salon)
        res = put_json(self.client, f"/api/staff/{self.lia.id}", {"location_id": self.centro.id}, **auth)
        self.assertEqual(res.status_code, 403)
        self.assertIn("sedi a cui non hai accesso", res.json()["detail"])
        # nemmeno il resto della scheda: servizi e stato valgono anche a Nord
        res = put_json(self.client, f"/api/staff/{self.lia.id}", {"role_title": "Capo"}, **auth)
        self.assertEqual(res.status_code, 403)
        self.assertEqual(self.client.delete(f"/api/staff/{self.lia.id}", **auth).status_code, 403)
        self.lia.refresh_from_db()
        self.assertIsNone(self.lia.location_id)
        self.assertTrue(self.lia.active)
        self.assertEqual(self.lia.role_title, "")

    def test_she_cannot_take_the_access_from_a_stylist_of_another_location(self):
        """Passare l'accesso da una scheda all'altra modifica tutte e due (11-19)."""
        body = {"user_id": self.all_user.id, "move_user": True}
        url, auth = f"/api/staff/{self.giulia.id}", bearer(self.centro_user, self.salon)
        for there in (self.marta, self.lia):
            with self.subTest(operator=there.first_name):
                Operator.objects.update(user=None)
                Operator.objects.filter(pk=there.pk).update(user=self.all_user)
                self.assertEqual(put_json(self.client, url, body, **auth).status_code, 403)
                self.assertEqual(Operator.objects.get(user=self.all_user), there)

    def test_she_still_changes_the_shift_cycle_of_a_floating_stylist(self):
        """La lunghezza del ciclo va con i turni, che di chi gira fra le sedi gestisce anche lei."""
        res = put_json(
            self.client, f"/api/staff/{self.lia.id}", {"cycle_weeks": 2}, **bearer(self.centro_user, self.salon)
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.lia.refresh_from_db()
        self.assertEqual(self.lia.cycle_weeks, 2)

    def test_she_cannot_send_her_stylist_to_all_locations(self):
        res = put_json(
            self.client, f"/api/staff/{self.giulia.id}", {"location_id": None},
            **bearer(self.centro_user, self.salon),
        )
        self.assertEqual(res.status_code, 403)
        self.giulia.refresh_from_db()
        self.assertEqual(self.giulia.location_id, self.centro.id)

    def test_she_creates_stylists_only_in_her_locations(self):
        auth = bearer(self.centro_user, self.salon)
        body = {"first_name": "Nuova", "last_name": "D"}
        self.assertEqual(post_json(self.client, "/api/staff/", body, **auth).status_code, 403)
        self.assertEqual(
            post_json(self.client, "/api/staff/", {**body, "location_id": self.nord.id}, **auth).status_code, 403
        )
        self.assertFalse(Operator.objects.filter(first_name="Nuova").exists())
        res = post_json(self.client, "/api/staff/", {**body, "location_id": self.centro.id}, **auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location_id"], self.centro.id)

    def test_she_still_edits_the_stylists_of_her_location(self):
        auth = bearer(self.centro_user, self.salon)
        res = put_json(self.client, f"/api/staff/{self.giulia.id}", {"role_title": "Capo"}, **auth)
        self.assertEqual(res.status_code, 200, res.content)
        res = put_json(self.client, f"/api/staff/{self.giulia.id}", {"location_id": self.centro.id}, **auth)
        self.assertEqual(res.status_code, 200, res.content)

    def test_without_locations_stylists_are_managed_as_before(self):
        auth = bearer(self.all_user, self.salon)
        res = post_json(self.client, "/api/staff/", {"first_name": "Nuova", "last_name": "D"}, **auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIsNone(res.json()["location_id"])
        res = put_json(self.client, f"/api/staff/{self.lia.id}", {"location_id": self.nord.id}, **auth)
        self.assertEqual(res.status_code, 200, res.content)
        res = put_json(self.client, f"/api/staff/{self.marta.id}", {"location_id": None}, **auth)
        self.assertEqual(res.status_code, 200, res.content)

    def test_the_performance_can_be_read_location_by_location(self):
        """Lia gira: 40 € al Centro, 60 € a Nord, 5 € al banco senza sede."""
        for amount, location in (("40.00", self.centro), ("60.00", self.nord), ("5.00", None)):
            sale = Sale.objects.create(salon=self.salon, kind=Sale.Kind.POS, location=location, total=Decimal(amount))
            SaleLine.objects.create(
                sale=sale, operator=self.lia, line_type=SaleLine.LineType.SERVICE, qty=1,
                unit_price=Decimal(amount), amount=Decimal(amount),
            )
        url = f"/api/staff/{self.lia.id}/performance"
        total = lambda rows: sum(Decimal(r["revenue"]) for r in rows)  # noqa: E731
        self.assertEqual(total(self._get(self.all_user, url, months=1).json()), Decimal("105.00"))
        self.assertEqual(total(self._get(self.all_user, url, months=1, location_id=self.nord.id).json()), Decimal("65.00"))
        # chi vede solo il Centro conta il Centro e quello che non ha sede
        self.assertEqual(total(self._get(self.centro_user, url, months=1).json()), Decimal("45.00"))

    def test_the_month_revenue_in_the_list_follows_her_locations(self):
        """Rilievo 20: Lia gira; nell'elenco chi vede solo il Centro contava anche i 60 € di Nord."""
        for amount, location in (("40.00", self.centro), ("60.00", self.nord), ("5.00", None)):
            sale = Sale.objects.create(salon=self.salon, kind=Sale.Kind.POS, location=location, total=Decimal(amount))
            SaleLine.objects.create(
                sale=sale, operator=self.lia, line_type=SaleLine.LineType.SERVICE, qty=1,
                unit_price=Decimal(amount), amount=Decimal(amount),
            )
        revenue = lambda user: next(  # noqa: E731
            Decimal(o["month_revenue"]) for o in self._get(user, "/api/staff/").json() if o["id"] == self.lia.id
        )
        self.assertEqual(revenue(self.all_user), Decimal("105.00"))
        self.assertEqual(revenue(self.centro_user), Decimal("45.00"))

    def test_the_clients_of_today_in_the_list_follow_her_locations(self):
        """Come l'incasso del mese (rilievo 20): Lia gira; chi vede solo il Centro contava anche la cliente di Nord."""
        from django.utils import timezone

        from apps.agenda.models import Appointment, AppointmentService
        from apps.catalog.models import Service, ServiceCategory
        from apps.clients.models import Client
        from common.testing import aware

        cat = ServiceCategory.objects.create(salon=self.salon, name_it="Capelli")
        cut = Service.objects.create(salon=self.salon, category=cat, name_it="Taglio", duration_min=30,
                                     price=Decimal("30"))
        today = timezone.localdate()
        for hour, location in ((10, self.centro), (12, self.nord), (15, None)):
            client = Client.objects.create(salon=self.salon, first_name=f"Cliente {hour}", phone=f"+3933311122{hour}")
            appt = Appointment.objects.create(salon=self.salon, client=client, operator=self.lia,
                                              start=aware(today, hour), location=location)
            AppointmentService.objects.create(appointment=appt, service=cut, operator=self.lia,
                                              duration_min=30, price=cut.price)
        clients = lambda user: next(  # noqa: E731
            o["today_clients"] for o in self._get(user, "/api/staff/").json() if o["id"] == self.lia.id
        )
        self.assertEqual(clients(self.all_user), 3)
        self.assertEqual(clients(self.centro_user), 2)

    def test_the_clients_she_served_follow_the_locations_of_who_reads(self):
        """Lia gira: chi vede solo il Centro leggeva anche la cliente di Nord e quanto ci
        ha speso (04-04 della revisione del 22/12/2026)."""
        import datetime as dt

        from django.utils import timezone

        from apps.agenda.models import Appointment
        from apps.clients.models import Client

        anna = Client.objects.create(salon=self.salon, first_name="Anna", phone="+393331112210")
        bea = Client.objects.create(salon=self.salon, first_name="Bea", phone="+393331112211")
        now = timezone.now()
        for client, location, days, amount in (
            (anna, self.centro, 3, "40.00"), (anna, self.nord, 2, "60.00"), (bea, self.nord, 1, "90.00"),
        ):
            visit = Appointment.objects.create(
                salon=self.salon, client=client, operator=self.lia, location=location,
                start=now - dt.timedelta(days=days), status="closed",
            )
            sale = Sale.objects.create(
                salon=self.salon, kind="checkout", client=client, appointment=visit, location=location,
                total=Decimal(amount),
            )
            SaleLine.objects.create(
                sale=sale, operator=self.lia, line_type=SaleLine.LineType.SERVICE, qty=1,
                unit_price=Decimal(amount), amount=Decimal(amount),
            )
        served = lambda user: [  # noqa: E731
            (r["first_name"], r["visits"], Decimal(r["total_spent"]))
            for r in self._get(user, f"/api/staff/{self.lia.id}/clients").json()
        ]
        self.assertEqual(served(self.all_user), [("Bea", 1, Decimal("90.00")), ("Anna", 2, Decimal("100.00"))])
        self.assertEqual(served(self.centro_user), [("Anna", 1, Decimal("40.00"))])

    # ---- orario del giorno e area HR ----------------------------------------

    def _hr_calls(self, user, operator):
        """Le chiamate dell'orario del giorno e dell'area HR: {nome: status}."""
        auth = bearer(user, self.salon)
        base = f"/api/staff/{operator.id}"
        day = f"{base}/days/2026-12-21"
        window = {"windows": [{"start_min": 600, "end_min": 900}], "force": True}
        contract = {"kind": "part_time", "start_date": "2026-01-15", "gross_monthly_salary": "1250.00"}
        return {
            "day": self.client.get(day, **auth).status_code,
            "set_day": put_json(self.client, day, window, **auth).status_code,
            "clear_day": self.client.delete(day, **auth).status_code,
            "absence": post_json(self.client, f"{day}/absence", {"type": "sick", "force": True}, **auth).status_code,
            "hr_summary": self.client.get(f"{base}/hr-summary", {"year": 2026}, **auth).status_code,
            "allowance": put_json(
                self.client, f"{base}/leave-allowance/2026", {"vacation_days": "22"}, **auth
            ).status_code,
            "contracts": self.client.get(f"{base}/contracts", **auth).status_code,
            "new_contract": post_json(self.client, f"{base}/contracts", contract, **auth).status_code,
        }

    def test_without_locations_day_schedule_and_hr_work_as_before(self):
        calls = self._hr_calls(self.all_user, self.marta)
        self.assertEqual(set(calls.values()), {200}, calls)
        self.assertEqual(OperatorContract.objects.filter(operator=self.marta).count(), 1)
        self.assertTrue(LeaveAllowance.objects.filter(operator=self.marta).exists())

    def test_day_schedule_and_hr_of_a_stylist_of_another_location_are_404(self):
        contract = OperatorContract.objects.create(operator=self.marta, kind="permanent", start_date="2025-01-01")
        calls = self._hr_calls(self.centro_user, self.marta)
        self.assertEqual(set(calls.values()), {404}, calls)
        auth = bearer(self.centro_user, self.salon)
        url = f"/api/staff/{self.marta.id}/contracts/{contract.id}"
        self.assertEqual(put_json(self.client, url, {"note": "x"}, **auth).status_code, 404)
        self.assertEqual(self.client.delete(url, **auth).status_code, 404)
        self.assertEqual(self.client.delete(f"{url}/document", **auth).status_code, 404)
        # niente è stato scritto
        self.assertFalse(ShiftOverride.objects.filter(operator=self.marta).exists())
        self.assertFalse(Absence.objects.filter(operator=self.marta).exists())
        self.assertFalse(LeaveAllowance.objects.filter(operator=self.marta).exists())
        self.assertEqual(list(OperatorContract.objects.filter(operator=self.marta)), [contract])

    def test_day_schedule_and_hr_of_her_location_and_of_floating_stylists_work(self):
        for operator in (self.giulia, self.lia):
            calls = self._hr_calls(self.centro_user, operator)
            self.assertEqual(set(calls.values()), {200}, (operator.first_name, calls))


class DayVisitsOfOtherLocationsTests(TestCase):
    """L'orario del giorno di chi gira fra le sedi: le visite fuori orario sono quelle delle sedi di chi guarda.

    `GET /api/staff/{id}/days/{date}` elencava fra le visite fuori orario di Lia anche quelle
    di Nord, col nome della cliente, alla responsabile del Centro che Nord non lo vede. Ora per
    chi ha un profilo sede sono quelle delle sue sedi e quelle senza sede, come in agenda; chi
    vede tutte le sedi le vede tutte, anche guardando una sede sola, come prima.
    """

    def setUp(self):
        import datetime as dt

        from django.utils import timezone

        from apps.agenda.models import Appointment, AppointmentService
        from apps.catalog.models import Service, ServiceCategory
        from apps.clients.models import Client
        from common.testing import aware

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.nord = Location.objects.create(salon=self.salon, name="Nord")
        self.lia = Operator.objects.create(salon=self.salon, first_name="Lia", last_name="C")  # gira, senza turni
        role = Role.objects.create(salon=self.salon, name="Team di prova", scopes=["team"])
        self.all_user = User.objects.create_user(email="tutte@parlour.it", password="x")
        Membership.objects.create(user=self.all_user, salon=self.salon, role=role)
        self.centro_user = User.objects.create_user(email="centro@parlour.it", password="x")
        Membership.objects.create(user=self.centro_user, salon=self.salon, role=role).locations.set([self.centro])
        cat = ServiceCategory.objects.create(salon=self.salon, name_it="Capelli")
        cut = Service.objects.create(salon=self.salon, category=cat, name_it="Taglio", duration_min=30,
                                     price=Decimal("30"))
        self.day = timezone.localdate() + dt.timedelta(days=1)
        for hour, name, location in ((10, "Carla Centro", self.centro), (12, "Nora Nord", self.nord),
                                     (15, "Sara Senza", None)):
            client = Client.objects.create(salon=self.salon, first_name=name, phone=f"+3933311122{hour}")
            appt = Appointment.objects.create(salon=self.salon, client=client, operator=self.lia,
                                              start=aware(self.day, hour), location=location)
            AppointmentService.objects.create(appointment=appt, service=cut, operator=self.lia,
                                              duration_min=30, price=cut.price)

    def _outside(self, user, **params):
        res = self.client.get(f"/api/staff/{self.lia.id}/days/{self.day.isoformat()}", params,
                              **bearer(user, self.salon))
        self.assertEqual(res.status_code, 200, res.content)
        return [v["client_name"] for v in res.json()["outside_visits"]]

    def test_she_sees_the_visits_of_her_locations_and_those_without_one(self):
        self.assertEqual(self._outside(self.centro_user), ["Carla Centro", "Sara Senza"])
        self.assertEqual(self._outside(self.centro_user, location_id=self.centro.id), ["Carla Centro", "Sara Senza"])

    def test_without_location_profiles_it_is_as_before(self):
        everyone = ["Carla Centro", "Nora Nord", "Sara Senza"]
        self.assertEqual(self._outside(self.all_user), everyone)
        self.assertEqual(self._outside(self.all_user, location_id=self.centro.id), everyone)

    def test_the_409_of_the_day_does_not_name_the_clients_of_other_locations(self):
        """Cambiando il giorno di Lia (un giorno senza sede, che le tocca) il 409 elencava le visite
        rimaste fuori col nome della cliente, anche quella di Nord. Il conflitto resta, il nome no."""
        url = f"/api/staff/{self.lia.id}/days/{self.day.isoformat()}"
        auth = bearer(self.centro_user, self.salon)
        # lo stesso segnando le ferie dalla scheda Staff
        period = {"date_from": self.day.isoformat(), "date_to": self.day.isoformat(), "type": "vacation"}
        for res, said in (
            (put_json(self.client, url, {"windows": []}, **auth), "3 visite restano fuori"),
            (post_json(self.client, f"{url}/absence", {"type": "vacation"}, **auth), "3 visite cadono"),
            (post_json(self.client, f"/api/staff/{self.lia.id}/absences", period, **auth), "3 visite cadono"),
        ):
            self.assertEqual(res.status_code, 409, res.content)
            detail = res.json()["detail"]
            self.assertIn(said, detail)
            self.assertIn("10:00 Carla Centro", detail)
            self.assertIn("15:00 Sara Senza", detail)
            self.assertIn("12:00 (altra sede)", detail)
            self.assertNotIn("Nora", detail)
        # chi vede tutte le sedi legge i nomi di tutte, come prima
        res = put_json(self.client, url, {"windows": []}, **bearer(self.all_user, self.salon))
        self.assertEqual(res.status_code, 409)
        self.assertIn("12:00 Nora Nord", res.json()["detail"])
