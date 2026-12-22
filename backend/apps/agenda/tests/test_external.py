"""Una visita cambiata su un altro gestionale (`services.external`): niente messaggi, tutto il resto sì."""

import datetime as dt
from decimal import Decimal
from unittest import mock

from django.db import transaction
from django.utils import timezone

from apps.core.models import ActivityLog, SalonSettings
from common.testing import aware

from ..models import Appointment, WaitlistEntry
from ..services import external
from .base import MessagesTestBase

Deposit = Appointment.DepositStatus


class ExternalChangesTests(MessagesTestBase):
    def visit(self, hour=10, **fields):
        """Una visita di cui la cliente ha già avuto la conferma."""
        appointment = self._book(hour)
        self._all_sent()
        for name, value in fields.items():
            setattr(appointment, name, value)
        appointment.save()
        return appointment

    def waiting(self):
        return WaitlistEntry.objects.create(salon=self.salon, client=self.client_obj, service=self.svc30)

    def apply(self, change, appointment, **kwargs):
        with self.captureOnCommitCallbacks(execute=True), transaction.atomic():
            change(appointment, **kwargs)
        appointment.refresh_from_db()

    def move(self, appointment, hour, **changes):
        items = list(appointment.items.select_related("service", "operator"))
        for name, value in changes.items():
            setattr(items[0], name, value)
        self.apply(external.changed_elsewhere, appointment, start=aware(self.day, hour), items=items)

    def messages(self):
        return [(e.event_type, e.payload["start"]) for e in self._pending()]

    # ---- annullata, no-show -----------------------------------------------------

    def test_a_held_confirmation_does_not_leave_for_a_cancelled_visit(self):
        """06-30: annullata là entro il ritardo dei messaggi, la conferma partiva lo stesso."""
        appointment = self._book()
        self.assertEqual(len(self.messages()), 1)
        self.apply(external.cancelled_elsewhere, appointment, reason="altrove")
        self.assertEqual((appointment.status, appointment.cancel_reason), ("cancelled", "altrove"))
        self.assertEqual(self.messages(), [])

    def test_a_cancelled_visit_frees_its_time_and_says_nothing_to_her(self):
        appointment = self.visit(deposit_status=Deposit.PAID, deposit_amount=Decimal("20"))
        self.waiting()
        self.apply(external.cancelled_elsewhere, appointment, reason="altrove")
        self.assertEqual(appointment.deposit_status, Deposit.REFUND_DUE)
        self.assertEqual(self.messages(), [])
        self.assertEqual(self._freed(), [(self.op1.id, aware(self.day, 10), 60)])

    def test_a_deposit_paid_online_goes_back_to_her(self):
        """02-06: restava «da rimborsare» senza che il rimborso fosse mai chiesto a Stripe."""
        paid = {"deposit_status": Deposit.PAID, "deposit_amount": Decimal("20"), "deposit_payment_intent_id": "pi_1"}
        answers = [
            ({"id": "re_1", "amount": 2000, "status": "succeeded"}, Deposit.REFUNDED, "deposit.refunded"),
            (None, Deposit.REFUND_DUE, "deposit.refund_due"),  # Stripe rifiuta: tocca al salone, e si vede
        ]
        for hour, (refund, status, log_type) in zip((10, 15), answers):
            appointment = self.visit(hour, **paid)
            with mock.patch("apps.sales.stripe_service.refund_deposit", return_value=refund) as ask:
                self.apply(external.cancelled_elsewhere, appointment, reason="altrove")
            ask.assert_called_once()
            self.assertEqual(appointment.deposit_status, status)
            self.assertTrue(ActivityLog.objects.filter(
                type=log_type, payload__appointment_id=appointment.id, location=appointment.location_id,
            ).exists())

    def test_the_deposit_link_of_a_closed_visit_is_closed(self):
        """06-20: restava pagabile per una visita che non c'è più."""
        for close in (external.cancelled_elsewhere, external.no_show_elsewhere):
            appointment = self.visit(
                deposit_status=Deposit.REQUIRED, deposit_amount=Decimal("20"), deposit_checkout_session_id="cs_1"
            )
            with mock.patch("apps.sales.stripe_service.expire_deposit_checkout") as expire:
                self.apply(close, appointment, reason="altrove")
            self.assertEqual([call.args[0].pk for call in expire.call_args_list], [appointment.pk])

    def test_a_no_show_counts_like_one_marked_here(self):
        appointment = self.visit(deposit_status=Deposit.PAID, deposit_amount=Decimal("20"))
        before = self.client_obj.reliability
        self.apply(external.no_show_elsewhere, appointment, reason="altrove")
        self.client_obj.refresh_from_db()
        self.assertEqual((appointment.status, appointment.deposit_status), ("no_show", Deposit.FORFEITED))
        self.assertLess(self.client_obj.reliability, before)

    # ---- rimessa ------------------------------------------------------------------

    def test_put_back_its_time_is_no_longer_offered(self):
        appointment = self.visit(deposit_status=Deposit.PAID, deposit_amount=Decimal("20"))
        self.waiting()
        self.apply(external.cancelled_elsewhere, appointment, reason="altrove")
        self.apply(external.restored_elsewhere, appointment)
        self.assertEqual((appointment.status, appointment.cancel_reason), ("confirmed", ""))
        self.assertEqual(appointment.deposit_status, Deposit.PAID)
        self.assertEqual((self._freed(), self.messages()), ([], []))

    def test_a_deposit_already_given_back_stays_given_back(self):
        appointment = self.visit(status="cancelled", deposit_status=Deposit.REFUNDED, deposit_amount=Decimal("20"))
        self.apply(external.restored_elsewhere, appointment)
        self.assertEqual((appointment.status, appointment.deposit_status), ("confirmed", Deposit.REFUNDED))

    def test_a_deposit_to_pay_gets_a_new_link_only_if_the_visit_is_to_come(self):
        soon = self.visit(status="cancelled", deposit_status=Deposit.REQUIRED, deposit_payment_link="https://chiuso")
        gone = self.visit(
            15, status="no_show", deposit_status=Deposit.REQUIRED, start=timezone.now() - dt.timedelta(hours=1)
        )
        with mock.patch.object(external, "send_deposit_link") as send:
            self.apply(external.restored_elsewhere, soon)
            self.apply(external.restored_elsewhere, gone)
        self.assertEqual([call.args[0].pk for call in send.call_args_list], [soon.pk])
        self.assertEqual(soon.deposit_payment_link, "")

    # ---- cambiata -----------------------------------------------------------------

    def test_a_held_confirmation_leaves_with_the_new_time(self):
        """06-30: spostata là alle 15, le arrivava la conferma per le 10."""
        appointment = self._book()
        self.move(appointment, 15)
        self.assertEqual(self.messages(), [("appointment.created", aware(self.day, 15).isoformat())])

    def test_who_already_knows_gets_nothing_from_here(self):
        appointment = self.visit()
        self.waiting()
        self.move(appointment, 15)
        self.assertEqual(appointment.start, aware(self.day, 15))
        self.assertEqual(self.messages(), [])
        self.assertEqual(self._freed(), [(self.op1.id, aware(self.day, 10), 60)])

    def test_the_visit_changes_hands_and_length(self):
        appointment = self.visit()
        self.move(appointment, 10, operator=self.op2, duration_min=90)
        self.assertEqual(appointment.operator, self.op2)
        item = appointment.items.get()
        self.assertEqual((item.operator, item.duration_min), (self.op2, 90))

    def test_the_deposit_follows_a_cheaper_visit_and_a_new_day(self):
        appointment = self.visit(
            deposit_status=Deposit.REQUIRED, deposit_amount=Decimal("50"),
            deposit_hold_until=aware(self.day, 12), deposit_due_at=aware(self.day, 10),
        )
        SalonSettings.objects.update_or_create(salon=self.salon, defaults={"deposit_hold_minutes": 60})
        self.move(appointment, 18, service=self.svc30, price=Decimal("30"))
        self.assertEqual(appointment.deposit_amount, Decimal("30"))
        self.assertEqual(appointment.deposit_due_at, aware(self.day, 12))
