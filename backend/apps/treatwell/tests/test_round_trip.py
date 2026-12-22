"""L'agenda e Treatwell insieme: quello che si scrive là, con gli errori veri di mezzo, e quello che ne torna.

La coda (`outbound`), il driver e il Treatwell finto girano per davvero; nella
revisione del 22/12/2026 i difetti stavano nei passaggi dall'uno all'altro.
"""

import asyncio
import datetime as dt
from unittest import mock

from django.utils import timezone

from apps.agenda.models import Appointment
from apps.agenda.services.transitions import cancel_appointment
from apps.core.models import ActivityLog
from apps.treatwell import mapping, outbound
from apps.treatwell.models import TreatwellAppointment, TreatwellConnection, TreatwellOp
from common.testing import aware

from .base import GIULIA_TW, MARTA_TW, PluginTestBase

TIMEOUT = {"error": "Il plugin non ha risposto in tempo", "code": "TIMEOUT"}
NO_LOGIN = {"error": "Serve il login al gestionale", "code": "NOT_LOGGED_IN"}


class WritingTests(PluginTestBase):
    def test_a_visit_is_written_once_and_its_echo_changes_nothing(self):
        appt = self.book_here()
        self.work()
        self.echo()
        self.work()
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", GIULIA_TW, 5001)])
        self.assertEqual((self.visits(), self.ops()), ([appt], [("book", "done")]))

    def test_an_interrupted_booking_is_not_written_again(self):
        """06-05: la conferma passava, la rilettura no, e ogni tentativo prenotava di nuovo."""
        self.book_here()
        self.tw.fail("PUT", r"/book\.json$", response=TIMEOUT, done=True)
        self.tw.fail("GET", r"/appointments/\d+\.json$", response=TIMEOUT)
        self.work()
        self.echo()
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", GIULIA_TW, 5001)])
        self.assertEqual((len(self.visits()), self.ops()), (1, [("book", "done")]))

    def test_an_attempt_that_may_have_written_is_cancelled_with_the_visit(self):
        appt = self.book_here()
        self.tw.fail("PUT", r"/book\.json$", response=TIMEOUT, done=True)
        self.tw.fail("GET", r"/appointments/\d+\.json$", response=TIMEOUT)
        self.work(turns=1)
        self.assertEqual(len(self.tw.booked()), 1)
        with self.captureOnCommitCallbacks(execute=True):
            cancel_appointment(appt, reason="disdetta", by_client=True)
        self.work()
        self.assertEqual(self.tw.booked(), [])

    def test_two_services_moved_to_another_day_stay_one_visit(self):
        """06-02: diventavano una visita annullata e due nuove, senza caparra né note."""
        appt = self.book_here(items=[(self.man60, 60, 0), (self.man60, 75, 0, self.marta)])
        self.work()
        self.echo()
        other = self.day + dt.timedelta(days=1)
        self.change(appt, start=aware(other, 10))
        self.tw.fail("PUT", r"/appointments/\d+\.json$")  # si ferma dopo aver cambiato giorno
        self.work()
        self.echo()
        self.work()
        self.assertEqual(
            self.tw.booked(), [(other.isoformat(), "10:00", GIULIA_TW, 5001), (other.isoformat(), "11:00", MARTA_TW, 5001)]
        )
        [visit] = self.visits()
        self.assertEqual((visit.pk, visit.status, visit.start), (appt.pk, "confirmed", aware(other, 10)))
        self.assertEqual(self.ops(status="failed"), [])

    def test_a_new_customer_with_two_visits_is_created_once_there(self):
        self.book_here(10, client=self.bea)
        self.book_here(15, client=self.bea)
        self.work()
        self.assertEqual([c["full_name"] for c in self.tw.customers.values()], ["Anna R", "Bea S"])
        self.assertEqual(len({b[3] for b in self.tw.booked()}), 1)

    def test_the_customer_of_the_mother_is_not_taken_by_the_daughter(self):
        """La figlia prenota col numero della madre: là la scheda è quella della madre, qui resta sua."""
        from apps.clients.models import Client

        mapping.link(self.salon, mapping.CUSTOMER, 5001, self.anna)
        sofia = Client.objects.create(salon=self.salon, first_name="Sofia", last_name="R", contact_client=self.anna)
        self.tw.fail("POST", r"/customers\.json$", response={"status": 422, "data": {"errors": "phone taken"}})
        self.book_here(client=sofia)
        self.work()
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", GIULIA_TW, 5001)])
        self.assertEqual(mapping.local_for(self.salon, mapping.CUSTOMER, 5001), self.anna)


