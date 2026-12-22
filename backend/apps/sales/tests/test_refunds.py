"""Rimborsi della caparra: lo stato segue Stripe, e il denaro restituito esce dalla cassa.

Caccia del 22/09 — una caparra restituita esce dalla cassa (02-11, 05-04, 08-17, C23).
"""

import datetime as dt
import json
from decimal import Decimal
from unittest.mock import patch

import stripe
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.agenda.models import Appointment, AppointmentService
from apps.catalog.models import Service, ServiceCategory
from apps.clients.models import Client
from apps.core.models import ActivityLog, Salon
from apps.staff.models import Operator, WeeklyShift
from common.auth import create_staff_tokens
from common.testing import aware

from ..models import DepositRefund, Sale
from ..reports import today_summary
from ..services import record_deposit_cashed
from .base import StripeTestBase, _refund, event_payload


class DepositRefundStateTests(TestCase):
    """Lo stato della caparra deve seguire quello che Stripe dice davvero.

    Un rimborso parziale marcava l'intera caparra come rimborsata (la quota
    ancora trattenuta spariva dal conto al checkout) e un rimborso ancora
    «pending» veniva dichiarato avvenuto.
    """

    def setUp(self):
        from django.utils import timezone

        from apps.agenda.models import Appointment, AppointmentService
        from apps.catalog.models import Service, ServiceCategory
        from apps.staff.models import Operator

        self.Appointment = Appointment
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", last_name="Ricci", phone="+393331112222"
        )
        operator = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="Bianchi")
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Unghie")
        service = Service.objects.create(
            salon=self.salon, category=category, name_it="Colore",
            duration_min=60, price=Decimal("100.00"),
        )
        self.appointment = Appointment.objects.create(
            salon=self.salon, client=self.client_obj, operator=operator,
            start=timezone.now() + timezone.timedelta(days=2),
            deposit_status="paid", deposit_amount=Decimal("30.00"),
            deposit_payment_intent_id="pi_dep",
        )
        AppointmentService.objects.create(
            appointment=self.appointment, service=service, operator=operator,
            duration_min=60, price=Decimal("100.00"),
        )

    def _refunded(self, payload, event_type="charge.refunded"):
        from ..stripe_webhooks import on_refund_event

        on_refund_event(payload, event_type)
        self.appointment.refresh_from_db()

    def test_a_partial_refund_leaves_the_rest_deductible(self):
        self._refunded(
            {"payment_intent": "pi_dep", "amount": 3000, "amount_refunded": 1000, "refunded": False}
        )
        self.assertEqual(self.appointment.deposit_status, "paid")
        self.assertEqual(self.appointment.deposit_refunded_amount, Decimal("10.00"))
        # Al checkout si detraggono i 20 € ancora in cassa, non i 30 iniziali.
        self.assertEqual(self.appointment.deposit_credit, Decimal("20.00"))

    def test_a_full_refund_marks_the_deposit_refunded(self):
        self._refunded(
            {"payment_intent": "pi_dep", "amount": 3000, "amount_refunded": 3000, "refunded": True}
        )
        self.assertEqual(self.appointment.deposit_status, "refunded")
        self.assertEqual(self.appointment.deposit_credit, Decimal("0.00"))

    def test_a_pending_refund_is_not_a_refund_yet(self):
        self._refunded(
            {"id": "re_1", "payment_intent": "pi_dep", "amount": 3000, "status": "pending"},
            "refund.created",
        )
        self.assertEqual(self.appointment.deposit_status, "refunding")
        self.assertEqual(self.appointment.deposit_refunded_amount, Decimal("0.00"))

        # Stripe conferma più tardi con lo stesso id: ora sì.
        self._refunded(
            {"id": "re_1", "payment_intent": "pi_dep", "amount": 3000, "status": "succeeded"},
            "refund.updated",
        )
        self.assertEqual(self.appointment.deposit_status, "refunded")
        self.assertEqual(self.appointment.deposit_refunded_amount, Decimal("30.00"))

    def test_a_failed_refund_puts_the_money_back_in_the_till(self):
        self._refunded(
            {"id": "re_2", "payment_intent": "pi_dep", "amount": 3000, "status": "pending"},
            "refund.created",
        )
        self._refunded(
            {"id": "re_2", "payment_intent": "pi_dep", "amount": 3000, "status": "failed"},
            "refund.failed",
        )
        self.assertEqual(self.appointment.deposit_status, "paid")
        self.assertEqual(self.appointment.deposit_credit, Decimal("30.00"))

    def test_the_same_refund_twice_counts_once(self):
        payload = {"id": "re_3", "payment_intent": "pi_dep", "amount": 1000, "status": "succeeded"}
        self._refunded(payload, "refund.created")
        self._refunded(payload, "refund.updated")
        self.assertEqual(self.appointment.deposit_refunded_amount, Decimal("10.00"))
        self.assertEqual(self.appointment.deposit_status, "paid")


