"""Addebito del no-show sulla carta salvata: uno solo per appuntamento, al netto della caparra.

Quello che dicono gli eventi di Stripe: l'addebito di cui si è persa la risposta
(02-07) e quello restituito dalla dashboard di Stripe (02-08), entrambi della
revisione del 22/12/2026.
"""

from decimal import Decimal
from unittest.mock import patch

import stripe
from django.test import TestCase, override_settings
from ninja.errors import HttpError

from apps.clients.models import Client
from apps.core.models import ActivityLog, Salon, SalonSettings
from common.auth import create_staff_tokens

from ..models import Sale, SaleRefund
from ..reports import today_summary
from .base import StripeTestBase, _refund, event_payload


@override_settings(STRIPE_SECRET_KEY="sk_test_x")
class ChargeNoShowTests(TestCase):
    """Un solo addebito no-show per appuntamento, con idempotency key verso Stripe."""

    def setUp(self):
        from django.utils import timezone

        from apps.agenda.models import Appointment, AppointmentService
        from apps.catalog.models import Service, ServiceCategory
        from apps.staff.models import Operator

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        SalonSettings.objects.create(salon=self.salon, stripe_account_id="acct_salon", stripe_charges_enabled=True)
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", last_name="Ricci", phone="+393331112222",
            consents={"card_charge": True}, stripe_customer_id="cus_1", stripe_payment_method_id="pm_1",
            stripe_account_id="acct_salon",
        )
        operator = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="Bianchi")
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Unghie")
        service = Service.objects.create(
            salon=self.salon, category=category, name_it="Manicure", duration_min=60, price=Decimal("50.00"),
        )
        self.appointment = Appointment.objects.create(
            salon=self.salon, client=self.client_obj, operator=operator,
            start=timezone.now() - timezone.timedelta(hours=3), status="no_show",
        )
        AppointmentService.objects.create(
            appointment=self.appointment, service=service, operator=operator, duration_min=60, price=Decimal("50.00"),
        )

    def test_second_charge_is_refused_and_stripe_is_called_once(self):
        from .. import stripe_service

        with patch("stripe.PaymentIntent.create", return_value={"id": "pi_ns_1"}) as create:
            intent, amount = stripe_service.charge_full_amount(self.appointment)
            with self.assertRaises(HttpError) as caught:
                stripe_service.charge_full_amount(self.appointment)
        self.assertEqual(intent["id"], "pi_ns_1")
        self.assertEqual(amount, Decimal("50.00"))
        self.assertEqual(caught.exception.status_code, 409)
        create.assert_called_once()
        # La carta entra nella chiave: un addebito rifiutato non deve bruciare
        # per 24 h il ritentativo con un'altra carta.
        self.assertEqual(
            create.call_args.kwargs["idempotency_key"],
            f"no-show-{self.salon.id}-{self.appointment.id}-pm_1",
        )
        # sul conto del salone
        self.assertEqual(create.call_args.kwargs["stripe_account"], "acct_salon")
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.no_show_payment_intent_id, "pi_ns_1")

    def test_without_the_owner_account_nothing_is_charged(self):
        """Senza account collegato l'addebito andrebbe alla piattaforma: non parte."""
        from apps.agenda.models import Appointment

        from .. import stripe_service

        SalonSettings.objects.filter(salon=self.salon).update(stripe_account_id="")
        appointment = Appointment.objects.select_related("salon", "client").get(pk=self.appointment.pk)
        with patch("stripe.PaymentIntent.create") as create, patch("stripe.Customer.create") as customer:
            with self.assertRaises(HttpError) as caught:
                stripe_service.charge_full_amount(appointment)
        self.assertEqual(caught.exception.status_code, 503)
        create.assert_not_called()
        customer.assert_not_called()

    def test_only_no_show_appointments_can_be_charged(self):
        from .. import stripe_service

        self.appointment.status = "confirmed"
        self.appointment.save(update_fields=["status"])
        with patch("stripe.PaymentIntent.create") as create:
            with self.assertRaises(HttpError) as caught:
                stripe_service.charge_full_amount(self.appointment)
        self.assertEqual(caught.exception.status_code, 400)
        create.assert_not_called()


