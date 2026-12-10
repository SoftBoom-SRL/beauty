"""Dall'agenda a Treatwell: le visite prese qui finiscono in coda per il plugin."""

from apps.agenda.models import Appointment
from apps.agenda.services.transitions import cancel_appointment
from apps.treatwell import inbound, outbound
from apps.treatwell.models import TreatwellAppointment, TreatwellOp
from common.testing import aware

from .base import GIULIA_TW, MANICURE_TW, MARTA_TW, TreatwellTestBase, tw_appointment


class OutboundTests(TreatwellTestBase):
    def book_here(self, hour=10, op=None, items=None):
        with self.captureOnCommitCallbacks(execute=True):
            appt = self.book(self.anna, op or self.giulia, aware(self.day, hour), items or [(self.man60, 60, 0)])
            appt.created_via = Appointment.CreatedVia.YOURANG
            appt.save()
        return appt

    def open_op(self, appt):
        return TreatwellOp.objects.get(appointment=appt, status__in=TreatwellOp.OPEN_STATUSES)

    def deliver(self, op_payload, tw_ids, ok=True, **extra):
        """Il plugin esegue l'operazione e risponde con gli appuntamenti scritti su Treatwell."""
        appointments = [
            {**tw_appointment(tw_id, date=item["date"], time=item["time"], duration=item["duration_min"],
                              staff=item["staff_id"], service=item["service_id"]), "order": item["order"]}
            for tw_id, item in zip(tw_ids, op_payload.get("items") or [])
        ]
        with self.captureOnCommitCallbacks(execute=True):
            return outbound.apply_result(self.conn, {"op_id": op_payload["id"], "ok": ok, "appointments": appointments, **extra})

    def test_a_voice_booking_is_queued_for_treatwell(self):
        appt = self.book_here()
        op = self.open_op(appt)
        self.assertEqual(op.kind, TreatwellOp.Kind.BOOK)
        self.assertEqual(op.status, TreatwellOp.Status.PENDING)
        self.assertEqual(
            op.payload["items"],
            [{"order": 0, "staff_id": GIULIA_TW, "service_id": MANICURE_TW, "date": self.day.isoformat(), "time": "10:00", "duration_min": 60}],
        )
        self.assertEqual(op.payload["customer"]["phone"], "+393330000001")

    def test_nothing_is_queued_with_writes_off(self):
        self.conn.writes_enabled = False
        self.conn.save()
        appt = self.book_here()
        self.assertFalse(TreatwellOp.objects.filter(appointment=appt).exists())

    def test_claim_sends_once_and_the_result_links_the_visit(self):
        appt = self.book_here()
        [sent] = outbound.claim(self.salon.id)
        self.assertEqual(outbound.claim(self.salon.id), [])  # già inviata: non si rimanda
        self.deliver(sent, [7001])
        link = TreatwellAppointment.objects.get(treatwell_id=7001)
        self.assertEqual((link.appointment, link.origin), (appt, TreatwellAppointment.Origin.YOUTY))
        self.assertEqual(TreatwellOp.objects.get(pk=sent["id"]).status, TreatwellOp.Status.DONE)
        # L'eco dal canale in tempo reale di Treatwell non crea una seconda visita
        # e non rimette in coda niente.
        with self.captureOnCommitCallbacks(execute=True):
            inbound.apply_changes(self.conn, [tw_appointment(7001, date=self.day, time="10:00")], [])
        self.assertEqual(Appointment.objects.filter(salon=self.salon).count(), 1)
        self.assertFalse(TreatwellOp.objects.filter(status__in=TreatwellOp.OPEN_STATUSES).exists())

    def test_an_echo_that_arrives_before_the_result_is_not_a_second_visit(self):
        appt = self.book_here()
        outbound.claim(self.salon.id)
        anna_phone = "+39 333 0000001"
        inbound.apply_changes(self.conn, [tw_appointment(7001, date=self.day, time="10:00", phone=anna_phone, name="Anna R")], [])
        self.assertEqual(Appointment.objects.filter(salon=self.salon).count(), 1)
        self.assertEqual(TreatwellAppointment.objects.get(treatwell_id=7001).appointment, appt)

    def test_moving_here_queues_a_move_with_the_treatwell_ids(self):
        appt = self.book_here()
        [sent] = outbound.claim(self.salon.id)
        self.deliver(sent, [7001])
        with self.captureOnCommitCallbacks(execute=True):
            appt.start = aware(self.day, 15)
            appt.save()
            item = appt.items.get()
            item.operator = self.marta
            item.save()
        op = self.open_op(appt)
        self.assertEqual(op.kind, TreatwellOp.Kind.MOVE)
        self.assertEqual(op.payload["treatwell_ids"], [7001])
        self.assertEqual((op.payload["items"][0]["time"], op.payload["items"][0]["staff_id"]), ("15:00", MARTA_TW))

    def test_cancelling_here_queues_a_cancel(self):
        appt = self.book_here()
        [sent] = outbound.claim(self.salon.id)
        self.deliver(sent, [7001])
        with self.captureOnCommitCallbacks(execute=True):
            cancel_appointment(appt, reason="disdetta al telefono", by_client=True)
        op = self.open_op(appt)
        self.assertEqual((op.kind, op.payload), (TreatwellOp.Kind.CANCEL, {"treatwell_ids": [7001]}))

    def test_changes_before_the_plugin_runs_become_one_operation(self):
        appt = self.book_here()
        with self.captureOnCommitCallbacks(execute=True):
            appt.start = aware(self.day, 16)
            appt.save()
        ops = TreatwellOp.objects.filter(appointment=appt).exclude(status=TreatwellOp.Status.SUPERSEDED)
        self.assertEqual(ops.count(), 1)
        self.assertEqual(ops.get().payload["items"][0]["time"], "16:00")
        # Prenotata e disdetta prima che il plugin la veda: su Treatwell non va niente.
        with self.captureOnCommitCallbacks(execute=True):
            cancel_appointment(appt, reason="", by_client=True)
        self.assertFalse(TreatwellOp.objects.filter(appointment=appt, status__in=TreatwellOp.OPEN_STATUSES).exists())

    def test_an_unmapped_operator_blocks_with_a_reason(self):
        sara = self.operator("Sara")
        appt = self.book_here(op=sara)
        op = self.open_op(appt)
        self.assertEqual(op.status, TreatwellOp.Status.BLOCKED)
        self.assertIn("Sara", op.last_error)
        self.assertEqual(outbound.claim(self.salon.id), [])

    def test_a_failed_operation_is_retried_then_reported(self):
        appt = self.book_here()
        for _ in range(outbound.MAX_ATTEMPTS):
            op = self.open_op(appt)
            op.next_attempt_at = None
            op.save()
            [sent] = outbound.claim(self.salon.id)
            outbound.apply_result(self.conn, {"op_id": sent["id"], "ok": False, "error": "Treatwell non risponde", "retry": True})
        op = TreatwellOp.objects.get(appointment=appt)
        self.assertEqual(op.status, TreatwellOp.Status.FAILED)
        self.assertEqual(op.last_error, "Treatwell non risponde")

    def test_a_conflict_on_treatwell_is_written_down_for_the_reception(self):
        from apps.core.models import ActivityLog

        self.book_here()
        [sent] = outbound.claim(self.salon.id)
        self.deliver(sent, [7001], conflict="alle 10:00 Giulia ha già un appuntamento")
        self.assertTrue(ActivityLog.objects.filter(type="treatwell.conflict").exists())

    def test_a_multi_service_visit_becomes_one_treatwell_appointment_per_service(self):
        appt = self.book_here(items=[(self.man60, 60, 0), (self.cut30, 30, 0, self.marta)])
        items = self.open_op(appt).payload["items"]
        self.assertEqual([(i["time"], i["staff_id"]) for i in items], [("10:00", GIULIA_TW), ("11:00", MARTA_TW)])

    def test_a_deleted_visit_is_cancelled_on_treatwell(self):
        appt = self.book_here()
        [sent] = outbound.claim(self.salon.id)
        self.deliver(sent, [7001])
        with self.captureOnCommitCallbacks(execute=True):
            appt.delete()
        op = TreatwellOp.objects.filter(kind=TreatwellOp.Kind.CANCEL).get()
        self.assertEqual(op.payload, {"treatwell_ids": [7001]})
