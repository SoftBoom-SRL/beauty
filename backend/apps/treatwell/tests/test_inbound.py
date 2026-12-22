"""Da Treatwell all'agenda: gli appuntamenti presi là occupano lo slot qui."""

import datetime as dt

from apps.agenda.models import Appointment
from apps.agenda.services.messages import confirmed_elsewhere
from apps.clients.models import Client
from apps.core.models import ActivityLog
from apps.treatwell import customers, inbound, mapping, outbound
from apps.treatwell.models import TreatwellAppointment, TreatwellConnection, TreatwellOp
from common.testing import aware

from .base import GIULIA_TW, MARTA_TW, TAGLIO_TW, PluginTestBase, TreatwellTestBase, tw_appointment


class InboundTests(TreatwellTestBase):
    def apply(self, *appointments, customers=None):
        return inbound.apply_changes(self.conn, list(appointments), customers or [])

    def test_a_treatwell_booking_becomes_a_visit_that_blocks_the_slot(self):
        report = self.apply(tw_appointment(9001, date=self.day, time="10:00", duration=60))
        self.assertEqual(report["created"], 1)
        appt = Appointment.objects.get(treatwell_links__treatwell_id=9001)
        self.assertEqual(appt.created_via, Appointment.CreatedVia.TREATWELL)
        self.assertTrue(Appointment.objects.filter(confirmed_elsewhere(), pk=appt.pk).exists())
        self.assertEqual(appt.start, aware(self.day, 10))
        self.assertEqual(appt.operator, self.giulia)
        item = appt.items.get()
        self.assertEqual((item.service, item.duration_min), (self.man60, 60))
        self.assertEqual(appt.client.phone, "+393451112233")
        # Lo slot è occupato per app e assistente vocale.
        starts = {s["start"][11:16] for s in self.slots([{"service_id": self.man60.id, "operator_id": self.giulia.id}])}
        self.assertNotIn("10:00", starts)
        self.assertTrue(ActivityLog.objects.filter(type="appointment.created", payload__source="treatwell").exists())

    def test_the_same_change_twice_does_not_duplicate(self):
        self.apply(tw_appointment(9001, date=self.day))
        report = self.apply(tw_appointment(9001, date=self.day))
        self.assertEqual(report["created"], 0)
        self.assertEqual(Appointment.objects.filter(salon=self.salon).count(), 1)

    def test_the_last_change_is_the_last_one_that_changed_something(self):
        """La lettura ogni quarto d'ora ripassa ciò che c'è già: il pannello diceva «ultima modifica» adesso."""
        self.apply(tw_appointment(9001, date=self.day))
        self.conn.refresh_from_db()
        first = self.conn.last_change_at
        self.assertIsNotNone(first)
        self.apply(tw_appointment(9001, date=self.day), tw_appointment(9002, date=self.day, staff=55555))
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.last_change_at, first)
        self.apply(tw_appointment(9001, date=self.day, state="deleted", updated_at="2026-12-10T10:05:00+01:00"))
        self.conn.refresh_from_db()
        self.assertGreater(self.conn.last_change_at, first)

    def test_an_existing_customer_is_found_by_phone(self):
        self.apply(tw_appointment(9001, date=self.day, phone="333 0000001", name="Anna Rossi"))
        appt = Appointment.objects.get(treatwell_links__treatwell_id=9001)
        self.assertEqual(appt.client, self.anna)
        self.assertEqual(Client.objects.filter(salon=self.salon).count(), 2)

    def test_unmapped_staff_is_skipped_and_reported(self):
        report = self.apply(tw_appointment(9001, date=self.day, staff=55555))
        self.assertEqual(report["skipped"], 1)
        self.assertEqual(report["unmapped_staff"], [55555])
        self.conn.refresh_from_db()
        self.assertIn("non abbinate", self.conn.last_error)

    def test_unmapped_service_lands_on_the_placeholder_with_treatwell_duration(self):
        self.apply(tw_appointment(9001, date=self.day, service=424242, duration=75))
        item = Appointment.objects.get(treatwell_links__treatwell_id=9001).items.get()
        self.assertEqual(item.service.name_it, mapping.PLACEHOLDER_SERVICE_NAME)
        self.assertFalse(item.service.active)
        self.assertEqual(item.duration_min, 75)

    def test_moved_on_treatwell_moves_the_visit(self):
        self.apply(tw_appointment(9001, date=self.day, time="10:00"))
        report = self.apply(tw_appointment(9001, date=self.day, time="15:30", staff=MARTA_TW, updated_at="2026-12-10T11:00:00+01:00"))
        self.assertEqual(report["updated"], 1)
        appt = Appointment.objects.get(treatwell_links__treatwell_id=9001)
        self.assertEqual(appt.start, aware(self.day, 15, 30))
        self.assertEqual(appt.operator, self.marta)
        self.assertEqual(appt.items.get().operator, self.marta)

    def test_cancelled_on_treatwell_cancels_the_visit(self):
        self.apply(tw_appointment(9001, date=self.day))
        report = self.apply(tw_appointment(9001, date=self.day, state="canceled"))
        self.assertEqual(report["cancelled"], 1)
        appt = Appointment.objects.get(treatwell_links__treatwell_id=9001)
        self.assertEqual(appt.status, Appointment.Status.CANCELLED)
        self.assertEqual(appt.cancel_reason, "Annullato sul gestionale esterno")

    def test_a_visit_already_checked_in_here_is_not_cancelled_from_treatwell(self):
        self.apply(tw_appointment(9001, date=self.day))
        appt = Appointment.objects.get(treatwell_links__treatwell_id=9001)
        appt.status = Appointment.Status.CHECKED_IN
        appt.save()
        self.apply(tw_appointment(9001, date=self.day, state="canceled"))
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.CHECKED_IN)

    def test_drafts_and_the_past_are_ignored(self):
        report = self.apply(
            tw_appointment(9001, date=self.day, state="requested"),
            tw_appointment(9002, date=self.day - dt.timedelta(days=30)),
        )
        self.assertEqual(report["skipped"], 2)
        self.assertFalse(TreatwellAppointment.objects.exists())

    def test_one_bad_appointment_does_not_stop_the_others(self):
        report = self.apply({"id": "x"}, tw_appointment(9002, date=self.day))
        self.assertEqual(report["created"], 1)


