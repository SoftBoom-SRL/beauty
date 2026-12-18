"""Orario di un giorno (`ShiftOverride`): cambiato dall'agenda «solo per oggi».

Il turno si cambiava solo riscrivendo il pattern, che vale per tutte le
settimane. Ora un giorno può avere un orario suo: `shift_windows` (fonte
unica di agenda, disponibilità e statistiche) lo legge al posto del pattern,
e senza orari del giorno tutto resta com'era.
"""

import datetime as dt
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.agenda.models import Appointment, AppointmentService
from apps.catalog.models import Service, ServiceCategory
from apps.clients.models import Client
from apps.core.models import ActivityLog, Salon, SalonSettings
from common.testing import aware, post_json, put_json

from ..models import Absence, Operator, ShiftOverride, WeeklyShift
from ..services import planned_windows, roster, shift_windows
from .base import _StaffSetup


class ShiftWindowsWithOverrideTests(TestCase):
    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.operator = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="Rossi")
        for weekday in range(6):
            WeeklyShift.objects.create(
                operator=self.operator, week_index=0, weekday=weekday, start_min=540, end_min=1140,
                break_start_min=780, break_end_min=840,
            )
        self.day = dt.date(2026, 7, 1)  # mercoledì

    def fresh(self):
        return Operator.objects.prefetch_related("shifts", "absences", "shift_overrides").get(pk=self.operator.pk)

    def test_without_overrides_the_windows_are_those_of_the_pattern(self):
        """Nessun orario del giorno: le finestre di sempre, giorno per giorno."""
        op = self.fresh()
        for offset in range(14):
            day = self.day + dt.timedelta(days=offset)
            expected = [] if day.weekday() == 6 else [(540, 780), (840, 1140)]
            self.assertEqual(shift_windows(op, day), expected, day)

    def test_override_replaces_the_pattern_only_on_its_day(self):
        ShiftOverride.objects.create(operator=self.operator, date=self.day, windows=[[600, 720], [780, 960]])
        op = self.fresh()
        self.assertEqual(shift_windows(op, self.day), [(600, 720), (780, 960)])
        self.assertEqual(shift_windows(op, self.day + dt.timedelta(days=7)), [(540, 780), (840, 1140)])

    def test_rest_override_empties_the_day_and_can_open_a_rest_day(self):
        ShiftOverride.objects.create(operator=self.operator, date=self.day, windows=[])
        sunday = self.day + dt.timedelta(days=4)
        ShiftOverride.objects.create(operator=self.operator, date=sunday, windows=[[600, 900]])
        op = self.fresh()
        self.assertEqual(shift_windows(op, self.day), [])
        self.assertEqual(shift_windows(op, sunday), [(600, 900)])

    def test_absences_and_opening_hours_still_count_over_the_override(self):
        ShiftOverride.objects.create(operator=self.operator, date=self.day, windows=[[480, 1200]])
        Absence.objects.create(
            operator=self.operator, date_from=self.day, date_to=self.day, type=Absence.Type.HOLIDAY,
            start_time=dt.time(15, 0), end_time=dt.time(16, 0),
        )
        SalonSettings.objects.create(salon=self.salon, opening_hours_week={"2": [["09:00", "19:00"]]})
        op = Operator.objects.select_related("salon__settings").prefetch_related(
            "shifts", "absences", "shift_overrides").get(pk=self.operator.pk)
        self.assertEqual(shift_windows(op, self.day), [(540, 900), (960, 1140)])
        # quello che prevedeva senza le assenze: per contare ferie e permessi
        self.assertEqual(planned_windows(op, self.day), [(540, 1140)])
        Absence.objects.create(operator=self.operator, date_from=self.day, date_to=self.day, type=Absence.Type.SICK)
        self.assertEqual(shift_windows(self.fresh(), self.day), [])

    def test_out_of_team_wins_over_the_override(self):
        ShiftOverride.objects.create(operator=self.operator, date=self.day, windows=[[600, 900]])
        self.operator.employed_from = self.day + dt.timedelta(days=1)
        self.operator.save(update_fields=["employed_from"])
        self.assertEqual(shift_windows(self.fresh(), self.day), [])

    def test_roster_says_which_days_have_their_own_hours(self):
        ShiftOverride.objects.create(operator=self.operator, date=self.day, windows=[[600, 900]], note="dentista")
        days = roster(self.salon, [self.fresh()], self.day, 2)
        first, second = days[0]["cells"][0], days[1]["cells"][0]
        self.assertEqual(first["windows"], [("10:00", "15:00")])
        self.assertEqual(first["shift_override"]["windows"], [("10:00", "15:00")])
        self.assertEqual(first["shift_override"]["note"], "dentista")
        self.assertIsNone(second["shift_override"])