class DurationTests(PluginTestBase):
    """06-07: il plugin riscriveva la durata decisa dal salone."""

    def durations(self, appt):
        return list(appt.items.order_by("order").values_list("duration_min", "soak_min"))

    def test_a_longer_manicure_stays_long(self):
        appt = self.book_here()
        self.work()
        with self.captureOnCommitCallbacks(execute=True):
            appt.items.update(duration_min=90)
            appt.save()
        self.work()
        self.echo()
        self.assertEqual(self.durations(appt), [(90, 0)])
        self.assertEqual(self.ops(), [("book", "done")])

    def test_the_reception_knows_that_treatwell_still_sells_the_extra_time(self):
        self.book_here(items=[(self.man60, 90, 0)])
        self.work()
        op = TreatwellOp.objects.get()
        self.assertIn("Manicure dura 60 minuti invece di 90", op.conflict)
        self.assertTrue(ActivityLog.objects.filter(type="treatwell.conflict").exists())

    def test_an_add_on_without_minutes_stays_without_minutes(self):
        appt = self.book_here(items=[(self.man60, 60, 0), (self.cut30, 0, 0)])
        self.work()
        self.assertEqual(self.durations(appt), [(60, 0), (0, 0)])

    def test_a_soak_is_not_a_move_at_every_turn(self):
        appt = self.book_here(items=[(self.man60, 30, 60)])
        self.work(turns=12)
        self.assertEqual(self.durations(appt), [(30, 60)])
        self.assertEqual(self.ops(), [("book", "done")])

    def test_the_time_of_each_operator_is_still_the_one_of_treatwell(self):
        # Marta ci mette 75 minuti, Giulia 60 come da listino.
        appt = self.book_here(op=self.marta)
        self.work()
        self.assertEqual(self.durations(appt), [(75, 0)])
        with self.captureOnCommitCallbacks(execute=True):
            item = appt.items.get()
            item.operator = self.giulia
            item.save()
            appt.operator = self.giulia
            appt.save()
        self.work()
        self.assertEqual(self.durations(appt), [(60, 0)])
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", GIULIA_TW, 5001)])

    def test_a_time_written_differently_there_is_not_asked_again(self):
        """Treatwell arrotonda l'orario a modo suo: si tiene, non lo si richiede a ogni giro."""
        appt = self.book_here()
        self.change(appt, start=aware(self.day, 10, 5))
        answer = self.tw._answer

        def rounded(method, path, query, body):
            if path.endswith("/book.json"):
                body = {**body, "appointment": {**body["appointment"], "time": f"{self.date}T10:15:00+01:00"}}
            return answer(method, path, query, body)

        with mock.patch.object(self.tw, "_answer", side_effect=rounded) as called:
            self.work(turns=12)
        self.assertTrue(called.called)
        self.assertEqual(self.ops(), [("book", "done")])


