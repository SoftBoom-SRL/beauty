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
