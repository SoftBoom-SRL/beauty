"""Il driver: le chiamate a Treatwell, provate contro un Treatwell finto che si comporta come quello vero."""

import asyncio
import datetime as dt

from django.test import SimpleTestCase
from django.utils import timezone

from apps.treatwell import schedule
from apps.treatwell.driver import Driver, normalize_appointment, with_offset

from .fake_treatwell import GIULIA, MANICURE, MARTA, FakeTreatwell


def run(coro):
    return asyncio.run(coro)


class DriverTests(SimpleTestCase):
    def setUp(self):
        self.tw = FakeTreatwell()
        self.driver = Driver(self.tw.call, self.tw.venue)
        run(self.driver.load_reference())
        self.day = timezone.localdate() + dt.timedelta(days=7)
        self.date = self.day.isoformat()

    def item(self, time="10:00", staff=GIULIA, service=MANICURE, minutes=60, order=0, date=None):
        return {"order": order, "staff_id": staff, "service_id": service, "date": date or self.date, "time": time, "duration_min": minutes}

    def book(self, *items, customer=None):
        op = {"id": 1, "kind": "book", "items": list(items) or [self.item()], "customer": customer or {"full_name": "Carla Neri", "phone": "+393451112233"}, "notes": "al telefono"}
        return run(self.driver.execute(op))

    def test_booking_follows_the_three_steps_and_creates_the_customer(self):
        res = self.book()
        self.assertTrue(res["ok"], res)
        [written] = res["appointments"]
        appt = self.tw.appointments[written["id"]]
        self.assertEqual((appt["state"], appt["staff_member_id"], appt["time_timepart"]), ("booked", GIULIA, "10:00:00"))
        self.assertIn("Prenotato da YouRang", appt["notes"])
        self.assertEqual(written["order"], 0)
        self.assertEqual(self.tw.customers[appt["customer_id"]]["full_name"], "Carla Neri")
        posts = [p for m, p in self.tw.calls if m == "POST"]
        self.assertEqual(len(posts), 2)  # cliente nuova + bozza
        self.assertEqual(res["conflict"], "")

    def test_a_known_customer_is_not_created_again(self):
        res = self.book(customer={"treatwell_id": 5001, "full_name": "Anna R"})
        self.assertEqual(self.tw.appointments[res["appointments"][0]["id"]]["customer_id"], 5001)
        self.assertNotIn(("POST", f"/venues/{self.tw.venue}/customers.json"), self.tw.calls)

    def test_an_overlap_is_written_anyway_and_reported(self):
        self.tw.add(day=self.day, time="10:30")
        res = self.book()
        self.assertTrue(res["ok"])
        self.assertIn("non era libera", res["conflict"])

    def test_a_failed_confirmation_removes_the_draft(self):
        self.tw.fail_on = ("PUT", r"/book\.json$")
        res = self.book()
        self.assertFalse(res["ok"])
        self.assertTrue(res["retry"])
        self.assertEqual({a["state"] for a in self.tw.appointments.values()}, {"deleted"})

    def test_a_multi_service_visit_is_all_or_nothing(self):
        self.tw.fail_on = ("PUT", r"/book\.json$")
        calls = 0
        original = self.tw.call

        async def second_fails(method, path, query=None, body=None):
            nonlocal calls
            if method == "PUT" and path.endswith("/book.json"):
                calls += 1
                self.tw.fail_on = None if calls == 1 else ("PUT", r"/book\.json$")
            return await original(method, path, query=query, body=body)

        self.driver.call = second_fails
        res = self.book(self.item(), self.item(time="11:00", staff=MARTA, order=1))
        self.assertFalse(res["ok"])
        self.assertFalse([a for a in self.tw.appointments.values() if a["state"] == "booked"])

    def test_move_on_the_same_day_changes_time_and_staff(self):
        tw_id = self.tw.add(day=self.day, time="10:00")
        op = {"id": 2, "kind": "move", "treatwell_ids": [tw_id], "items": [self.item(time="15:00", staff=MARTA, minutes=75)], "customer": {}}
        res = run(self.driver.execute(op))
        self.assertTrue(res["ok"], res)
        a = self.tw.appointments[tw_id]
        self.assertEqual((a["time_timepart"], a["staff_member_id"]), ("15:00:00", MARTA))
        self.assertEqual(res["cancelled"], [])
        # Il PUT dello spostamento è in ora locale senza fuso, come nel gestionale.
        self.assertEqual(res["appointments"][0]["time"], "15:00")

    def test_move_to_another_day_gets_a_new_id(self):
        tw_id = self.tw.add(day=self.day, time="10:00")
        other = (self.day + dt.timedelta(days=1)).isoformat()
        op = {"id": 3, "kind": "move", "treatwell_ids": [tw_id], "items": [self.item(time="12:00", date=other)], "customer": {}}
        res = run(self.driver.execute(op))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["cancelled"], [tw_id])
        new = self.tw.appointments[res["appointments"][0]["id"]]
        self.assertEqual((new["time_datepart"], new["time_timepart"], new["state"]), (other, "12:00:00", "booked"))
        self.assertIn(("PUT", f"/venues/{self.tw.venue}/customers/5001/move_appointments.json"), self.tw.calls)

    def test_move_to_another_day_keeps_the_customers_other_visits(self):
        tw_id = self.tw.add(day=self.day, time="10:00")
        kept = self.tw.add(day=self.day, time="16:00", staff=MARTA, smt=2)
        other = (self.day + dt.timedelta(days=1)).isoformat()
        op = {"id": 4, "kind": "move", "treatwell_ids": [tw_id], "items": [self.item(time="12:00", date=other)], "customer": {}}
        res = run(self.driver.execute(op))
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.tw.appointments[kept]["state"], "booked")
        self.assertEqual(self.tw.appointments[tw_id]["state"], "canceled")
        self.assertNotIn(("PUT", f"/venues/{self.tw.venue}/customers/5001/move_appointments.json"), self.tw.calls)

    def test_cancel(self):
        tw_id = self.tw.add(day=self.day)
        res = run(self.driver.execute({"id": 5, "kind": "cancel", "treatwell_ids": [tw_id]}))
        self.assertEqual((res["ok"], res["cancelled"]), (True, [tw_id]))
        self.assertEqual(self.tw.appointments[tw_id]["state"], "canceled")

    def test_a_service_the_staff_does_not_do_is_a_clear_error(self):
        res = self.book(self.item(service=999))
        self.assertFalse(res["ok"])
        self.assertIn("abbinamento", res["error"])
        self.assertFalse(res["retry"])

    def test_catalog_lists_staff_and_services_with_durations(self):
        cat = self.driver.catalog()
        self.assertEqual({s["name"] for s in cat["staff"]}, {"Giulia A", "Marta B"})
        manicure = next(s for s in cat["services"] if s["id"] == MANICURE)
        self.assertEqual((manicure["category"], sorted(r["duration_min"] for r in manicure["staff"])), ("Mani", [60, 75]))