class UndoneTests(PluginTestBase):
    """06-09: «torna indietro» su una visita appena creata lasciava la prenotazione su Treatwell."""

    def delete(self, appt):
        with self.captureOnCommitCallbacks(execute=True):
            appt.delete()

    def test_a_visit_undone_before_the_plugin_sees_it_is_never_written(self):
        self.delete(self.book_here())
        self.assertEqual(self.ops(), [])
        self.work()
        self.assertEqual(self.tw.booked(), [])

    def test_with_writes_off_too(self):
        appt = self.book_here()
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(writes_enabled=False)
        from apps.treatwell import signals

        signals.forget_cache(self.salon.id)
        self.delete(appt)
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(writes_enabled=True)
        self.work()
        self.assertEqual((self.tw.booked(), self.ops()), ([], []))

    def test_a_visit_undone_while_it_is_being_written_is_cancelled_there(self):
        appt = self.book_here()
        [claimed] = outbound.claim(self.salon.id)
        self.delete(appt)
        self.execute(claimed)
        self.assertEqual(len(self.tw.booked()), 1)
        self.work()
        self.assertEqual(self.tw.booked(), [])
        self.assertEqual(self.ops(), [("book", "done"), ("cancel", "done")])

    def test_an_attempt_of_unknown_outcome_is_looked_for_and_cancelled(self):
        appt = self.book_here()
        self.tw.fail("PUT", r"/book\.json$", response=TIMEOUT, done=True)
        self.tw.fail("GET", r"/appointments/\d+\.json$", response=TIMEOUT)
        self.work(turns=1)
        self.delete(appt)
        self.work()
        self.assertEqual(self.tw.booked(), [])

    def test_moved_and_undone_while_it_is_being_moved(self):
        appt = self.book_here()
        self.work()
        self.change(appt, start=aware(self.day + dt.timedelta(days=1), 10))
        [claimed] = outbound.claim(self.salon.id)
        self.delete(appt)
        self.execute(claimed)
        self.work()
        self.assertEqual(self.tw.booked(), [])


class InterruptedQueueTests(PluginTestBase):
    """06-10, 06-11, 06-21, 06-27: la coda quando il plugin si ferma."""

    def silence(self, minutes=11):
        TreatwellOp.objects.filter(status="sent").update(sent_at=timezone.now() - dt.timedelta(minutes=minutes))

    def test_an_operation_without_an_outcome_starts_again(self):
        self.book_here()
        [claimed] = outbound.claim(self.salon.id)
        self.driver_runs_but_the_answer_is_lost(claimed)
        self.silence()
        self.work()
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", GIULIA_TW, 5001)])
        self.assertEqual(self.ops(), [("book", "done")])

    def driver_runs_but_the_answer_is_lost(self, claimed, *, ok=True):
        self.assertEqual(asyncio.run(self.driver.execute(claimed))["ok"], ok)

    def test_a_draft_left_by_a_restart_of_the_portal_is_not_a_conflict(self):
        self.book_here()
        self.tw.clock = timezone.now() - dt.timedelta(minutes=10)
        [claimed] = outbound.claim(self.salon.id)
        # Un deploy fra la bozza e la conferma: di quella bozza non resta traccia.
        self.tw.fail("PUT", r"/book\.json$", response=TIMEOUT)
        self.tw.fail("GET", r"/appointments/\d+\.json$", response=TIMEOUT)
        self.driver_runs_but_the_answer_is_lost(claimed, ok=False)
        self.silence()
        self.work()
        self.assertEqual([a["state"] for a in self.tw.appointments.values()], ["deleted", "booked"])
        self.assertEqual(TreatwellOp.objects.get().conflict, "")

    def test_a_visit_cancelled_in_the_meantime_is_cancelled_there(self):
        appt = self.book_here()
        [claimed] = outbound.claim(self.salon.id)
        self.driver_runs_but_the_answer_is_lost(claimed)
        with self.captureOnCommitCallbacks(execute=True):
            cancel_appointment(appt, reason="disdetta", by_client=True)
        self.silence()
        self.work()
        self.assertEqual(self.tw.booked(), [])

    def test_after_too_many_silences_the_reception_is_told(self):
        self.book_here()
        for _ in range(outbound.MAX_ATTEMPTS):
            outbound.claim(self.salon.id)
            self.silence()
        outbound.claim(self.salon.id)
        self.assertEqual(self.ops(), [("book", "failed")])
        self.assertTrue(ActivityLog.objects.filter(type="treatwell.failed").exists())

    def test_an_outcome_that_arrives_late_does_not_close_the_new_attempt(self):
        self.book_here()
        [first] = outbound.claim(self.salon.id)
        self.silence()
        [second] = outbound.claim(self.salon.id)
        self.assertNotEqual(first["claimed_at"], second["claimed_at"])
        late = {"op_id": first["id"], "claimed_at": first["claimed_at"], "ok": False, "error": "tardi", "retry": False}
        outbound.apply_result(self.conn, late)
        self.assertEqual(self.ops(), [("book", "sent")])
        self.execute(second)
        self.assertEqual(self.ops(), [("book", "done")])

    def test_nothing_leaves_with_writes_off_or_the_plugin_unlinked(self):
        self.book_here()
        for fields in ({"writes_enabled": False}, {"writes_enabled": True, "bridge_key_hash": None}):
            TreatwellConnection.objects.filter(pk=self.conn.pk).update(**fields)
            self.conn.refresh_from_db()
            self.assertEqual(outbound.claim(self.salon.id), [])
            self.assertEqual(outbound.claim(self.salon.id, conn=self.conn), [])

    def test_a_night_without_login_is_not_a_failure(self):
        self.book_here()
        self.tw.fail("GET", r".", times=1000, response=NO_LOGIN)
        self.tw.fail("POST", r".", times=1000, response=NO_LOGIN)
        self.work(turns=20)
        self.assertEqual(self.ops(), [("book", "pending")])
        self.tw.failures.clear()
        self.work()
        self.assertEqual(self.ops(), [("book", "done")])

    def test_a_visit_already_gone_by_is_not_written(self):
        appt = self.book_here()
        TreatwellOp.objects.update(payload={**TreatwellOp.objects.get().payload, "items": [
            {**TreatwellOp.objects.get().payload["items"][0], "date": (timezone.localdate() - dt.timedelta(days=2)).isoformat()}
        ]})
        self.assertEqual(outbound.claim(self.salon.id), [])
        self.assertEqual(self.ops(appointment=appt), [])

    def test_a_failure_gives_way_to_a_real_change(self):
        """Quella non riuscita resta finché serve: superata, sparisce dal pannello."""
        appt = self.book_here()
        self.tw.fail("POST", r"/appointments\.json$", response={"status": 422, "data": {"errors": "no"}})
        self.work(turns=1)
        self.assertEqual(self.ops(), [("book", "failed")])
        self.change(appt, start=aware(self.day, 12))
        self.work()
        self.assertEqual(self.ops(), [("book", "done")])
        self.assertEqual(self.tw.booked(), [(self.date, "12:00", GIULIA_TW, 5001)])