class InboundBlacklistTests(TreatwellTestBase):
    """Lista nera di Treatwell: vale solo per le schede nate da quell'import."""

    def apply(self, *appointments, customers=None):
        return inbound.apply_changes(self.conn, list(appointments), customers or [])

    def test_a_new_customer_blacklisted_on_treatwell_is_created_blacklisted(self):
        report = self.apply(
            tw_appointment(9001, date=self.day),
            customers=[{"id": 5001, "full_name": "Carla Neri", "phone": "+39 345 111 2233",
                        "blacklisted_at": "2026-11-02T10:00:00+01:00"}],
        )
        # La prenotazione entra comunque: Treatwell l'ha già confermata.
        self.assertEqual(report["created"], 1)
        client = Appointment.objects.get(treatwell_links__treatwell_id=9001).client
        self.assertIsNotNone(client.blacklisted_at)
        self.assertEqual(client.blacklist_reason, customers.BLACKLIST_REASON)

    def test_an_existing_client_is_not_changed(self):
        self.apply(
            tw_appointment(9001, date=self.day, phone="333 0000001", name="Anna Rossi"),
            customers=[{"id": 5001, "full_name": "Anna Rossi", "phone": "333 0000001",
                        "blacklisted_at": "2026-11-02T10:00:00+01:00"}],
        )
        self.anna.refresh_from_db()
        self.assertIsNone(self.anna.blacklisted_at)

    def test_without_the_flag_the_new_client_is_as_before(self):
        self.apply(
            tw_appointment(9001, date=self.day),
            customers=[{"id": 5001, "full_name": "Carla Neri", "phone": "+39 345 111 2233", "blacklisted_at": None}],
        )
        client = Appointment.objects.get(treatwell_links__treatwell_id=9001).client
        self.assertIsNone(client.blacklisted_at)
        self.assertEqual(client.blacklist_reason, "")

    def test_treatwell_visits_carry_no_operator_mark(self):
        self.apply(tw_appointment(9001, date=self.day))
        item = Appointment.objects.get(treatwell_links__treatwell_id=9001).items.get()
        self.assertIsNone(item.operator_requested)


