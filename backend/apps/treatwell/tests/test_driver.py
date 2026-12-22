"""Il driver: le chiamate a Treatwell, provate contro un Treatwell finto che si comporta come quello vero."""

import asyncio
import datetime as dt
import json

from django.test import SimpleTestCase
from django.utils import timezone

from apps.treatwell import schedule
from apps.treatwell.driver import Driver, lost_draft, normalize_appointment, with_offset

from .fake_treatwell import GIULIA, MANICURE, MARTA, TAGLIO, FakeTreatwell


def run(coro):
    return asyncio.run(coro)


class DriverTestBase(SimpleTestCase):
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


class DriverTests(DriverTestBase):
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


class InterruptedWritesTests(DriverTestBase):
    """Un errore a metà non lascia doppioni né disdette perse (06-02, 06-05 e 06-06 della revisione del 22/12/2026)."""

    ANNA = {"treatwell_id": 5001, "full_name": "Anna R", "phone": "+393330000001"}
    GET_ONE = r"/appointments/\d+\.json$"

    def move(self, ids, *items, customer=None, **extra):
        op = {"id": 2, "kind": "move", "treatwell_ids": ids, "items": list(items), "customer": customer or self.ANNA, "notes": "", **extra}
        return run(self.driver.execute(op))

    # ---- prenotare ----------------------------------------------------------

    def test_a_reading_error_after_the_confirmation_is_not_a_failed_booking(self):
        self.tw.fail("GET", self.GET_ONE, times=5)
        res = self.book(customer=self.ANNA)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", GIULIA, 5001)])
        [written] = res["appointments"]
        self.assertEqual(
            (written["date"], written["time"], written["staff_id"], written["service_id"], written["duration_min"], written["state"]),
            (self.date, "10:00", GIULIA, MANICURE, 60, "booked"),
        )

    def test_a_confirmation_whose_answer_is_lost_is_found_and_kept(self):
        self.tw.fail("PUT", r"/book\.json$", response={"error": "Il plugin non ha risposto in tempo", "code": "TIMEOUT"}, done=True)
        res = self.book(customer=self.ANNA)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", GIULIA, 5001)])

    def test_the_next_attempt_keeps_the_booking_left_by_the_one_before(self):
        # La conferma passa, poi il plugin non risponde più a niente.
        self.tw.fail("PUT", r"/book\.json$", response={"error": "Plugin scollegato", "code": "DISCONNECTED"}, done=True)
        self.tw.fail("GET", self.GET_ONE)
        first = self.book(customer=self.ANNA)
        self.assertFalse(first["ok"])
        self.assertTrue(first["retry"])
        again = self.book(customer=self.ANNA)
        self.assertTrue(again["ok"], again)
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", GIULIA, 5001)])

    def test_a_booking_of_another_visit_is_not_taken(self):
        mine = self.tw.add(day=self.day, time="10:00")
        op = {"id": 1, "kind": "book", "items": [self.item()], "customer": self.ANNA, "notes": "", "linked_ids": [mine]}
        res = run(self.driver.execute(op))
        self.assertTrue(res["ok"], res)
        self.assertNotEqual(res["appointments"][0]["id"], mine)

    def test_a_visit_already_on_both_sides_is_linked_not_booked_again(self):
        there = self.tw.add(day=self.day, time="10:00")
        res = self.book(customer={"full_name": "Anna R", "phone": "333 0000001"})
        self.assertEqual(res["appointments"][0]["id"], there)
        self.assertFalse([p for m, p in self.tw.calls if m in ("POST", "PUT")])

    def test_the_customer_created_by_a_failed_attempt_is_said_in_the_result(self):
        self.tw.fail("POST", r"/appointments\.json$")
        res = self.book()
        self.assertFalse(res["ok"])
        self.assertEqual(self.tw.customers[res["customer_id"]]["full_name"], "Carla Neri")

    def test_a_number_already_known_there_books_for_that_customer(self):
        res = self.book(customer={"full_name": "Anna Rossi", "phone": "333 0000001"})
        self.assertTrue(res["ok"], res)
        self.assertEqual((self.tw.booked(), res["customer_id"]), ([(self.date, "10:00", GIULIA, 5001)], 5001))
        self.assertEqual(list(self.tw.customers), [5001])

    def test_a_customer_born_there_after_the_reading_is_found_when_the_card_is_refused(self):
        self.book(customer={"full_name": "Dora Blu", "phone": "+393339998877"})  # legge la rubrica
        self.tw.customers[5002] = {"id": 5002, "full_name": "Elsa V", "phone": "+393331112233"}
        self.tw.fail("POST", r"/customers\.json$", response={"status": 422, "data": {"errors": "phone taken"}})
        res = self.book(self.item(time="12:00"), customer={"full_name": "Elsa Verdi", "phone": "333 1112233"})
        self.assertEqual((res["ok"], res["customer_id"]), (True, 5002), res)
        readings = [p for m, p in self.tw.calls if (m, p.rsplit("/", 1)[-1]) == ("GET", "customers.json")]
        self.assertEqual(len(readings), 2)

    def test_a_directory_that_cannot_be_read_does_not_stop_the_booking(self):
        self.tw.fail("GET", r"/customers\.json$")
        res = self.book()
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.tw.customers[res["customer_id"]]["full_name"], "Carla Neri")

    def test_a_draft_that_could_not_be_removed_is_removed_by_the_next_attempt(self):
        self.tw.fail("PUT", r"/book\.json$")
        self.tw.fail("DELETE", self.GET_ONE)
        res = self.book(customer=self.ANNA)
        self.assertFalse(res["ok"])
        [draft] = res["drafts"]
        self.assertEqual(self.tw.appointments[draft]["state"], "requested")
        op = {"id": 1, "kind": "book", "items": [self.item()], "customer": self.ANNA, "notes": "", "drafts": res["drafts"]}
        again = run(self.driver.execute(op))
        self.assertEqual((again["ok"], again["drafts"]), (True, []))
        self.assertEqual(self.tw.appointments[draft]["state"], "deleted")
        self.assertEqual(len(self.tw.booked()), 1)

    def test_a_draft_confirmed_after_all_is_the_booking(self):
        # La conferma non risponde e nemmeno la verifica: era passata lo stesso.
        self.tw.fail("PUT", r"/book\.json$", done=True)
        self.tw.fail("GET", self.GET_ONE)
        [draft] = self.book(customer=self.ANNA)["drafts"]
        # Nel frattempo la visita si è spostata alle 15: si sposta quella, non se ne scrive un'altra.
        op = {"id": 1, "kind": "book", "items": [self.item(time="15:00")], "customer": self.ANNA, "notes": "", "drafts": [draft]}
        res = run(self.driver.execute(op))
        self.assertEqual([a["id"] for a in res["appointments"]], [draft])
        self.assertEqual(self.tw.booked(), [(self.date, "15:00", GIULIA, 5001)])
        # Oppure si è annullata: si disdice.
        self.assertEqual(self.cancel(drafts=[draft])["cancelled"], [draft])
        self.assertEqual(self.tw.booked(), [])

    def test_a_draft_whose_answer_is_lost_is_not_a_conflict(self):
        # F5 sulla scheda di Treatwell mentre nasceva la bozza: esiste, ma l'id non è arrivato.
        self.tw.clock = timezone.now()
        self.tw.fail("POST", r"/appointments\.json$", response={"error": "La scheda si è ricaricata", "code": "NO_RESPONSE"}, done=True)
        first = self.book(customer=self.ANNA)
        [left] = self.tw.appointments
        self.assertEqual((first["ok"], len(first["drafts"])), (False, 1))
        op = {"id": 1, "kind": "book", "items": [self.item()], "customer": self.ANNA, "notes": "", "drafts": first["drafts"]}
        res = run(self.driver.execute(json.loads(json.dumps(op))))
        self.assertEqual((res["ok"], res["conflict"], res["drafts"]), (True, "", []))
        self.assertEqual(self.tw.appointments[left]["state"], "deleted")
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", GIULIA, 5001)])

    def test_what_the_reception_does_on_that_time_stays(self):
        now = timezone.now()
        self.tw.clock = now
        hers = [self.tw.click(day=self.day, time="12:00"), self.tw.click(day=self.day, staff=MARTA)]
        # Una prenotazione sullo stesso orario, e una bozza che la reception sta compilando adesso.
        taken = self.tw.add(day=self.day, customer=self.tw.add_customer("Elsa V", "+393331112233"))
        self.tw.clock = now + dt.timedelta(minutes=10)
        hers.append(self.tw.click(day=self.day))
        op = {"id": 1, "kind": "book", "items": [self.item()], "customer": self.ANNA, "notes": "",
              "drafts": [lost_draft(self.item(), now, now)]}
        res = run(self.driver.execute(op))
        self.assertEqual([self.tw.appointments[i]["state"] for i in [*hers, taken]], ["requested"] * 3 + ["booked"])
        self.assertIn("non era libera", res["conflict"])

    def test_the_second_service_does_not_find_the_first_in_its_way(self):
        # Marta su Treatwell ci mette 75 minuti: la visita qui ne conta 60.
        res = self.book(self.item(staff=MARTA), self.item(time="11:00", staff=MARTA, service=TAGLIO, minutes=30, order=1), customer=self.ANNA)
        self.assertEqual((res["ok"], res["conflict"]), (True, ""))

    # ---- spostare ------------------------------------------------------------

    def two_services(self):
        return [self.tw.add(day=self.day, time="10:00"), self.tw.add(day=self.day, time="11:00", staff=MARTA, smt=2)]

    def test_two_services_moved_to_another_day_keep_together(self):
        ids = self.two_services()
        other = (self.day + dt.timedelta(days=1)).isoformat()
        res = self.move(ids, self.item(date=other), self.item(time="11:00", staff=MARTA, order=1, date=other))
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.tw.booked(), [(other, "10:00", GIULIA, 5001), (other, "11:00", MARTA, 5001)])
        self.assertEqual(sorted(res["cancelled"]), ids)
        self.assertEqual([(a["order"], a["time"], a["staff_id"]) for a in res["appointments"]], [(0, "10:00", GIULIA), (1, "11:00", MARTA)])
        moves = [p for m, p in self.tw.calls if p.endswith("/move_appointments.json")]
        self.assertEqual(len(moves), 1)

    def test_a_move_interrupted_halfway_goes_on_from_the_new_ids(self):
        ids = self.two_services()
        other = (self.day + dt.timedelta(days=1)).isoformat()
        items = [self.item(date=other), self.item(time="11:00", staff=MARTA, order=1, date=other)]
        self.tw.fail("PUT", self.GET_ONE)  # il giorno è cambiato, l'orario del secondo servizio non ancora
        first = self.move(ids, *items)
        self.assertFalse(first["ok"])
        self.assertEqual(sorted(first["replaced"]), ids)
        self.assertEqual({a["id"] for a in first["appointments"]}, set(first["replaced"].values()))
        again = self.move([first["replaced"][i] for i in ids], *items)
        self.assertTrue(again["ok"], again)
        self.assertEqual(self.tw.booked(), [(other, "10:00", GIULIA, 5001), (other, "11:00", MARTA, 5001)])

    def test_a_move_whose_answer_is_lost_is_not_booked_twice(self):
        tw_id = self.tw.add(day=self.day, time="10:00")
        other = (self.day + dt.timedelta(days=1)).isoformat()
        self.tw.fail("PUT", r"/move_appointments\.json$", response={"error": "Il plugin non ha risposto in tempo", "code": "TIMEOUT"}, done=True)
        item = self.item(time="12:00", date=other)
        first = self.move([tw_id], item)
        self.assertEqual((first["ok"], first["unsure"]), (False, True))
        again = self.move([tw_id], item)
        self.assertTrue(again["ok"], again)
        self.assertEqual(self.tw.booked(), [(other, "12:00", GIULIA, 5001)])
        self.assertEqual(again["cancelled"], [tw_id])

    def test_a_move_whose_answer_is_lost_and_then_cancelled_here_leaves_nothing_there(self):
        tw_id = self.tw.add(day=self.day, time="10:00")
        other = (self.day + dt.timedelta(days=1)).isoformat()
        self.tw.fail("PUT", r"/move_appointments\.json$", done=True)
        item = self.item(time="12:00", date=other)
        self.assertFalse(self.move([tw_id], item)["ok"])
        res = self.cancel(tw_id, tried=[{**item, "customer": self.ANNA, "moved": True}])
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.tw.booked(), [])

    def test_a_visit_already_paid_there_is_left_alone(self):
        tw_id = self.tw.add(day=self.day, time="10:00", state="checked_out")
        res = self.move([tw_id], self.item(time="12:00"))
        self.assertEqual((res["ok"], [a["id"] for a in res["appointments"]]), (True, [tw_id]))
        self.assertFalse([p for m, p in self.tw.calls if m != "GET"])

    def test_a_service_that_cannot_be_booked_there_does_not_lose_the_booking(self):
        tw_id = self.tw.add(day=self.day, time="10:00")
        self.tw.add(day=self.day, time="16:00", staff=MARTA, smt=2)
        other = (self.day + dt.timedelta(days=1)).isoformat()
        res = self.move([tw_id], self.item(date=other, service=999))
        self.assertEqual((res["ok"], res["retry"]), (False, False))
        self.assertEqual(self.tw.appointments[tw_id]["state"], "booked")

    def test_a_rebooking_that_fails_is_tried_again(self):
        # Quel giorno la cliente ha un'altra visita: si disdice e si riprenota, e la
        # nuova prenotazione non riesce al primo colpo.
        tw_id = self.tw.add(day=self.day, time="10:00")
        self.tw.add(day=self.day, time="16:00", staff=MARTA, smt=2)
        other = (self.day + dt.timedelta(days=1)).isoformat()
        self.tw.fail("POST", r"/appointments\.json$")
        item = self.item(time="12:00", date=other)
        first = self.move([tw_id], item)
        self.assertEqual((first["ok"], first["retry"]), (False, True))
        again = self.move([tw_id], item)
        self.assertTrue(again["ok"], again)
        self.assertEqual(self.tw.booked(), [(self.date, "16:00", MARTA, 5001), (other, "12:00", GIULIA, 5001)])

    def test_a_service_added_keeps_the_booking_that_is_there(self):
        tw_id = self.tw.add(day=self.day, time="10:00")
        res = self.move([tw_id], self.item(), self.item(time="11:00", service=TAGLIO, minutes=30, order=1))
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.tw.appointments[tw_id]["state"], "booked")
        self.assertEqual(res["cancelled"], [])
        self.assertEqual([a["time"] for a in res["appointments"]], ["10:00", "11:00"])

    def test_a_service_removed_cancels_only_that_one(self):
        first, second = self.two_services()
        res = self.move([first, second], self.item(staff=MARTA))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["cancelled"], [first])
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", MARTA, 5001)])

    def test_nothing_is_written_when_treatwell_is_already_right(self):
        tw_id = self.tw.add(day=self.day, time="10:00")
        self.assertTrue(self.move([tw_id], self.item())["ok"])
        self.assertFalse([p for m, p in self.tw.calls if m != "GET"])

    # ---- disdire --------------------------------------------------------------

    def cancel(self, *ids, **extra):
        return run(self.driver.execute({"id": 5, "kind": "cancel", "treatwell_ids": list(ids), **extra}))

    def test_a_cancellation_that_did_not_arrive_is_not_done(self):
        tw_id = self.tw.add(day=self.day)
        for answer in (
            {"error": "Serve il login al gestionale", "code": "NOT_LOGGED_IN"},
            {"status": 500, "data": {"errors": "boom"}},
            {"error": "Il plugin non ha risposto in tempo", "code": "TIMEOUT"},
        ):
            self.tw.fail("GET", self.GET_ONE, response=answer)
            res = self.cancel(tw_id)
            self.assertEqual((res["ok"], res["retry"], res["cancelled"]), (False, True, []), answer)
        self.assertEqual(self.tw.appointments[tw_id]["state"], "booked")
        self.assertTrue(self.cancel(tw_id)["ok"])
        self.assertEqual(self.tw.appointments[tw_id]["state"], "canceled")

    def test_an_appointment_that_is_gone_is_already_cancelled(self):
        res = self.cancel(123456)
        self.assertEqual((res["ok"], res["cancelled"]), (True, [123456]))

    def test_what_an_interrupted_attempt_left_there_is_cancelled(self):
        ours = self.book(customer=self.ANNA)["appointments"][0]["id"]
        tried = [{**self.item(), "customer": self.ANNA}]
        res = self.cancel(tried=tried)
        self.assertEqual((res["ok"], res["cancelled"]), (True, [ours]))
        # Una prenotazione presa dalla reception allo stesso orario non è nostra: resta.
        hers = self.tw.add(day=self.day, time="10:00")
        self.assertEqual(self.cancel(tried=tried)["cancelled"], [])
        self.assertEqual(self.tw.appointments[hers]["state"], "booked")

    def test_an_attempt_at_the_old_time_is_moved_not_added(self):
        # Prenotata alle 10 senza saperne l'esito, poi spostata qui alle 15.
        self.book(customer=self.ANNA)
        op = {"id": 1, "kind": "book", "items": [self.item(time="15:00")], "customer": self.ANNA, "notes": "",
              "tried": [{**self.item(), "customer": self.ANNA}]}
        self.assertTrue(run(self.driver.execute(op))["ok"])
        self.assertEqual(self.tw.booked(), [(self.date, "15:00", GIULIA, 5001)])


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