class DecidedHereTests(PluginTestBase):
    """06-15, 06-19, 06-22: che cosa va detto a Treatwell, e che cosa no."""

    def from_treatwell(self, **fields):
        tw_id = self.tw.add(day=self.day, time="10:00", **fields)
        self.echo()
        return tw_id, Appointment.objects.get(treatwell_links__treatwell_id=tw_id)

    def test_cancelled_here_by_mistake_and_put_back_is_booked_again_there(self):
        tw_id, appt = self.from_treatwell()
        with self.captureOnCommitCallbacks(execute=True):
            cancel_appointment(appt, reason="per sbaglio")
        self.work()
        self.echo()
        self.assertEqual(self.tw.booked(), [])
        self.change(appt, status=Appointment.Status.CONFIRMED)
        self.work()
        self.echo()
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", GIULIA_TW, 5001)])
        self.assertEqual(self.visits(), [appt])

    def test_cancelled_there_stays_up_to_treatwell(self):
        tw_id, appt = self.from_treatwell()
        TreatwellAppointment.objects.filter(treatwell_id=tw_id).update(remote_state="canceled")
        self.change(appt, note="richiamare")
        self.assertEqual(self.ops(), [])

    def test_a_no_show_is_not_a_cancellation_there(self):
        tw_id, appt = self.from_treatwell()
        self.change(appt, status=Appointment.Status.NO_SHOW)
        self.work()
        self.assertEqual(self.tw.appointments[tw_id]["state"], "booked")
        self.assertEqual(self.ops(), [])

    def test_two_services_there_for_one_here_are_the_same_service(self):
        """06-08: ogni prenotazione sul secondo veniva riscritta sul primo, appena arrivava."""
        mapping.link(self.salon, mapping.SERVICE, 681999, self.man60)
        self.tw.smt.append({"id": 9, "staff_member_id": GIULIA_TW, "venue_treatment_id": 681999, "duration": 3600, "price": 30})
        tw_id, appt = self.from_treatwell(smt=9)
        self.change(appt, note="ciao")
        self.assertEqual(self.ops(), [])
        self.change(appt, start=aware(self.day, 11))
        self.assertEqual(TreatwellOp.objects.get().payload["items"][0]["service_id"], 681999)

    def test_a_service_dropped_there_is_not_put_back_by_itself(self):
        appt = self.book_here(items=[(self.man60, 60, 0), (self.cut30, 30, 0)])
        self.work()
        second = TreatwellAppointment.objects.get(item_order=1)
        TreatwellAppointment.objects.filter(pk=second.pk).update(remote_state="canceled")
        self.change(appt, note="da controllare")
        self.assertEqual(self.ops(), [("book", "done")])
        # Se la reception sposta la visita, là va la visita com'è.
        self.change(appt, start=aware(self.day, 15))
        self.assertEqual(self.ops(status="pending"), [("move", "pending")])

    def test_what_is_missing_there_is_found(self):
        """06-22: accese le scritture, le visite già prese qui non andavano mai là."""
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(writes_enabled=False)
        from apps.treatwell import signals

        signals.forget_cache(self.salon.id)
        missing = self.book_here(12)
        self.book(self.bea, self.giulia, timezone.now() - dt.timedelta(days=3), [(self.man60, 60, 0)])
        cancelled = self.book_here(14)
        self.change(cancelled, status=Appointment.Status.CANCELLED)
        self.from_treatwell()
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(writes_enabled=True)
        self.conn.refresh_from_db()
        self.assertEqual(outbound.unwritten(self.conn), [missing.id])

    def test_the_periodic_check_looks_only_after_the_switch(self):
        """Durante la prova si annullano visite per finta: su Treatwell sono clienti vere."""
        tw_id, appt = self.from_treatwell()
        long_ago = timezone.now() - dt.timedelta(days=1)
        self.assertEqual(outbound.touched_since(self.conn, long_ago), [])  # non si sa da quando
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(writes_since=timezone.now() + dt.timedelta(seconds=1))
        self.conn.refresh_from_db()
        self.assertEqual(outbound.touched_since(self.conn, long_ago), [])
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(writes_since=long_ago)
        self.conn.refresh_from_db()
        self.assertEqual(outbound.touched_since(self.conn, long_ago - dt.timedelta(days=5)), [appt.id])