class NoShowAmountTests(TestCase):
    """L'importo comunicato deve essere quello chiesto alla carta."""

    def setUp(self):
        from django.utils import timezone

        from apps.agenda.models import Appointment, AppointmentService
        from apps.catalog.models import Service, ServiceCategory
        from apps.staff.models import Operator

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        SalonSettings.objects.create(salon=self.salon, stripe_account_id="acct_salon", stripe_charges_enabled=True)
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", last_name="Ricci", phone="+393331112222",
            consents={"card_charge": True}, stripe_customer_id="cus_1",
            stripe_payment_method_id="pm_1", stripe_account_id="acct_salon",
        )
        operator = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="Bianchi")
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Colore")
        service = Service.objects.create(
            salon=self.salon, category=category, name_it="Colore",
            duration_min=60, price=Decimal("100.00"),
        )
        self.appointment = Appointment.objects.create(
            salon=self.salon, client=self.client_obj, operator=operator,
            start=timezone.now() - timezone.timedelta(hours=3), status="no_show",
            deposit_status="forfeited", deposit_amount=Decimal("30.00"),
        )
        AppointmentService.objects.create(
            appointment=self.appointment, service=service, operator=operator,
            duration_min=60, price=Decimal("100.00"),
        )

    @override_settings(STRIPE_SECRET_KEY="sk_test")
    def test_the_charge_and_the_reported_amount_are_the_same(self):
        from apps.accounts.models import Membership, User
        from apps.core.models import ActivityLog

        user = User.objects.create_user(email="anna@parlour.it", password="segretissima")
        Membership.objects.create(user=user, salon=self.salon, is_owner=True)
        token = create_staff_tokens(user, self.salon)["access"]
        with patch("stripe.PaymentIntent.create", return_value={"id": "pi_ns"}) as create:
            response = self.client.post(
                f"/api/sales/appointments/{self.appointment.id}/charge-no-show",
                "{}",
                content_type="application/json",
                HTTP_AUTHORIZATION=f"Bearer {token}",
            )
        self.assertEqual(response.status_code, 200, response.content)
        # 100 € di servizio meno i 30 già trattenuti: 70, ovunque.
        self.assertEqual(create.call_args.kwargs["amount"], 7000)
        self.assertEqual(Decimal(response.json()["amount"]), Decimal("70.00"))
        logged = ActivityLog.objects.get(salon=self.salon, type="sale.no_show_charged")
        self.assertEqual(Decimal(logged.payload["amount"]), Decimal("70.00"))

    @override_settings(STRIPE_SECRET_KEY="sk_test")
    def test_a_partly_refunded_deposit_no_longer_covers_the_whole_charge(self):
        """Con 10 € già restituiti su 30, in cassa ne restano 20: l'addebito
        deve scendere di 20, non di 30, altrimenti il salone ci perde 10."""
        from .. import stripe_service

        self.appointment.deposit_refunded_amount = Decimal("10.00")
        self.appointment.save(update_fields=["deposit_refunded_amount"])
        self.assertEqual(
            stripe_service.no_show_charge_amount(self.appointment), Decimal("80.00")
        )

    @override_settings(STRIPE_SECRET_KEY="sk_test")
    def test_the_no_show_charge_becomes_money_in_the_till(self):
        """Prima restava solo una riga nel registro: riepilogo e KPI a zero."""
        from apps.accounts.models import Membership, User

        user = User.objects.create_user(email="ada@parlour.it", password="segretissima")
        Membership.objects.create(user=user, salon=self.salon, is_owner=True)
        token = create_staff_tokens(user, self.salon)["access"]
        with patch("stripe.PaymentIntent.create", return_value={"id": "pi_ns"}):
            response = self.client.post(
                f"/api/sales/appointments/{self.appointment.id}/charge-no-show",
                "{}",
                content_type="application/json",
                HTTP_AUTHORIZATION=f"Bearer {token}",
            )
        self.assertEqual(response.status_code, 200, response.content)
        sale = Sale.objects.get(appointment=self.appointment)
        self.assertEqual(sale.total, Decimal("70.00"))
        self.assertEqual(sale.payments.get().method, "card")
        self.assertEqual(today_summary(self.salon)["cash_in"], Decimal("70.00"))