class PureTests(SimpleTestCase):
    def test_rome_offset_follows_daylight_saving(self):
        self.assertEqual(with_offset("2026-12-22", "12:15"), "2026-12-22T12:15:00+01:00")
        self.assertEqual(with_offset("2027-07-01", "10:00"), "2027-07-01T10:00:00+02:00")

    def test_normalize(self):
        raw = {
            "id": 1, "state": "booked", "time_datepart": "2026-12-11", "time_timepart": "09:30:00", "staff_member_id": 7,
            "staff_member_treatment_id": 3, "customer_id": 9, "customer_full_name": "A", "customer_phone_number": "+39",
            "data": {"staff_member_treatment": {"total_duration": 2700, "venue_treatment_id": 55}}, "updated_at": "x",
        }
        self.assertEqual(normalize_appointment(raw)["duration_min"], 45)
        self.assertEqual(normalize_appointment({**raw, "data": None}, {"smt": {"3": {"venue_treatment_id": 55, "duration": 900}}})["service_id"], 55)

    def test_day_schedule_with_per_day_override_and_closure(self):
        day = dt.date(2026, 12, 22)  # martedì
        ref = {
            "venue": {"time_table": [{"day": 2, "start_time": "09:30", "end_time": "20:00"}]},
            "staff": {"7": {"id": 7, "time_table": [{"day": 2, "start_time": "09:30", "end_time": "18:00", "start_break": "13:00", "end_break": "13:15"}]}},
            "ctt": {}, "eo": {}, "vacancies": {},
        }
        self.assertEqual(schedule.day_schedule(ref, 7, day), {"start": 570, "end": 1080, "breaks": [(780, 795)]})
        ref["ctt"] = {"1": {"staff_member_id": 7, "date": "2026-12-22", "start_time": "13:30:00", "end_time": "19:30:00"}}
        self.assertEqual(schedule.day_schedule(ref, 7, day)["start"], 810)
        ref["eo"] = {"2": {"date": "2026-12-22", "start_time": None, "end_time": None}}
        self.assertIsNone(schedule.day_schedule(ref, 7, day))