class RetryApiTests(PluginTestBase):
    def test_retrying_with_writes_off_says_so(self):
        self.book_here()
        TreatwellOp.objects.update(status="failed")
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(writes_enabled=False)
        owner = self.staff_auth(scopes=("integrations",), email="titolare@caccia22.it")
        op = TreatwellOp.objects.get()
        res = self.client.post(f"/api/treatwell/ops/{op.id}/retry", **owner)
        self.assertEqual(res.status_code, 409)
        self.assertIn("spente", res.json()["detail"])
        self.assertEqual(self.ops(), [("book", "failed")])

    def test_a_retry_remembers_what_the_failed_one_may_have_written(self):
        appt = self.book_here()
        self.tw.fail("PUT", r"/book\.json$", response=TIMEOUT, done=True)
        self.tw.fail("GET", r"/appointments/\d+\.json$", times=1, response=TIMEOUT)
        self.work(turns=1)
        TreatwellOp.objects.update(status="failed")
        owner = self.staff_auth(scopes=("integrations",), email="titolare@caccia22.it")
        with self.captureOnCommitCallbacks(execute=True):
            res = self.client.post(f"/api/treatwell/ops/{TreatwellOp.objects.get().id}/retry", **owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.work()
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", GIULIA_TW, 5001)])
        self.assertEqual(self.ops(appointment=appt), [("book", "done")])