@override_settings(STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="whsec_platform")
class NoShowEventsTests(StripeTestBase):
    """La visita mancata da 100 €, con la carta salvata sull'account del salone."""

    def setUp(self):
        super().setUp()
        self.connect_stripe()
        Client.objects.filter(pk=self.client_obj.pk).update(
            consents={"card_charge": True}, stripe_customer_id="cus_1", stripe_payment_method_id="pm_1",
            stripe_account_id="acct_salon",
        )
        self.appointment = self.make_appointment(
            deposit_status="none", deposit_amount=Decimal("0"), status="no_show",
        )

    def _charge(self):
        return self.client.post(
            f"/api/sales/appointments/{self.appointment.id}/charge-no-show", data="{}",
            content_type="application/json", **self.auth,
        )

    def _event(self, event_type, obj):
        res = self.post_event(event_payload(event_type, obj, account="acct_salon"))
        self.assertEqual(res.status_code, 200, res.content)

    def _charged(self):
        self._event("payment_intent.succeeded", {
            "id": "pi_ns", "object": "payment_intent", "amount": 10000, "amount_received": 10000,
            "metadata": self.metadata(kind="no_show"),
        })

    def _cash_in(self):
        return today_summary(self.salon)["cash_in"]

    def test_a_charge_whose_answer_got_lost_is_still_in_the_till(self):
        with patch("stripe.PaymentIntent.create", side_effect=stripe.APIConnectionError("timed out")) as create:
            self.assertEqual(self._charge().status_code, 400)
        create.assert_called_once()
        self._charged()
        self._charged()  # Stripe lo ripete
        self.assertEqual(Sale.objects.get().appointment, self.appointment)
        self.assertEqual(self._cash_in(), Decimal("100.00"))
        self.assertEqual(self._charge().status_code, 409)

    def test_the_event_of_a_charge_already_in_the_till_adds_nothing(self):
        with patch("stripe.PaymentIntent.create", return_value={"id": "pi_ns"}):
            self.assertEqual(self._charge().status_code, 200)
        self._charged()
        self.assertEqual(Sale.objects.get().created_by, self.user)
        self.assertEqual(self._cash_in(), Decimal("100.00"))

    def test_a_charge_given_back_on_stripe_leaves_the_till(self):
        self._charged()
        self._event("refund.created", _refund("re_1", 4000, "pi_ns", status="pending"))
        self.assertEqual(self._cash_in(), Decimal("100.00"))  # non ancora tornati alla cliente
        self._event("refund.updated", _refund("re_1", 4000, "pi_ns"))
        self._event("refund.created", _refund("re_1", 4000, "pi_ns", status="pending"))  # in ritardo
        self._event("charge.refunded", {"id": "ch_1", "payment_intent": "pi_ns", "amount_refunded": 4000})
        self.assertEqual(self._cash_in(), Decimal("60.00"))
        self._event("refund.created", _refund("re_2", 6000, "pi_ns"))
        self.assertEqual(self._cash_in(), Decimal("0.00"))
        # Il secondo non riesce: quei soldi sono ancora al salone.
        self._event("refund.failed", _refund("re_2", 6000, "pi_ns", status="failed"))
        self.assertEqual(self._cash_in(), Decimal("60.00"))
        self.assertEqual(SaleRefund.objects.get().sale, Sale.objects.get())
        self.assertEqual(
            list(ActivityLog.objects.filter(type="sale.no_show_refunded").order_by("id")
                 .values_list("summary", "location_id")),
            [(f"Addebito no-show: restituiti in tutto € {total} — Sofia Ricci", self.appointment.location_id)
             for total in ("40.00", "100.00", "40.00")],
        )

    def test_a_refund_told_before_its_charge_is_not_lost(self):
        """Stripe non garantisce l'ordine: la visita ha già l'addebito, la vendita arriva dopo."""
        type(self.appointment).objects.filter(pk=self.appointment.pk).update(no_show_payment_intent_id="pi_ns")
        self._event("charge.refunded", {"id": "ch_1", "payment_intent": "pi_ns", "amount_refunded": 10000})
        self._charged()
        self.assertEqual(self._cash_in(), Decimal("0.00"))