class UnmappedStaffTests(TreatwellTestBase):
    """06-14: l'avviso spariva alla prima prenotazione di una collega, e nessuno abbinava più la nuova."""

    def apply(self, *appointments):
        inbound.apply_changes(self.conn, list(appointments), [])
        self.conn.refresh_from_db()

    def test_the_warning_stays_until_she_is_matched(self):
        nora = tw_appointment(9001, date=self.day, staff=55555)
        self.apply(nora)
        self.apply(tw_appointment(9002, date=self.day, time="15:00"))
        self.assertIn("non abbinate: #55555", self.conn.last_error)
        self.assertEqual(self.conn.unmapped_staff, [55555])
        mapping.link(self.salon, mapping.STAFF, 55555, self.operator("Nora"))
        self.apply(nora)
        self.assertEqual((self.conn.last_error, self.conn.unmapped_staff), ("", []))
        self.assertEqual(Appointment.objects.filter(salon=self.salon).count(), 2)

    def test_another_error_is_not_hidden(self):
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(last_error="Sessione scaduta")
        self.conn.refresh_from_db()
        self.apply(tw_appointment(9001, date=self.day))
        self.assertEqual(self.conn.last_error, "Sessione scaduta")


class AlreadyHereTests(PluginTestBase):
    """06-12: al collegamento ogni prenotazione futura entrava una seconda volta."""

    def written_by_hand(self, items=None, client=None, hour=10):
        return self.book(client or self.anna, self.giulia, aware(self.day, hour), items or [(self.man60, 60, 0)])

    def test_the_same_visit_is_linked_and_not_doubled(self):
        mine = self.written_by_hand()
        tw_id = self.tw.add(day=self.day, time="10:00")
        report = self.echo()
        self.assertEqual((report["created"], report["linked"]), (0, 1))
        self.assertEqual(self.visits(), [mine])
        link = TreatwellAppointment.objects.get(treatwell_id=tw_id)
        self.assertEqual((link.appointment, link.item_order, link.origin), (mine, 0, "youty"))
        self.assertEqual(mapping.local_for(self.salon, mapping.CUSTOMER, 5001), self.anna)

    def test_waiting_to_be_written_it_is_not_booked_twice_there(self):
        self.book_here()
        self.tw.add(day=self.day, time="10:00")
        self.echo()
        self.work()
        self.assertEqual(self.tw.booked(), [(self.date, "10:00", GIULIA_TW, 5001)])
        self.assertEqual(self.ops(), [])

    def test_another_service_stays_as_it_is_on_both_sides(self):
        """Il file importato diceva «Taglio»: non lo si cambia né qui né là, nemmeno dopo uno spostamento."""
        mine = self.written_by_hand([(self.cut30, 60, 0)])
        tw_id = self.tw.add(day=self.day, time="10:00")
        self.echo()
        self.change(mine, note="ciao")
        self.assertEqual(self.ops(), [])
        self.tw.edit(tw_id, time="12:00")
        self.echo()
        mine.refresh_from_db()
        self.assertEqual((mine.start, mine.items.get().service), (aware(self.day, 12), self.cut30))
        self.assertEqual(self.ops(), [])

    def test_the_second_service_of_a_visit(self):
        mine = self.written_by_hand([(self.cut30, 30, 0), (self.man60, 60, 0)])
        self.tw.add(day=self.day, time="10:30")
        self.tw.add(day=self.day, time="10:00", smt=3)
        self.echo()
        self.assertEqual(self.visits(), [mine])
        orders = TreatwellAppointment.objects.filter(appointment=mine).values_list("item_order", "remote_service_id")
        self.assertEqual(dict(orders), {0: TAGLIO_TW, 1: 681134})

    def test_another_customer_at_the_same_time_is_another_visit(self):
        self.written_by_hand(client=self.bea)
        self.tw.add(day=self.day, time="10:00")
        self.echo()
        self.assertEqual(sorted(v.client.first_name for v in self.visits()), ["Anna", "Bea"])

    def test_two_bookings_there_are_two_visits(self):
        self.written_by_hand()
        self.tw.add(day=self.day, time="10:00")
        self.tw.add(day=self.day, time="10:00")
        self.echo()
        self.assertEqual(len(self.visits()), 2)

    def test_a_cancelled_visit_is_not_the_one(self):
        old = self.written_by_hand()
        Appointment.objects.filter(pk=old.pk).update(status="cancelled")
        self.tw.add(day=self.day, time="10:00")
        self.echo()
        self.assertEqual([v.status for v in self.visits()], ["cancelled", "confirmed"])

    def test_arrived_meanwhile_from_another_computer(self):
        """Due computer con lo stesso plugin annunciano la stessa prenotazione nello stesso istante."""
        tw_id = self.tw.add(day=self.day, time="10:00")
        self.echo()
        arrivals = inbound._Arrivals(self.conn, [])
        row = arrivals._read([tw_appointment(tw_id, date=self.day)])[tw_id]
        arrivals._arrived(row)
        self.assertEqual(len(self.visits()), 1)


