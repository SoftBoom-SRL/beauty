"""Area HR: malattia e formazione fra le assenze, monte ferie e permessi,
riepilogo dell'anno, e la malattia nascosta a chi non gestisce il personale.

Prima malattia e formazione finivano in «Altro», e a fine anno i giorni di
ferie goduti e residui si contavano a mano sul calendario.
"""

import datetime as dt
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.core.models import Salon, SalonSettings
from common.testing import post_json, put_json

from ..hr import hr_summary
from ..models import Absence, LeaveAllowance, Operator, ShiftOverride, WeeklyShift
from .base import _StaffSetup


def _op(operator):
    return (
        Operator.objects.select_related("salon", "salon__settings")
        .prefetch_related("shifts", "absences", "shift_overrides")
        .get(pk=operator.pk)
    )


class HrSummaryCountTests(TestCase):
    """Ferie in giorni di turno, permessi in ore di turno, malattia in giorni
    di calendario: le regole di `hr.py`."""

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.anna = Operator.objects.create(salon=self.salon, first_name="Anna", last_name="A")
        # lunedì–sabato 9–18 con pausa 13–14: otto ore al giorno, domenica riposo
        for weekday in range(6):
            WeeklyShift.objects.create(
                operator=self.anna, week_index=0, weekday=weekday, start_min=540, end_min=1080,
                break_start_min=780, break_end_min=840,
            )

    def absence(self, start, end, type_, hours=None, note=""):
        start_time, end_time = (dt.time(*hours[0]), dt.time(*hours[1])) if hours else (None, None)
        return Absence.objects.create(
            operator=self.anna, date_from=start, date_to=end, type=type_, note=note,
            start_time=start_time, end_time=end_time,
        )

    def test_nothing_configured_means_no_residuals(self):
        self.absence(dt.date(2026, 8, 3), dt.date(2026, 8, 9), Absence.Type.VACATION)
        out = hr_summary(_op(self.anna), 2026)
        self.assertEqual(out["vacation"]["used_days"], Decimal("6"))
        self.assertIsNone(out["vacation"]["residual_days"])
        self.assertIsNone(out["permits"]["residual_hours"])
        self.assertIsNone(out["allowance"]["year"])

    def test_vacation_counts_working_days_and_residual_follows_the_allowance(self):
        # una settimana intera, domenica compresa: sei giorni di turno, non sette
        self.absence(dt.date(2026, 8, 3), dt.date(2026, 8, 9), Absence.Type.VACATION)
        LeaveAllowance.objects.create(operator=self.anna, year=2026, vacation_days=Decimal("26"), permit_hours=Decimal("72"))
        out = hr_summary(_op(self.anna), 2026)
        self.assertEqual(out["vacation"]["used_days"], Decimal("6"))
        self.assertEqual(out["vacation"]["residual_days"], Decimal("20"))
        vacation = next(r for r in out["by_type"] if r["type"] == "vacation")
        self.assertEqual((vacation["calendar_days"], vacation["work_days"]), (7, 6))

    def test_a_rest_day_of_the_day_override_is_not_a_vacation_day(self):
        ShiftOverride.objects.create(operator=self.anna, date=dt.date(2026, 8, 4), windows=[])
        self.absence(dt.date(2026, 8, 3), dt.date(2026, 8, 9), Absence.Type.VACATION)
        self.assertEqual(hr_summary(_op(self.anna), 2026)["vacation"]["used_days"], Decimal("5"))

    def test_permits_count_the_hours_taken_from_the_shift(self):
        LeaveAllowance.objects.create(operator=self.anna, year=2026, permit_hours=Decimal("72"))
        self.absence(dt.date(2026, 3, 4), dt.date(2026, 3, 4), Absence.Type.PERMIT, ((15, 0), (17, 0)))
        # 17–19 su un turno che finisce alle 18: un'ora sola
        self.absence(dt.date(2026, 3, 5), dt.date(2026, 3, 5), Absence.Type.PERMIT, ((17, 0), (19, 0)))
        # una giornata intera di permesso: le otto ore di turno
        self.absence(dt.date(2026, 3, 11), dt.date(2026, 3, 11), Absence.Type.PERMIT)
        out = hr_summary(_op(self.anna), 2026)
        self.assertEqual(out["permits"]["used_hours"], Decimal("11.00"))
        self.assertEqual(out["permits"]["residual_hours"], Decimal("61.00"))

    def test_holidays_do_not_eat_the_permit_hours(self):
        """La dashboard chiama «Festività» il tipo `holiday`, e i saloni l'hanno usato per il
        24 dicembre e Ferragosto: scalarlo dal monte ore dava permessi «già usati» mai presi."""
        LeaveAllowance.objects.create(operator=self.anna, year=2026, permit_hours=Decimal("32"))
        self.absence(dt.date(2026, 8, 14), dt.date(2026, 8, 14), Absence.Type.HOLIDAY, note="chiusura")
        self.absence(dt.date(2026, 12, 24), dt.date(2026, 12, 24), Absence.Type.HOLIDAY)
        out = hr_summary(_op(self.anna), 2026)
        self.assertEqual(out["permits"]["used_hours"], Decimal("0.00"))
        self.assertEqual(out["permits"]["residual_hours"], Decimal("32.00"))
        holiday = next(r for r in out["by_type"] if r["type"] == "holiday")
        self.assertEqual((holiday["count"], holiday["work_days"]), (2, 2))  # restano nel riepilogo per tipo

    def test_hours_on_a_day_already_absent_do_not_count_twice(self):
        self.absence(dt.date(2026, 3, 4), dt.date(2026, 3, 4), Absence.Type.VACATION)
        self.absence(dt.date(2026, 3, 4), dt.date(2026, 3, 4), Absence.Type.PERMIT, ((15, 0), (17, 0)))
        out = hr_summary(_op(self.anna), 2026)
        self.assertEqual(out["permits"]["used_hours"], Decimal("0.00"))
        self.assertEqual(out["vacation"]["used_days"], Decimal("1"))

    def test_the_same_hours_are_taken_once(self):
        """07-11 della revisione del 22/12/2026: il permesso 9–11 salvato da due persone
        scalava quattro ore invece di due."""
        day = dt.date(2026, 3, 2)
        for hours in (((9, 0), (11, 0)), ((9, 0), (11, 0)), ((10, 0), (12, 0))):
            self.absence(day, day, Absence.Type.PERMIT, hours)
        self.assertEqual(hr_summary(_op(self.anna), 2026)["permits"]["used_hours"], Decimal("3.00"))
        # un altro giorno e un'altra fascia contano come sempre
        self.absence(day, day + dt.timedelta(days=1), Absence.Type.PERMIT, ((16, 0), (17, 0)))
        self.assertEqual(hr_summary(_op(self.anna), 2026)["permits"]["used_hours"], Decimal("5.00"))
        # senza turni impostati, lo stesso
        WeeklyShift.objects.filter(operator=self.anna).delete()
        self.assertEqual(hr_summary(_op(self.anna), 2026)["permits"]["used_hours"], Decimal("5.00"))

    def test_sickness_during_vacation_interrupts_it(self):
        LeaveAllowance.objects.create(operator=self.anna, year=2026, vacation_days=Decimal("26"))
        self.absence(dt.date(2026, 8, 3), dt.date(2026, 8, 9), Absence.Type.VACATION)
        self.absence(dt.date(2026, 8, 5), dt.date(2026, 8, 6), Absence.Type.SICK, note="febbre")
        out = hr_summary(_op(self.anna), 2026)
        self.assertEqual(out["vacation"]["used_days"], Decimal("4"))
        self.assertEqual(out["vacation"]["residual_days"], Decimal("22"))
        self.assertEqual(out["sick"], {"days": 2, "work_days": 2, "episodes": 1})

    def test_sickness_counts_calendar_days_inside_the_year(self):
        self.absence(dt.date(2026, 12, 30), dt.date(2027, 1, 3), Absence.Type.SICK)
        self.assertEqual(hr_summary(_op(self.anna), 2026)["sick"]["days"], 2)
        out = hr_summary(_op(self.anna), 2027)
        self.assertEqual(out["sick"]["days"], 3)
        self.assertEqual(out["sick"]["work_days"], 2, "il 1° e il 2 gennaio 2027 sono venerdì e sabato, il 3 domenica")
        self.assertEqual(len(out["history"]), 1)

    def test_allowance_carries_over_to_the_next_years(self):
        LeaveAllowance.objects.create(operator=self.anna, year=2025, vacation_days=Decimal("26"))
        out = hr_summary(_op(self.anna), 2026)
        self.assertEqual(out["allowance"]["year"], 2025)
        self.assertTrue(out["allowance"]["inherited"])
        self.assertEqual(out["vacation"]["residual_days"], Decimal("26"))
        self.assertIsNone(hr_summary(_op(self.anna), 2024)["allowance"]["year"])

    def test_zero_allowance_is_not_managed(self):
        LeaveAllowance.objects.create(operator=self.anna, year=2026, vacation_days=Decimal("0"), permit_hours=None)
        self.assertIsNone(hr_summary(_op(self.anna), 2026)["vacation"]["residual_days"])

    def test_without_shifts_days_follow_the_opening_hours(self):
        WeeklyShift.objects.filter(operator=self.anna).delete()
        self.absence(dt.date(2026, 8, 3), dt.date(2026, 8, 9), Absence.Type.VACATION)
        out = hr_summary(_op(self.anna), 2026)
        self.assertFalse(out["counted_on_shifts"])
        self.assertEqual(out["vacation"]["used_days"], Decimal("7"), "senza orari del centro conta ogni giorno")
        week = {str(d): [["09:00", "19:00"]] for d in range(6)}
        week["6"] = []
        SalonSettings.objects.create(salon=self.salon, opening_hours_week=week)
        self.assertEqual(hr_summary(_op(self.anna), 2026)["vacation"]["used_days"], Decimal("6"))