@override_settings(STRIPE_SECRET_KEY="sk_test", STRIPE_WEBHOOK_SECRET="whsec_platform")
class DepositRefundAttemptTests(StripeTestBase):
    """Il rimborso che parte annullando la visita: che cosa si chiede a Stripe e che cosa si scrive."""

    NO_FUNDS = ({"error": {"type": "invalid_request_error", "code": "balance_insufficient", "message": "x"}}, 400)
    ALREADY = ({"error": {"type": "invalid_request_error", "code": "charge_already_refunded", "message": "x"}}, 400)

    def setUp(self):
        super().setUp()
        self.key = f"deposit-refund-{self.salon.id}-{self.appointment.id}"
        day = timezone.localdate() + dt.timedelta(days=2)
        # In turno, se no «Indietro» trova l'orario occupato.
        WeeklyShift.objects.create(
            operator=self.operator, week_index=0, weekday=day.weekday(), start_min=9 * 60, end_min=19 * 60,
        )
        Appointment.objects.filter(pk=self.appointment.pk).update(
            start=aware(day, 10), deposit_status="paid", deposit_payment_intent_id="pi_dep",
        )
        self.appointment.refresh_from_db()
        record_deposit_cashed(self.salon, self.appointment, method="card")

    def cancel(self):
        from apps.agenda.services.transitions import cancel_appointment

        cancel_appointment(self.appointment, reason="", actor=self.user)
        self.appointment.refresh_from_db()
        return self.appointment.deposit_status

    def undo(self):
        res = self.client.post("/api/agenda/undo", data="{}", content_type="application/json", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.appointment.refresh_from_db()
        return self.appointment.deposit_status

    def to_do_by_hand(self):
        return ActivityLog.objects.filter(salon=self.salon, type="deposit.refund_due").count()

    def test_a_new_attempt_after_a_refusal_uses_a_new_key(self):
        """02-15 della revisione del 22/12/2026: con la stessa chiave Stripe ripete
        l'errore di prima per 24 ore, anche dopo che il salone ha ricaricato il conto."""
        answers = [self.NO_FUNDS, self.NO_FUNDS, _refund("re_2", 3000, "pi_dep")]
        http = self.fake([("POST", "/v1/refunds", lambda url, data: answers.pop(0))])
        for attempt in (1, 2):
            self.assertEqual(self.cancel(), "refund_due")
            self.assertEqual(self.to_do_by_hand(), attempt)
            self.assertEqual(self.appointment.deposit_refunded_amount, Decimal("0.00"))
            self.assertEqual(self.undo(), "paid")  # annullata per sbaglio, torna in agenda
        self.assertEqual(self.cancel(), "refunded")
        self.assertEqual(self.to_do_by_hand(), 2)
        self.assertEqual(self.appointment.deposit_refunded_amount, Decimal("30.00"))
        keys = [call["headers"]["Idempotency-Key"] for call in http.calls_to("/v1/refunds")]
        self.assertEqual(keys, [self.key, f"{self.key}-1", f"{self.key}-2"])

    def test_no_answer_keeps_the_key(self):
        """Un errore di rete non dice se il rimborso è partito: la stessa chiave ridà quello di prima."""
        http = self.fake([])
        for _ in range(2):
            with patch.object(http, "request", side_effect=stripe.APIConnectionError("timeout")) as request:
                self.assertEqual(self.cancel(), "refund_due")
            request.assert_called()
            self.assertEqual(request.call_args.args[2]["Idempotency-Key"], self.key)
            self.assertEqual(self.undo(), "paid")

    def test_a_deposit_already_given_back_on_stripe_is_refunded(self):
        """Restituita dalla dashboard di Stripe, con l'evento ancora in viaggio: restava «da rimborsare»."""
        self.fake([("POST", "/v1/refunds", self.ALREADY)])
        self.assertEqual(self.cancel(), "refunded")
        self.assertEqual(self.to_do_by_hand(), 0)
        self.assertEqual(today_summary(self.salon)["deposit_refunded"], Decimal("30.00"))
        # Quando l'evento arriva i soldi non escono una seconda volta.
        self.assertEqual(self.post_event(event_payload("refund.created", _refund("re_9", 3000, "pi_dep"))).status_code, 200)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_refunded_amount, Decimal("30.00"))
        self.assertEqual(today_summary(self.salon)["deposit_refunded"], Decimal("30.00"))