class WrittenByUsTests(PluginTestBase):
    """06-10: scritta dal plugin prima di perdere la connessione, al ritorno sembrava una prenotazione nuova."""

    def interrupted(self):
        import asyncio

        [claimed] = outbound.claim(self.salon.id)
        self.assertTrue(asyncio.run(self.driver.execute(claimed))["ok"])

    def test_a_booking_without_its_outcome_is_linked_to_its_visit(self):
        appt = self.book_here(op=self.marta)
        self.interrupted()
        self.assertEqual(self.echo()["linked"], 1)
        self.assertEqual(self.visits(), [appt])
        self.assertEqual(appt.items.get().duration_min, 75)  # il tempo di Marta, come con l'esito

    def test_given_up_and_then_found_it_is_no_longer_a_problem(self):
        appt = self.book_here()
        self.interrupted()
        [item] = TreatwellOp.objects.get().payload["items"]
        TreatwellOp.objects.update(status="failed", result={"tried": [{**item, "customer": {"treatwell_id": 5001}}]})
        self.echo()
        self.assertEqual((self.visits(), self.ops()), ([appt], []))

    def test_the_visit_was_deleted_meanwhile(self):
        appt = self.book_here()
        self.interrupted()
        with self.captureOnCommitCallbacks(execute=True):
            appt.delete()
        self.echo()
        self.assertEqual(self.visits(), [])


class CustomerTests(PluginTestBase):
    def test_the_daughter_booked_with_the_number_of_her_mother(self):
        """06-18: la visita finiva sulla scheda della madre, e lì restava anche l'abbinamento."""
        sofia = Client.objects.create(salon=self.salon, first_name="Sofia", last_name="R", contact_client=self.anna)
        mapping.link(self.salon, mapping.CUSTOMER, 5001, self.anna)  # l'abbinamento sbagliato di allora
        self.tw.customers[5001].update(full_name="Sofia R")
        self.tw.add(day=self.day, time="10:00")
        self.echo()
        [visit] = self.visits()
        self.assertEqual(visit.client, sofia)
        self.assertEqual(mapping.local_for(self.salon, mapping.CUSTOMER, 5001), sofia)

    def test_an_archived_client_who_books_there_is_a_client_again(self):
        """05-16 della revisione del 22/12/2026: la visita restava su una scheda che i promemoria saltano."""
        Client.objects.filter(pk=self.anna.pk).update(is_active=False)
        self.tw.customers[5001].update(full_name=self.anna.full_name)
        self.tw.add(day=self.day, time="10:00")
        self.echo()
        [visit] = self.visits()
        self.assertEqual((visit.client, visit.client.is_active), (self.anna, True))
        self.assertIn("dal gestionale esterno", ActivityLog.objects.get(type="client.updated").summary)

    def test_a_very_long_name_is_cut(self):
        self.tw.customers[5001].update(full_name=f"{'A' * 100} {'B' * 100}", phone="+393459998877")
        self.tw.add(day=self.day, time="10:00")
        report = self.echo()
        self.assertEqual((report["created"], report["errors"]), (1, []))
        self.assertEqual(self.visits()[0].client.first_name, "A" * 80)


class OddRowsTests(TreatwellTestBase):
    def apply(self, *appointments):
        return inbound.apply_changes(self.conn, list(appointments), [])

    def test_a_cancellation_without_a_date_still_counts(self):
        self.apply(tw_appointment(9001, date=self.day))
        report = self.apply({"id": 9001, "state": "deleted", "updated_at": "2026-12-10T10:05:00+01:00"})
        self.assertEqual(report["cancelled"], 1)

    def test_an_impossible_date_stops_nothing(self):
        report = self.apply(tw_appointment(9001, date="2026-13-45"), tw_appointment(9002, date=self.day))
        self.assertEqual((report["created"], report["skipped"]), (1, 1))

    def test_of_two_announcements_the_last_one_counts(self):
        self.apply(
            tw_appointment(9001, date=self.day, time="12:00", updated_at="2026-12-10T10:05:00+01:00"),
            tw_appointment(9001, date=self.day, time="10:00", updated_at="2026-12-10T10:00:00+01:00"),
        )
        self.assertEqual(Appointment.objects.get().start, aware(self.day, 12))

    def test_an_unknown_state_is_left_out_and_logged(self):
        with self.assertLogs("youty.treatwell", "WARNING"):
            report = self.apply(tw_appointment(9001, date=self.day, state="on_hold"))
        self.assertEqual((report["skipped"], Appointment.objects.count()), (1, 0))