class HrApiTests(_StaffSetup):
    def setUp(self):
        super().setUp()
        self.owner = self._member("titolare@theparlour.it", owner=True)
        self.reception = self._member("reception@theparlour.it", scopes=["agenda", "clients"])

    def test_new_absence_types_are_accepted(self):
        for type_ in ("sick", "training", "permit"):
            res = post_json(
                self.client, f"/api/staff/{self.anna.id}/absences",
                {"date_from": "2026-03-02", "date_to": "2026-03-03", "type": type_}, **self.owner,
            )
            self.assertEqual(res.status_code, 200, res.content)
            self.assertEqual(res.json()["type"], type_)

    def test_existing_types_unchanged(self):
        """Ferie, festività e altro restano quelli: valori e risposte. L'etichetta di
        `holiday` è «Festività», come la dashboard l'ha sempre mostrata."""
        self.assertEqual(
            [(c.value, c.label) for c in Absence.Type][:3],
            [("vacation", "Ferie"), ("holiday", "Festività"), ("other", "Altro")],
        )
        res = post_json(
            self.client, f"/api/staff/{self.anna.id}/absences",
            {"date_from": "2026-03-02", "date_to": "2026-03-02", "type": "vacation", "note": "mare"}, **self.reception,
        )
        self.assertEqual(res.status_code, 403, "le assenze si scrivono col permesso team, come prima")
        Absence.objects.create(operator=self.anna, date_from=dt.date(2026, 3, 2), date_to=dt.date(2026, 3, 2), type="vacation", note="mare")
        rows = self.client.get(f"/api/staff/{self.anna.id}/absences", **self.reception).json()
        self.assertEqual([(r["type"], r["note"]) for r in rows], [("vacation", "mare")])

    def test_sickness_is_hidden_from_who_does_not_manage_the_team(self):
        today = timezone.localdate()
        for weekday in range(7):
            WeeklyShift.objects.create(operator=self.anna, week_index=0, weekday=weekday, start_min=540, end_min=1080)
        Absence.objects.create(operator=self.anna, date_from=today, date_to=today, type="sick", note="influenza")
        mine = self.client.get(f"/api/staff/{self.anna.id}/absences", **self.reception).json()
        self.assertEqual([(r["type"], r["note"]) for r in mine], [("other", "")])
        theirs = self.client.get(f"/api/staff/{self.anna.id}/absences", **self.owner).json()
        self.assertEqual([(r["type"], r["note"]) for r in theirs], [("sick", "influenza")])
        listed = {r["id"]: r for r in self.client.get("/api/staff/", **self.reception).json()}
        self.assertEqual(listed[self.anna.id]["absence_type"], "other")
        listed = {r["id"]: r for r in self.client.get("/api/staff/", **self.owner).json()}
        self.assertEqual(listed[self.anna.id]["absence_type"], "sick")
        roster = self.client.get("/api/staff/roster", {"start": today.isoformat(), "days": 1}, **self.reception).json()
        cell = next(c for c in roster["days"][0]["cells"] if c["operator_id"] == self.anna.id)
        self.assertEqual((cell["absence"]["type"], cell["absence"]["note"]), ("other", ""))
        monday = today - dt.timedelta(days=today.weekday())
        week = self.client.get("/api/agenda/week", {"start": monday.isoformat()}, **self.reception).json()
        day = next(d for d in week if d["date"] == today.isoformat())
        self.assertEqual(next(s for s in day["shifts"] if s["operator_id"] == self.anna.id)["absence"], "other")
        week = self.client.get("/api/agenda/week", {"start": monday.isoformat()}, **self.owner).json()
        day = next(d for d in week if d["date"] == today.isoformat())
        self.assertEqual(next(s for s in day["shifts"] if s["operator_id"] == self.anna.id)["absence"], "sick")

    def test_summary_and_allowance_need_the_team_permission(self):
        url = f"/api/staff/{self.anna.id}/hr-summary"
        self.assertEqual(self.client.get(url, **self.reception).status_code, 403)
        self.assertEqual(
            put_json(self.client, f"/api/staff/{self.anna.id}/leave-allowance/2026", {"vacation_days": "26"}, **self.reception).status_code,
            403,
        )
        res = self.client.get(url, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["year"], timezone.localdate().year)

    def test_allowance_round_trip(self):
        res = put_json(
            self.client, f"/api/staff/{self.anna.id}/leave-allowance/2026",
            {"vacation_days": "26", "permit_hours": "72.5"}, **self.owner,
        )
        self.assertEqual(res.status_code, 200, res.content)
        out = self.client.get(f"/api/staff/{self.anna.id}/hr-summary", {"year": 2027}, **self.owner).json()
        self.assertEqual(out["allowance"], {"year": 2026, "inherited": True, "vacation_days": "26.0", "permit_hours": "72.5"})
        self.assertEqual(out["vacation"]["residual_days"], "26.0")
        # una seconda scrittura sullo stesso anno lo sostituisce
        put_json(self.client, f"/api/staff/{self.anna.id}/leave-allowance/2026", {"vacation_days": None, "permit_hours": "10"}, **self.owner)
        row = LeaveAllowance.objects.get(operator=self.anna, year=2026)
        self.assertEqual((row.vacation_days, row.permit_hours), (None, Decimal("10.0")))
        self.assertEqual(LeaveAllowance.objects.count(), 1)

    def test_allowance_limits(self):
        url = f"/api/staff/{self.anna.id}/leave-allowance/2026"
        self.assertEqual(put_json(self.client, url, {"vacation_days": "-1"}, **self.owner).status_code, 422)
        self.assertEqual(put_json(self.client, url, {"vacation_days": "400"}, **self.owner).status_code, 422)
        self.assertEqual(
            put_json(self.client, f"/api/staff/{self.anna.id}/leave-allowance/1900", {"vacation_days": "1"}, **self.owner).status_code,
            400,
        )