class RefundLeavesTheTillTests(TestCase):
    def setUp(self):
        from apps.accounts.models import Membership, Role, User

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        user = User.objects.create_user(email="cassa@theparlour.it", password="x" * 10)
        role = Role.objects.create(salon=self.salon, name="Cassa", scopes=["sales", "agenda"])
        Membership.objects.create(user=user, salon=self.salon, role=role)
        self.user = user
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {create_staff_tokens(user, self.salon)['access']}"}
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", last_name="Ricci", phone="+393331112222"
        )
        self.operator = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="Bianchi")
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Colore")
        self.service = Service.objects.create(
            salon=self.salon, category=category, name_it="Colore", duration_min=60, price=Decimal("20.00"),
        )

    def _appointment(self, deposit="20.00", price="20.00", status="required"):
        appointment = Appointment.objects.create(
            salon=self.salon, client=self.client_obj, operator=self.operator,
            start=timezone.now() + dt.timedelta(days=3),
            deposit_status=status, deposit_amount=Decimal(deposit),
        )
        AppointmentService.objects.create(
            appointment=appointment, service=self.service, operator=self.operator,
            duration_min=60, price=Decimal(price),
        )
        return appointment

    def test_a_deposit_given_back_in_cash_leaves_the_till(self):
        from apps.agenda.services.deposit_holds import mark_deposit_cashed
        from apps.agenda.services.refunds import mark_deposit_refunded
        from apps.agenda.services.transitions import cancel_appointment

        appointment = self._appointment()
        mark_deposit_cashed(appointment, method="cash")      # 20 € in contanti al banco
        from apps.core.models import OutboxEvent

        # ordinato dietro ai messaggi dell'appuntamento (stessa chiave)
        self.assertEqual(
            OutboxEvent.objects.get(event_type="deposit.paid").coalesce_key, f"appointment:{appointment.id}"
        )
        cancel_appointment(appointment, reason="imprevisto")  # il salone annulla: da rimborsare
        appointment.refresh_from_db()
        mark_deposit_refunded(appointment)                    # 20 € restituiti dalla cassa
        summary = today_summary(self.salon)
        self.assertEqual(summary["deposit_cashed"], Decimal("20.00"))
        self.assertEqual(summary["deposit_refunded"], Decimal("20.00"))
        self.assertEqual(summary["cash_in"], Decimal("0.00"))
        self.assertEqual(DepositRefund.objects.get().method, "cash")

    @override_settings(STRIPE_SECRET_KEY="sk_test")
    def test_a_deposit_refunded_on_stripe_leaves_the_till(self):
        from apps.agenda.services.transitions import cancel_appointment

        from ..stripe_webhooks import on_payment_intent_succeeded

        appointment = self._appointment(deposit="30.00", price="100.00")
        on_payment_intent_succeeded({"id": "pi_1", "amount_received": 3000}, {
            "appointment_id": str(appointment.id), "salon_id": str(self.salon.id), "kind": "deposit",
        })
        appointment.refresh_from_db()
        refunded = {"id": "re_1", "amount": 3000, "status": "succeeded"}
        with patch("apps.sales.stripe_service.refund_deposit", return_value=refunded):
            cancel_appointment(appointment, reason="", actor=self.user, by_client=False)
        appointment.refresh_from_db()
        self.assertEqual(appointment.deposit_status, "refunded")
        summary = today_summary(self.salon)
        self.assertEqual(summary["deposit_refunded"], Decimal("30.00"))
        self.assertEqual(summary["cash_in"], Decimal("0.00"))
        self.assertEqual(DepositRefund.objects.get().method, "card")

    @override_settings(STRIPE_SECRET_KEY="sk_test")
    def test_the_excess_given_back_at_the_checkout_leaves_the_till(self):
        appointment = self._appointment(deposit="50.00", price="20.00", status="paid")
        appointment.deposit_payment_intent_id = "pi_dep"
        appointment.save(update_fields=["deposit_payment_intent_id"])
        record_deposit_cashed(self.salon, appointment, method="card")
        body = {
            "blocks": [{"operator_id": self.operator.id, "lines": [
                {"line_type": "service", "service_id": self.service.id, "qty": 1, "unit_price": "20.00"},
            ]}],
            "payments": [],  # C17: la caparra copre tutto il conto
        }
        refunded = {"id": "re_excess", "amount": 3000, "status": "succeeded"}
        with patch("apps.sales.stripe_service.refund_payment_intent", return_value=refunded):
            res = self.client.post(
                f"/api/sales/checkout/{appointment.id}", data=json.dumps(body),
                content_type="application/json", **self.auth,
            )
        self.assertEqual(res.status_code, 200, res.content)
        summary = today_summary(self.salon)
        # entrati 50 di caparra, restituiti 30: in cassa i 20 del conto
        self.assertEqual(summary["deposit_refunded"], Decimal("30.00"))
        self.assertEqual(summary["cash_in"], Decimal("20.00"))

    def test_a_refund_counts_on_the_day_it_happens(self):
        from apps.agenda.services.refunds import record_deposit_refund

        appointment = self._appointment(status="paid")
        record_deposit_cashed(self.salon, appointment, method="card")
        Sale.objects.filter(deposit_appointment=appointment).update(
            created_at=timezone.now() - dt.timedelta(days=2)
        )
        record_deposit_refund(appointment, refund_id="re_1", cents=2000, status="succeeded")
        summary = today_summary(self.salon)
        self.assertEqual(summary["deposit_cashed"], Decimal("0.00"))
        self.assertEqual(summary["deposit_refunded"], Decimal("20.00"))
        self.assertEqual(summary["cash_in"], Decimal("-20.00"))

    def test_a_refund_that_fails_later_puts_the_money_back(self):
        from apps.agenda.services.refunds import record_deposit_refund

        appointment = self._appointment(status="paid")
        record_deposit_cashed(self.salon, appointment, method="card")
        record_deposit_refund(appointment, refund_id="re_1", cents=2000, status="succeeded")
        self.assertEqual(today_summary(self.salon)["deposit_refunded"], Decimal("20.00"))
        record_deposit_refund(appointment, refund_id="re_1", cents=2000, status="failed")
        self.assertEqual(today_summary(self.salon)["deposit_refunded"], Decimal("0.00"))
        self.assertFalse(DepositRefund.objects.exists())

    def test_a_deposit_that_never_entered_the_till_leaves_nothing(self):
        # pagata a visita già annullata: niente vendita-caparra, niente da stornare
        from apps.agenda.services.refunds import record_deposit_refund

        appointment = self._appointment(status="refund_due")
        record_deposit_refund(appointment, refund_id="re_1", cents=2000, status="succeeded")
        summary = today_summary(self.salon)
        self.assertEqual(summary["deposit_refunded"], Decimal("0.00"))
        self.assertEqual(summary["cash_in"], Decimal("0.00"))

    def test_the_today_summary_endpoint_carries_deposit_refunded(self):
        from apps.agenda.services.refunds import record_deposit_refund

        appointment = self._appointment(status="paid")
        record_deposit_cashed(self.salon, appointment, method="card")
        record_deposit_refund(appointment, refund_id="re_1", cents=500, status="succeeded")
        res = self.client.get("/api/sales/today-summary", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Decimal(res.json()["deposit_refunded"]), Decimal("5.00"))
        self.assertEqual(Decimal(res.json()["cash_in"]), Decimal("15.00"))

    def test_insights_count_deposits_net_of_refunds(self):
        from apps.agenda.services.refunds import record_deposit_refund
        from apps.insights.services import kpis

        appointment = self._appointment(deposit="30.00", status="paid")
        record_deposit_cashed(self.salon, appointment, method="card")
        record_deposit_refund(appointment, refund_id="re_1", cents=3000, status="succeeded")
        result = kpis(self.salon, "month")
        self.assertEqual(result["deposit_cashed"], Decimal("0.00"))
        self.assertEqual(result["cash_in"], Decimal("0.00"))
