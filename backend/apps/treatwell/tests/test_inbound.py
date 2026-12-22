"""Da Treatwell all'agenda: gli appuntamenti presi là occupano lo slot qui."""

import datetime as dt

from apps.agenda.models import Appointment
from apps.agenda.services.messages import confirmed_elsewhere
from apps.clients.models import Client
from apps.core.models import ActivityLog
from apps.treatwell import inbound
from apps.treatwell.models import TreatwellAppointment
from common.testing import aware

from .base import MARTA_TW, TreatwellTestBase, tw_appointment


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
        self.assertEqual(item.service.name_it, inbound.PLACEHOLDER_SERVICE_NAME)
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
        self.assertEqual(client.blacklist_reason, inbound.BLACKLIST_REASON)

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