class ShiftsOfThatTimeTests(_StaffSetup):
    """Le assenze già passate si contano col turno di allora (`Absence.past_shifts`).

    07-04 della revisione del 22/12/2026: Lia lavorava dal lunedì al sabato e a marzo
    ha fatto due settimane di ferie, dodici giorni. A settembre passa a part-time,
    lunedì–mercoledì: le ferie di marzo diventavano sei giorni e il residuo saliva
    da 14 a 20 senza che nessuno avesse toccato le assenze.
    """

    MONDAY_TO_SATURDAY = [{"weekday": d, "start_min": 540, "end_min": 1020} for d in range(6)]
    PART_TIME = MONDAY_TO_SATURDAY[:3]

    def setUp(self):
        super().setUp()
        self.owner = self._member("titolare@theparlour.it", owner=True)
        self.url = f"/api/staff/{self.anna.id}"
        # l'anno scorso: passato in qualunque giorno girino i test
        self.year = timezone.localdate().year - 1
        march = dt.date(self.year, 3, 1)
        self.monday = march + dt.timedelta(days=-march.weekday() % 7)
        self.shifts(self.MONDAY_TO_SATURDAY)
        LeaveAllowance.objects.create(
            operator=self.anna, year=self.year, vacation_days=Decimal("26"), permit_hours=Decimal("72")
        )
        self.holiday = self.absence(self.monday, 14)

    def absence(self, start, days, type_="vacation"):
        return Absence.objects.create(
            operator=self.anna, date_from=start, date_to=start + dt.timedelta(days=days - 1), type=type_
        )

    def shifts(self, rows):
        res = put_json(self.client, f"{self.url}/shifts", {"shifts": rows}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)

    def settings(self, **body):
        res = put_json(self.client, "/api/core/settings", body, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)

    def summary(self, year=None):
        res = self.client.get(f"{self.url}/hr-summary", {"year": year or self.year}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def vacation(self, year=None):
        out = self.summary(year)["vacation"]
        return Decimal(out["used_days"]), Decimal(out["residual_days"])

    def test_going_part_time_leaves_the_past_holidays_alone(self):
        self.assertEqual(self.vacation(), (12, 14))
        coming = dt.date(timezone.localdate().year + 1, 3, 1)
        self.absence(coming + dt.timedelta(days=-coming.weekday() % 7), 14)
        permit = self.absence(self.monday + dt.timedelta(days=17), 1, "permit")  # un giovedì
        self.shifts(self.PART_TIME)
        self.assertEqual(self.vacation(), (12, 14))
        # le otto ore del permesso di giornata intera, in un giorno che ora è libero
        self.assertEqual(self.summary()["permits"]["used_hours"], "8.00")
        self.assertEqual(self.vacation(coming.year)[0], 6, "quelle da fare seguono il turno nuovo")
        rows = {row["id"]: row for row in self.summary()["history"]}
        self.assertEqual((rows[self.holiday.id]["work_days"], rows[self.holiday.id]["hours"]), (12, "96.00"))
        self.assertEqual(rows[self.holiday.id]["with_shifts_now"], {"work_days": 6, "hours": "48.00"})
        self.assertEqual(rows[permit.id]["with_shifts_now"], {"work_days": 0, "hours": "0.00"})
        # un secondo cambio non riscrive il passato, nemmeno togliendo tutti i turni
        self.shifts([])
        self.assertEqual(self.vacation(), (12, 14))

    def test_nothing_changed_nothing_to_say(self):
        self.shifts(self.MONDAY_TO_SATURDAY)
        self.assertEqual([row["with_shifts_now"] for row in self.summary()["history"]], [None])

    def test_new_opening_hours_leave_them_alone_too(self):
        week = {str(d): [["09:00", "19:00"]] for d in range(6)}
        self.settings(opening_hours_week=week)
        self.assertEqual(self.vacation()[0], 12)
        del week["0"]  # da adesso il lunedì è chiuso
        self.settings(opening_hours_week=week)
        self.assertEqual(self.vacation()[0], 12)

    def test_new_hours_of_her_location_leave_them_alone_too(self):
        from apps.core.models import Location

        sea = Location.objects.create(salon=self.salon, name="Mare")
        Operator.objects.filter(pk=self.anna.pk).update(location=sea)
        week = {str(d): [["09:00", "19:00"]] for d in range(1, 6)}
        res = put_json(
            self.client, f"/api/core/locations/{sea.id}", {"name": "Mare", "opening_hours_week": week}, **self.owner
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.vacation()[0], 12)

    def test_a_longer_cycle_leaves_them_alone(self):
        self.assertEqual(put_json(self.client, self.url, {"cycle_weeks": 2}, **self.owner).status_code, 200)
        self.assertEqual(self.vacation()[0], 12)

    def test_the_first_shifts_count_the_past_too(self):
        """Il salone segna le ferie da gennaio e imposta i turni dopo: prima non si sapeva, adesso sì."""
        Absence.objects.filter(pk=self.holiday.pk).update(past_shifts=None)
        WeeklyShift.objects.filter(operator=self.anna).delete()
        self.assertEqual(self.vacation()[0], 14)
        self.shifts(self.PART_TIME)
        self.assertEqual(self.vacation()[0], 6)

    def test_wrong_shifts_can_be_counted_again(self):
        self.shifts(self.PART_TIME)
        url = f"{self.url}/absences/{self.holiday.id}/recount"
        reception = self._member("reception@theparlour.it", scopes=["agenda", "clients"])
        self.assertEqual(post_json(self.client, url, {}, **reception).status_code, 403)
        self.assertEqual(self.vacation()[0], 12)
        self.assertEqual(post_json(self.client, url, {}, **self.owner).status_code, 200)
        self.assertEqual(self.vacation(), (6, 20))
        self.assertEqual([row["with_shifts_now"] for row in self.summary()["history"]], [None])
        # e da qui in poi il passato è questo
        self.shifts(self.MONDAY_TO_SATURDAY)
        self.assertEqual(self.vacation()[0], 6)

    def test_a_past_day_changed_by_hand_counts_as_written(self):
        self.shifts(self.PART_TIME)
        friday = self.monday + dt.timedelta(days=4)
        res = put_json(self.client, f"{self.url}/days/{friday}", {"windows": []}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.vacation()[0], 11)

    def test_a_corrected_start_of_the_job_counts(self):
        """Era in team dal 1° aprile per sbaglio: corretto l'arrivo, le ferie di marzo tornano."""
        april = f"{self.year}-04-01"
        self.assertEqual(put_json(self.client, self.url, {"employed_from": april}, **self.owner).status_code, 200)
        self.assertEqual(self.vacation()[0], 0)
        self.shifts(self.PART_TIME)
        self.assertEqual(put_json(self.client, self.url, {"employed_from": None}, **self.owner).status_code, 200)
        self.assertEqual(self.vacation()[0], 6)