class DayApiTests(_StaffSetup):
    """GET/PUT/DELETE /api/staff/{id}/days/{date} e l'assenza dal pannello."""

    def setUp(self):
        super().setUp()
        self.owner = self._member("titolare@theparlour.it", owner=True)
        self.day = timezone.localdate() + dt.timedelta(days=10)
        for weekday in range(7):
            WeeklyShift.objects.create(operator=self.anna, week_index=0, weekday=weekday, start_min=540, end_min=1140)
        self.url = f"/api/staff/{self.anna.id}/days/{self.day.isoformat()}"

    def test_get_tells_pattern_and_real_windows(self):
        res = self.client.get(self.url, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual(body["pattern_windows"], [["09:00", "19:00"]])
        self.assertEqual(body["windows"], [["09:00", "19:00"]])
        self.assertIsNone(body["override"])
        self.assertEqual(body["outside_visits"], [])

    def test_put_changes_only_that_day_and_delete_restores_the_pattern(self):
        res = put_json(self.client, self.url, {"windows": [{"start_min": 600, "end_min": 780}, {"start_min": 840, "end_min": 960}], "note": " corso "}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual(body["windows"], [["10:00", "13:00"], ["14:00", "16:00"]])
        self.assertEqual(body["override"]["note"], "corso")
        self.assertEqual(body["pattern_windows"], [["09:00", "19:00"]])
        self.assertTrue(ActivityLog.objects.filter(type="operator.shift_override_set").exists())
        # il pattern non è cambiato: la settimana dopo vale ancora 9–19
        self.assertEqual(WeeklyShift.objects.filter(operator=self.anna).count(), 7)
        res = self.client.delete(self.url, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["windows"], [["09:00", "19:00"]])
        self.assertFalse(ShiftOverride.objects.exists())

    def test_rest_day(self):
        res = put_json(self.client, self.url, {"windows": []}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["windows"], [])
        self.assertEqual(res.json()["override"]["windows"], [])

    def test_a_second_save_replaces_the_first(self):
        put_json(self.client, self.url, {"windows": [{"start_min": 600, "end_min": 700}]}, **self.owner)
        put_json(self.client, self.url, {"windows": [{"start_min": 660, "end_min": 900}]}, **self.owner)
        self.assertEqual(ShiftOverride.objects.get().windows, [[660, 900]])

    def test_bad_windows_are_400(self):
        for windows in (
            [{"start_min": 900, "end_min": 600}],
            [{"start_min": 600, "end_min": 1500}],
            [{"start_min": 600, "end_min": 800}, {"start_min": 700, "end_min": 900}],
        ):
            res = put_json(self.client, self.url, {"windows": windows}, **self.owner)
            self.assertEqual(res.status_code, 400, windows)
        # contigue: lo stesso turno
        res = put_json(self.client, self.url, {"windows": [{"start_min": 600, "end_min": 780}, {"start_min": 780, "end_min": 900}]}, **self.owner)
        self.assertEqual(res.json()["windows"], [["10:00", "15:00"]])
        self.assertEqual(self.client.get(f"/api/staff/{self.anna.id}/days/2026-02-30", **self.owner).status_code, 400)

    def test_visits_outside_the_new_hours_are_409_and_never_touched(self):
        appt = self._visit(aware(self.day, 17), [(self.cut, self.anna)])
        res = put_json(self.client, self.url, {"windows": [{"start_min": 540, "end_min": 780}]}, **self.owner)
        self.assertEqual(res.status_code, 409, res.content)
        self.assertIn("17:00", res.json()["detail"])
        self.assertFalse(ShiftOverride.objects.exists(), "con il 409 non si salva niente")
        res = put_json(self.client, self.url, {"windows": [{"start_min": 540, "end_min": 780}], "force": True}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual([v["appointment_id"] for v in res.json()["outside_visits"]], [appt.id])
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.CONFIRMED)
        self.assertEqual(appt.start, aware(self.day, 17))

    def test_cancelled_and_colleague_visits_do_not_block(self):
        cancelled = self._visit(aware(self.day, 17), [(self.cut, self.anna)])
        cancelled.status = Appointment.Status.CANCELLED
        cancelled.save(update_fields=["status"])
        self._visit(aware(self.day, 17), [(self.cut, self.bea)])
        res = put_json(self.client, self.url, {"windows": [{"start_min": 540, "end_min": 780}]}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)

    def test_a_service_of_hers_inside_a_colleague_visit_counts(self):
        """La visita è di Bea, ma il secondo servizio (alle 17:30) lo fa Anna."""
        appt = Appointment.objects.create(salon=self.salon, client=self.xenia, operator=self.bea, start=aware(self.day, 17))
        AppointmentService.objects.create(appointment=appt, service=self.cut, operator=self.bea, duration_min=30, price=Decimal("30"), order=0)
        AppointmentService.objects.create(appointment=appt, service=self.cut, operator=self.anna, duration_min=30, price=Decimal("30"), order=1)
        res = put_json(self.client, self.url, {"windows": [{"start_min": 540, "end_min": 1050}]}, **self.owner)
        self.assertEqual(res.status_code, 409, res.content)
        self.assertIn("17:30", res.json()["detail"])

    def test_day_absence_from_the_agenda(self):
        self._visit(aware(self.day, 10), [(self.cut, self.anna)])
        absence_url = self.url + "/absence"
        res = post_json(self.client, absence_url, {"type": "sick"}, **self.owner)
        self.assertEqual(res.status_code, 409, res.content)
        self.assertFalse(Absence.objects.exists())
        res = post_json(self.client, absence_url, {"type": "sick", "force": True}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["windows"], [])
        self.assertEqual(res.json()["absence"]["type"], "sick")
        absence = Absence.objects.get()
        self.assertEqual((absence.date_from, absence.date_to, absence.type), (self.day, self.day, "sick"))
        self.assertEqual(post_json(self.client, absence_url, {"type": "boh"}, **self.owner).status_code, 400)

    def test_writing_needs_the_team_permission(self):
        agenda_only = self._member("reception@theparlour.it", scopes=["agenda"])
        self.assertEqual(self.client.get(self.url, **agenda_only).status_code, 403)
        self.assertEqual(put_json(self.client, self.url, {"windows": []}, **agenda_only).status_code, 403)
        self.assertEqual(self.client.delete(self.url, **agenda_only).status_code, 403)
        self.assertEqual(post_json(self.client, self.url + "/absence", {"type": "vacation"}, **agenda_only).status_code, 403)
        team = self._member("manager@theparlour.it", scopes=["team"])
        self.assertEqual(put_json(self.client, self.url, {"windows": []}, **team).status_code, 200)

    def test_another_salon_operator_is_404(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        stranger = Operator.objects.create(salon=other, first_name="X", last_name="Y")
        url = f"/api/staff/{stranger.id}/days/{self.day.isoformat()}"
        self.assertEqual(put_json(self.client, url, {"windows": []}, **self.owner).status_code, 404)
        self.assertEqual(self.client.get(url, **self.owner).status_code, 404)


class OverrideReachesTheAgendaTests(TestCase):
    """L'orario del giorno arriva dove arrivano i turni: vista giorno,
    disponibilità e occupazione di Analisi leggono tutte `shift_windows`."""

    def setUp(self):
        from apps.accounts.models import Membership, User
        from common.testing import bearer

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        SalonSettings.objects.create(salon=self.salon, slot_interval_min=15, automation_delay_seconds=0)
        cat = ServiceCategory.objects.create(salon=self.salon, name_it="Capelli")
        self.cut = Service.objects.create(salon=self.salon, category=cat, name_it="Taglio", duration_min=30, price=Decimal("30"))
        self.anna = Operator.objects.create(salon=self.salon, first_name="Anna", last_name="A")
        self.anna.services.add(self.cut)
        for weekday in range(7):
            WeeklyShift.objects.create(operator=self.anna, week_index=0, weekday=weekday, start_min=540, end_min=1140)
        self.client_row = Client.objects.create(salon=self.salon, first_name="Xenia", phone="+393331112233")
        user = User.objects.create_user(email="titolare@theparlour.it", password="x-Segreta-1")
        Membership.objects.create(user=user, salon=self.salon, is_owner=True)
        self.auth = bearer(user, self.salon)
        self.day = timezone.localdate() + dt.timedelta(days=10)
        ShiftOverride.objects.create(operator=self.anna, date=self.day, windows=[[600, 720]])

    def test_day_view_shows_the_hours_of_the_day(self):
        rows = self.client.get("/api/agenda/day", {"date": self.day.isoformat()}, **self.auth).json()
        self.assertEqual(rows[0]["windows"], [["10:00", "12:00"]])
        next_week = (self.day + dt.timedelta(days=7)).isoformat()
        rows = self.client.get("/api/agenda/day", {"date": next_week}, **self.auth).json()
        self.assertEqual(rows[0]["windows"], [["09:00", "19:00"]])

    def test_free_slots_follow_the_hours_of_the_day(self):
        from apps.agenda.services.availability import get_free_slots

        slots = get_free_slots(self.salon, self.day, [{"service_id": self.cut.id, "operator_id": None}])
        starts = sorted({timezone.localtime(dt.datetime.fromisoformat(str(s["start"]))).strftime("%H:%M") for s in slots})
        self.assertEqual(starts[0], "10:00")
        self.assertEqual(starts[-1], "11:30")

    def test_rest_day_override_takes_her_off_the_week(self):
        ShiftOverride.objects.filter(operator=self.anna).update(windows=[])
        monday = self.day - dt.timedelta(days=self.day.weekday())
        week = self.client.get("/api/agenda/week", {"start": monday.isoformat()}, **self.auth).json()
        day = next(d for d in week if d["date"] == self.day.isoformat())
        self.assertEqual(day["shifts"][0]["windows"], [])
