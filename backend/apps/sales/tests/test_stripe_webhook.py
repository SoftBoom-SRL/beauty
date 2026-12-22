"""Webhook Stripe: firma e segreti, `metadata.kind`, importo, pagamenti doppi o senza appuntamento, carte salvate.

Caccia del 22/09: 05-02 (l'endpoint della piattaforma e quello Connect firmano
con segreti diversi), 02-07/03-02/05-08/18-01 (pagamento di un appuntamento
che non c'è più). Bug sospetti del 24/09: voce 8 (account della carta salvata),
voce 10 (pagamento orfano: la riga si prende sotto il lock del salone, il
rimborso parte fuori dalla transazione).
"""

import datetime as dt
from decimal import Decimal
from unittest.mock import patch

import stripe
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from apps.clients.models import Client
from apps.core.models import ActivityLog, Salon

from ..models import Sale
from .base import WEBHOOK_URL, FakeStripeHTTP, StripeTestBase, _refund, event_payload, sign


class StripeWebhookTests(TestCase):
    """Webhook Stripe: firma obbligatoria, `metadata.kind` rispettato, idempotente, importo verificato."""

    URL = "/api/sales/stripe/webhook"

    def setUp(self):
        from django.utils import timezone

        from apps.agenda.models import Appointment
        from apps.staff.models import Operator

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", last_name="Ricci", phone="+393331112222"
        )
        operator = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="Bianchi")
        self.appointment = Appointment.objects.create(
            salon=self.salon,
            client=self.client_obj,
            operator=operator,
            start=timezone.now() + timezone.timedelta(days=2),
            deposit_status="required",
            deposit_amount=Decimal("15.00"),
            # Caparra con scadenza in corso: il pagamento deve spegnerla.
            deposit_due_at=timezone.now() + timezone.timedelta(minutes=30),
        )

    def _event(self, kind, amount=1500, intent="pi_1"):
        return {
            "type": "payment_intent.succeeded",
            "data": {
                "object": {
                    "id": intent,
                    "amount": amount,
                    "amount_received": amount,
                    "metadata": {"appointment_id": str(self.appointment.id), "kind": kind},
                }
            },
        }

    def _post(self, event):
        import json

        with patch("stripe.Webhook.construct_event", return_value=event):
            return self.client.post(
                self.URL, data=json.dumps(event), content_type="application/json",
                HTTP_STRIPE_SIGNATURE="t=1,v1=abc",
            )

    @override_settings(STRIPE_WEBHOOK_SECRET="")
    def test_unsigned_webhook_refused_without_secret(self):
        import json

        res = self.client.post(self.URL, data=json.dumps(self._event("deposit")), content_type="application/json")
        self.assertEqual(res.status_code, 503)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_status, "required")

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_test")
    def test_bad_signature_rejected(self):
        import json

        with patch("stripe.Webhook.construct_event", side_effect=ValueError("bad payload")):
            res = self.client.post(
                self.URL, data=json.dumps(self._event("deposit")), content_type="application/json",
                HTTP_STRIPE_SIGNATURE="t=1,v1=wrong",
            )
        self.assertEqual(res.status_code, 400)

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_test")
    def test_deposit_intent_marks_paid_once(self):
        self.assertEqual(self._post(self._event("deposit")).status_code, 200)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_status, "paid")
        self.assertEqual(self.appointment.deposit_payment_intent_id, "pi_1")
        # Caparra arrivata: niente più conto alla rovescia in dashboard, e
        # nessun rilascio automatico del posto.
        self.assertIsNone(self.appointment.deposit_due_at)
        # Stripe può reinviare lo stesso evento: nessun doppio log
        self.assertEqual(self._post(self._event("deposit")).status_code, 200)
        self.assertEqual(ActivityLog.objects.filter(salon=self.salon, type="deposit.paid").count(), 1)

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_test")
    def test_no_show_intent_does_not_pay_the_deposit(self):
        self.appointment.deposit_status = "forfeited"
        self.appointment.save(update_fields=["deposit_status"])
        self.assertEqual(self._post(self._event("no_show", amount=5000, intent="pi_ns")).status_code, 200)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_status, "forfeited")
        self.assertEqual(self.appointment.no_show_payment_intent_id, "pi_ns")
        self.assertFalse(ActivityLog.objects.filter(salon=self.salon, type="deposit.paid").exists())

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_test")
    def test_insufficient_amount_is_not_accepted(self):
        self.assertEqual(self._post(self._event("deposit", amount=500)).status_code, 200)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_status, "required")
        self.assertTrue(ActivityLog.objects.filter(salon=self.salon, type="deposit.payment_mismatch").exists())


class DuplicateDepositPaymentTests(TestCase):
    """Due link di pagamento aperti sulla stessa caparra."""

    def setUp(self):
        from django.utils import timezone

        from apps.agenda.models import Appointment
        from apps.staff.models import Operator

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", last_name="Ricci", phone="+393331112222"
        )
        operator = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="Bianchi")
        self.appointment = Appointment.objects.create(
            salon=self.salon, client=self.client_obj, operator=operator,
            start=timezone.now() + timezone.timedelta(days=2),
            deposit_status="required", deposit_amount=Decimal("30.00"),
        )

    @override_settings(STRIPE_SECRET_KEY="sk_test")
    def test_a_resend_closes_the_previous_checkout_session(self):
        from unittest.mock import Mock

        from apps.agenda.models import Appointment
        from apps.core.models import SalonSettings

        from .. import stripe_service

        SalonSettings.objects.create(salon=self.salon, stripe_account_id="acct_salon", stripe_charges_enabled=True)
        self.appointment = Appointment.objects.select_related("salon", "client").get(pk=self.appointment.pk)
        stripe = Mock()
        stripe.checkout.Session.create.side_effect = [
            {"id": "cs_1", "url": "https://checkout.test/1"},
            {"id": "cs_2", "url": "https://checkout.test/2"},
        ]
        with patch.object(stripe_service, "_client", return_value=stripe):
            stripe_service.ensure_deposit_link(self.appointment)
            self.appointment.refresh_from_db()
            self.assertEqual(self.appointment.deposit_checkout_session_id, "cs_1")
            stripe_service.ensure_deposit_link(self.appointment, resend=True)
        stripe.checkout.Session.expire.assert_called_once_with("cs_1", stripe_account="acct_salon")
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_checkout_session_id, "cs_2")

    @override_settings(STRIPE_SECRET_KEY="sk_test")
    def test_a_second_payment_is_refunded_and_written_down(self):
        from unittest.mock import Mock

        from apps.core.models import ActivityLog

        from ..stripe_webhooks import on_payment_intent_succeeded

        metadata = {
            "appointment_id": str(self.appointment.id),
            "salon_id": str(self.salon.id),
            "kind": "deposit",
        }
        on_payment_intent_succeeded({"id": "pi_first", "amount_received": 3000}, metadata)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_status, "paid")
        self.assertEqual(self.appointment.deposit_payment_intent_id, "pi_first")

        stripe = Mock()
        stripe.Refund.create.return_value = {"id": "re_dup", "status": "succeeded"}
        with patch("apps.sales.stripe_service._client", return_value=stripe):
            on_payment_intent_succeeded({"id": "pi_second", "amount_received": 3000}, metadata)
        stripe.Refund.create.assert_called_once()
        self.assertEqual(stripe.Refund.create.call_args.kwargs["payment_intent"], "pi_second")
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_payment_intent_id, "pi_first")
        self.assertTrue(
            ActivityLog.objects.filter(salon=self.salon, type="deposit.duplicate_payment").exists()
        )


class DepositPaidEventTests(StripeTestBase):
    """Bug sospetto 2 (24/09): `deposit.paid` ha la stessa forma online e al banco."""

    def test_the_webhook_and_the_counter_tell_yourang_the_same_things(self):
        from apps.agenda.services.deposit_holds import mark_deposit_cashed
        from apps.core.models import OutboxEvent

        from ..stripe_webhooks import on_payment_intent_succeeded

        Client.objects.filter(pk=self.client_obj.pk).update(whatsapp_reminders=False, wa=False)
        on_payment_intent_succeeded({"id": "pi_1", "amount_received": 3000}, self.metadata())
        at_the_counter = self.make_appointment()
        mark_deposit_cashed(at_the_counter, method="cash")

        def payload(appointment):
            return OutboxEvent.objects.get(
                event_type="deposit.paid", payload__appointment_id=appointment.id
            ).payload

        online, cashed = payload(self.appointment), payload(at_the_counter)
        self.assertEqual(set(online), set(cashed))
        # le preferenze della cliente arrivano anche col pagamento online
        self.assertIs(online["whatsapp_reminders"], False)
        self.assertIs(online["wa"], False)
        self.assertEqual(online["services"][0]["id"], self.service.id)
        # e l'importo anche con l'incasso al banco
        self.assertEqual((online["amount"], cashed["amount"]), ("30.00", "30.00"))


class GhostDepositEvents:
    """Eventi Stripe della caparra di un appuntamento che non c'è più (`self.salon`)."""

    def _ghost_event(self, event_type="payment_intent.succeeded", *, account="", event_id="evt_1"):
        metadata = {"appointment_id": "999999", "salon_id": str(self.salon.id), "kind": "deposit"}
        if event_type == "payment_intent.succeeded":
            obj = {"id": "pi_ghost", "object": "payment_intent", "amount": 2000, "amount_received": 2000,
                   "metadata": metadata}
        else:
            obj = {"id": "cs_ghost", "object": "checkout.session", "payment_status": "paid",
                   "payment_intent": "pi_ghost", "amount_total": 2000, "metadata": metadata}
        return event_payload(event_type, obj, account=account, event_id=event_id)


@override_settings(STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="whsec_platform")
class OrphanPaymentTests(GhostDepositEvents, StripeTestBase):
    """Pagamento di un appuntamento cancellato («Torna indietro»): rimborso e traccia."""

    def test_the_payment_is_refunded_and_written_down(self):
        http = self.fake([("POST", "/v1/refunds", _refund("re_ghost", 2000, "pi_ghost"))])
        self.assertEqual(self.post_event(self._ghost_event()).status_code, 200)
        self.assertEqual(http.calls_to("/v1/refunds")[0]["data"]["payment_intent"], "pi_ghost")
        log = ActivityLog.objects.get(salon=self.salon, type="deposit.orphan_payment")
        self.assertEqual(log.payload["refund_id"], "re_ghost")
        self.assertEqual(log.payload["appointment_id"], "999999")
        self.assertEqual(Sale.objects.count(), 0)

    def test_intent_and_session_events_refund_and_log_once(self):
        http = self.fake([("POST", "/v1/refunds", _refund("re_ghost", 2000, "pi_ghost"))])
        self.post_event(self._ghost_event())
        self.post_event(self._ghost_event("checkout.session.completed", event_id="evt_2"))
        self.assertEqual(len(http.calls_to("/v1/refunds")), 1)
        self.assertEqual(ActivityLog.objects.filter(type="deposit.orphan_payment").count(), 1)

    def test_an_event_from_a_foreign_account_is_left_alone(self):
        http = self.fake([("POST", "/v1/refunds", _refund("re_ghost", 2000, "pi_ghost"))])
        self.assertEqual(self.post_event(self._ghost_event(account="acct_estraneo")).status_code, 200)
        self.assertEqual(http.calls_to("/v1/refunds"), [])
        self.assertFalse(ActivityLog.objects.filter(type="deposit.orphan_payment").exists())


@override_settings(STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="whsec_platform")
class OrphanRefundOutsideTheTransactionTests(GhostDepositEvents, TransactionTestCase):
    """Bug sospetti del 24/09, voce 10: una riga sola, e Stripe fuori dalla transazione.

    Intent e sessione arrivano quasi insieme. La riga del registro si prende
    subito, sotto il lock del salone, con l'esito «in corso»; il rimborso parte
    dopo, fuori da ogni transazione, e la riga prende l'esito vero. Tenere il
    lock durante la chiamata a Stripe fermava l'agenda del salone per tutto il
    tempo della risposta. `TransactionTestCase` perché in un `TestCase` si è
    sempre dentro un blocco atomico.

    Una riga rimasta «in corso» (worker ucciso fra la presa e l'esito) la
    riprende la consegna che la trova ferma da più di dieci minuti: senza,
    i ritentativi di Stripe la trovavano ed uscivano, e la cliente restava
    senza rimborso. L'istante della presa sta nel payload, e i test lo
    scrivono: niente attese.
    """

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.addCleanup(setattr, stripe, "default_http_client", stripe.default_http_client)

    def _fake(self, routes):
        stripe.default_http_client = FakeStripeHTTP(routes)
        return stripe.default_http_client

    def _post_event(self, payload):
        return self.client.post(
            WEBHOOK_URL, data=payload, content_type="application/json",
            HTTP_STRIPE_SIGNATURE=sign(payload, "whsec_platform"),
        )

    RETRY_LATER = "Rimborso della caparra in corso: riprova tra poco"

    def test_the_second_delivery_finds_the_row_while_stripe_answers(self):
        from .. import stripe_service

        session = self._ghost_event("checkout.session.completed", event_id="evt_2")
        real_refund = stripe_service.refund_payment_intent
        seen = {}

        def refund_while_the_session_arrives(*args, **kwargs):
            if not seen:
                seen["in_atomic_block"] = connection.in_atomic_block
                seen["rows"] = list(
                    ActivityLog.objects.filter(type="deposit.orphan_payment").values_list("summary", "payload")
                )
                seen["session"] = self._post_event(session)  # la sessione arriva mentre Stripe risponde
            return real_refund(*args, **kwargs)

        http = self._fake([("POST", "/v1/refunds", _refund("re_ghost", 2000, "pi_ghost"))])
        with patch("apps.sales.stripe_service.refund_payment_intent",
                   side_effect=refund_while_the_session_arrives) as refunds:
            self.assertEqual(self._post_event(self._ghost_event()).status_code, 200)
            # Ripetuta da Stripe più tardi, la sessione trova l'esito: 200, e niente da fare.
            again = self._post_event(session)
        self.assertIs(seen["in_atomic_block"], False)
        # Durante la chiamata la riga c'era già, «in corso»: la sessione ha ricevuto
        # 503, così Stripe la ripete invece di darla per consegnata.
        [(summary, payload)] = seen["rows"]
        self.assertEqual(summary, "Caparra pagata per un appuntamento che non esiste più: rimborso in corso")
        self.assertEqual((payload["refund_status"], payload["refund_id"]), ("in_progress", ""))
        self.assertEqual(seen["session"].status_code, 503, seen["session"].content)
        self.assertEqual(seen["session"].json()["detail"], self.RETRY_LATER)
        self.assertEqual(again.status_code, 200, again.content)
        refunds.assert_called_once()
        self.assertEqual(len(http.calls_to("/v1/refunds")), 1)
        # Poi la stessa riga, con l'esito vero e i campi di sempre.
        log = ActivityLog.objects.get(salon=self.salon, type="deposit.orphan_payment")
        self.assertEqual(log.summary, "Caparra pagata per un appuntamento che non esiste più: rimborsata")
        self.assertEqual(log.payload, {
            "appointment_id": "999999", "payment_intent_id": "pi_ghost", "amount_cents": 2000,
            "refund_id": "re_ghost", "refund_status": "succeeded", "account": "",
        })

    def _stuck_claim(self, *, minutes_ago, with_instant=True):
        """Riga «in corso» di una consegna presa `minutes_ago` minuti fa e mai conclusa.

        Senza `with_instant` il payload non ha `claimed_at`, e conta l'ora di
        creazione della riga.
        """
        claimed_at = timezone.now() - dt.timedelta(minutes=minutes_ago)
        payload = {
            "appointment_id": "999999", "payment_intent_id": "pi_ghost", "amount_cents": 2000,
            "refund_id": "", "refund_status": "in_progress", "account": "",
        }
        if with_instant:
            payload["claimed_at"] = claimed_at.isoformat()
        log = ActivityLog.objects.create(
            salon=self.salon, type="deposit.orphan_payment", payload=payload,
            summary="Caparra pagata per un appuntamento che non esiste più: rimborso in corso",
        )
        if not with_instant:
            ActivityLog.objects.filter(pk=log.pk).update(created_at=claimed_at)
        return log

    def assertRefunded(self, log):
        log.refresh_from_db()
        self.assertEqual(log.summary, "Caparra pagata per un appuntamento che non esiste più: rimborsata")
        self.assertEqual(log.payload, {
            "appointment_id": "999999", "payment_intent_id": "pi_ghost", "amount_cents": 2000,
            "refund_id": "re_ghost", "refund_status": "succeeded", "account": "",
        })
        self.assertEqual(ActivityLog.objects.filter(type="deposit.orphan_payment").count(), 1)

    def test_a_claim_stuck_for_more_than_ten_minutes_is_taken_over(self):
        log = self._stuck_claim(minutes_ago=11)
        http = self._fake([("POST", "/v1/refunds", _refund("re_ghost", 2000, "pi_ghost"))])
        self.assertEqual(self._post_event(self._ghost_event()).status_code, 200)
        calls = http.calls_to("/v1/refunds")
        self.assertEqual(len(calls), 1)
        # La stessa chiave della prima consegna: se quel rimborso era partito, Stripe lo ridà.
        self.assertEqual(calls[0]["headers"].get("Idempotency-Key"), f"orphan-deposit-{self.salon.id}-pi_ghost")
        self.assertRefunded(log)

    def test_a_claim_without_its_instant_counts_from_the_row(self):
        log = self._stuck_claim(minutes_ago=11, with_instant=False)
        http = self._fake([("POST", "/v1/refunds", _refund("re_ghost", 2000, "pi_ghost"))])
        self.assertEqual(self._post_event(self._ghost_event()).status_code, 200)
        self.assertEqual(len(http.calls_to("/v1/refunds")), 1)
        self.assertRefunded(log)

    def test_a_fresh_claim_is_left_to_its_delivery_and_stripe_is_asked_to_retry(self):
        # Con un 200 Stripe dava la consegna per buona e non la ripeteva più: se
        # la presa era di un worker che poi moriva, il rimborso non ripartiva.
        log = self._stuck_claim(minutes_ago=5)
        before = (log.summary, log.payload)
        http = self._fake([("POST", "/v1/refunds", _refund("re_ghost", 2000, "pi_ghost"))])
        res = self._post_event(self._ghost_event())
        self.assertEqual(res.status_code, 503, res.content)
        self.assertEqual(res.json()["detail"], self.RETRY_LATER)
        self.assertEqual(http.calls_to("/v1/refunds"), [])
        log.refresh_from_db()
        self.assertEqual((log.summary, log.payload), before)
        self.assertEqual(ActivityLog.objects.count(), 1)

    def test_a_row_with_its_outcome_answers_200_and_does_nothing(self):
        log = self._stuck_claim(minutes_ago=30)
        ActivityLog.objects.filter(pk=log.pk).update(
            summary="Caparra pagata per un appuntamento che non esiste più: rimborsata",
            payload={**log.payload, "refund_id": "re_ghost", "refund_status": "succeeded"},
        )
        log.refresh_from_db()
        before = (log.summary, log.payload)
        http = self._fake([("POST", "/v1/refunds", _refund("re_ghost", 2000, "pi_ghost"))])
        self.assertEqual(self._post_event(self._ghost_event()).status_code, 200)
        self.assertEqual(http.calls_to("/v1/refunds"), [])
        log.refresh_from_db()
        self.assertEqual((log.summary, log.payload), before)

    def test_two_deliveries_on_the_same_stuck_claim_call_stripe_once(self):
        from .. import stripe_service

        log = self._stuck_claim(minutes_ago=11)
        session = self._ghost_event("checkout.session.completed", event_id="evt_2")
        real_refund = stripe_service.refund_payment_intent
        seen = {}

        def refund_while_the_session_arrives(*args, **kwargs):
            if not seen:
                seen["in_atomic_block"] = connection.in_atomic_block
                seen["session"] = self._post_event(session)  # l'altro ritentativo, mentre Stripe risponde
            return real_refund(*args, **kwargs)

        http = self._fake([("POST", "/v1/refunds", _refund("re_ghost", 2000, "pi_ghost"))])
        with patch("apps.sales.stripe_service.refund_payment_intent",
                   side_effect=refund_while_the_session_arrives) as refunds:
            self.assertEqual(self._post_event(self._ghost_event()).status_code, 200)
            again = self._post_event(session)
        # L'altro ritentativo trova la presa appena rinnovata: 503, e dopo l'esito 200.
        self.assertEqual(seen["session"].status_code, 503, seen["session"].content)
        self.assertEqual(again.status_code, 200, again.content)
        refunds.assert_called_once()
        self.assertIs(seen["in_atomic_block"], False)
        self.assertEqual(len(http.calls_to("/v1/refunds")), 1)
        self.assertRefunded(log)

    def test_the_row_does_not_stay_in_progress_if_the_call_blows_up(self):
        # Il worker fermato a metà chiamata (timeout di gunicorn) arriva qui
        # come un'eccezione: la riga dice di controllare a mano, e la consegna
        # ripetuta da Stripe la trova ed esce.
        with patch("apps.sales.stripe_service.refund_payment_intent", side_effect=SystemExit(1)) as refunds:
            with self.assertRaises(SystemExit):
                self._post_event(self._ghost_event())
        refunds.assert_called_once()
        log = ActivityLog.objects.get(salon=self.salon, type="deposit.orphan_payment")
        self.assertEqual(log.summary, "Caparra pagata per un appuntamento che non esiste più: da rimborsare a mano su Stripe")
        self.assertEqual((log.payload["refund_id"], log.payload["refund_status"]), ("", ""))


@override_settings(STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="whsec_platform")
class UnowedDepositPaymentTests(StripeTestBase):
    """02-05 (revisione del 22/12/2026): una caparra che non copre più niente torna alla cliente.

    La visita è da 100 € con 30 € di caparra richiesta, sull'account del salone.
    """

    def setUp(self):
        super().setUp()
        self.connect_stripe()

    def _set_deposit(self, deposit_status, amount, **fields):
        type(self.appointment).objects.filter(pk=self.appointment.pk).update(
            deposit_status=deposit_status, deposit_amount=Decimal(amount), **fields,
        )

    def _pay(self, cents, *, intent="pi_1"):
        """La cliente paga il link: Stripe manda il pagamento, poi la sessione."""
        payment = event_payload("payment_intent.succeeded", {
            "id": intent, "object": "payment_intent", "amount": cents, "amount_received": cents,
            "metadata": self.metadata(),
        }, account="acct_salon")
        session = event_payload("checkout.session.completed", {
            "id": f"cs_{intent}", "object": "checkout.session", "payment_status": "paid",
            "payment_intent": intent, "amount_total": cents, "metadata": self.metadata(),
        }, account="acct_salon", event_id="evt_2")
        for event in (payment, session):
            res = self.post_event(event)
            self.assertEqual(res.status_code, 200, res.content)
        self.appointment.refresh_from_db()

    def test_a_deposit_nobody_asks_for_anymore_goes_back(self):
        self._set_deposit("none", "0.00")
        http = self.fake([("POST", "/v1/refunds", _refund("re_1", 3000, "pi_1"))])
        self._pay(3000)
        [call] = http.calls_to("/v1/refunds")
        self.assertEqual(call["data"], {"payment_intent": "pi_1"})  # per intero
        self.assertEqual(call["headers"].get("Stripe-Account"), "acct_salon")
        self.assertEqual(self.appointment.deposit_status, "none")
        self.assertEqual(Sale.objects.count(), 0)
        log = ActivityLog.objects.get(type="deposit.payment_ignored")
        self.assertEqual(log.summary, "Caparra pagata quando non era più richiesta: rimborsata — Sofia Ricci")
        self.assertEqual(log.payload, {
            "appointment_id": self.appointment.id, "payment_intent_id": "pi_1", "amount_cents": 3000,
            "refund_id": "re_1", "refund_status": "succeeded", "account": "acct_salon",
        })

    def test_a_deposit_paid_in_part_goes_back_and_is_still_asked_for(self):
        due_at = timezone.now() + dt.timedelta(minutes=30)
        self._set_deposit("required", "70.00", deposit_due_at=due_at)
        http = self.fake([("POST", "/v1/refunds", _refund("re_1", 3000, "pi_1"))])
        self._pay(3000)
        self.assertEqual(len(http.calls_to("/v1/refunds")), 1)
        self.assertEqual((self.appointment.deposit_status, self.appointment.deposit_due_at), ("required", due_at))
        self.assertEqual(
            ActivityLog.objects.get(type="deposit.payment_mismatch").summary,
            "Caparra pagata solo in parte (€ 30.00 su € 70.00), non accettata: rimborsata — Sofia Ricci",
        )

    def test_a_payment_already_given_back_does_not_pay_the_deposit(self):
        """Fra le due consegne la caparra torna dovuta, e quei soldi non ci sono più."""
        from .. import stripe_service

        self._set_deposit("none", "0.00")
        real_refund = stripe_service.refund_payment_intent

        def refund_then_ask_again(*args, **kwargs):
            refund = real_refund(*args, **kwargs)
            self._set_deposit("required", "30.00")
            return refund

        self.fake([("POST", "/v1/refunds", _refund("re_1", 3000, "pi_1"))])
        with patch("apps.sales.stripe_service.refund_payment_intent", side_effect=refund_then_ask_again) as refund:
            self._pay(3000)
        refund.assert_called_once()
        self.assertEqual(self.appointment.deposit_status, "required")
        # Quella pagata dopo, invece, vale.
        self._pay(3000, intent="pi_2")
        self.assertEqual(
            (self.appointment.deposit_status, self.appointment.deposit_payment_intent_id), ("paid", "pi_2"),
        )

    def test_a_second_payment_is_given_back_once(self):
        self._pay(3000)
        http = self.fake([("POST", "/v1/refunds", _refund("re_2", 3000, "pi_2"))])
        self._pay(3000, intent="pi_2")
        self.assertEqual(len(http.calls_to("/v1/refunds")), 1)
        self.assertEqual(self.appointment.deposit_payment_intent_id, "pi_1")
        log = ActivityLog.objects.get(type="deposit.duplicate_payment")
        self.assertEqual(log.payload["already_paid_intent_id"], "pi_1")

    def test_an_old_row_does_not_pass_for_a_refund(self):
        """Quelle di prima dicevano solo che il pagamento era arrivato: rimandato da Stripe, ora torna indietro."""
        self._set_deposit("none", "0.00")
        ActivityLog.objects.create(
            salon=self.salon, type="deposit.payment_ignored", summary="Pagamento caparra ricevuto ma non atteso",
            payload={"appointment_id": self.appointment.id, "payment_intent_id": "pi_1"},
        )
        http = self.fake([("POST", "/v1/refunds", _refund("re_1", 3000, "pi_1"))])
        self._pay(3000)
        self.assertEqual(len(http.calls_to("/v1/refunds")), 1)

    def test_a_refund_stripe_refuses_is_left_to_the_salon(self):
        self._set_deposit("none", "0.00")
        self.fake([("POST", "/v1/refunds", ({"error": {"message": "Saldo insufficiente"}}, 400))])
        self._pay(3000)
        self.assertEqual(
            ActivityLog.objects.get(type="deposit.payment_ignored").summary,
            "Caparra pagata quando non era più richiesta: da rimborsare a mano su Stripe — Sofia Ricci",
        )

    def test_the_payment_of_a_cancelled_visit_is_worth_what_arrived(self):
        """Con la caparra scesa a zero il rimborso riusciva, e la visita restava «da rimborsare»."""
        self._set_deposit("none", "0.00", status="cancelled")
        self.fake([("POST", "/v1/refunds", _refund("re_1", 3000, "pi_1"))])
        self._pay(3000)
        self.assertEqual(
            (self.appointment.deposit_status, self.appointment.deposit_amount), ("refunded", Decimal("30.00")),
        )


@override_settings(STRIPE_SECRET_KEY="sk_test_x")
class WebhookSecretsTests(StripeTestBase):
    """05-02: l'endpoint della piattaforma e quello Connect firmano con segreti diversi."""

    def _paid_event(self, **kw):
        return event_payload("payment_intent.succeeded", {
            "id": "pi_1", "object": "payment_intent", "amount": 3000, "amount_received": 3000,
            "metadata": self.metadata(),
        }, **kw)

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_platform", STRIPE_CONNECT_WEBHOOK_SECRET="whsec_connect")
    def test_an_event_signed_by_the_connect_endpoint_is_accepted(self):
        from apps.core.models import SalonSettings

        SalonSettings.objects.update_or_create(salon=self.salon, defaults={"stripe_account_id": "acct_salon"})
        res = self.post_event(self._paid_event(account="acct_salon"), secret="whsec_connect")
        self.assertEqual(res.status_code, 200, res.content)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_status, "paid")

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_platform", STRIPE_CONNECT_WEBHOOK_SECRET="whsec_connect")
    def test_the_platform_secret_keeps_working(self):
        self.assertEqual(self.post_event(self._paid_event(), secret="whsec_platform").status_code, 200)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_status, "paid")

    @override_settings(STRIPE_WEBHOOK_SECRET="", STRIPE_WEBHOOK_SECRETS=["whsec_old", "whsec_new"])
    def test_a_list_of_secrets_is_accepted_and_anything_else_refused(self):
        self.assertEqual(self.post_event(self._paid_event(), secret="whsec_other").status_code, 400)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_status, "required")
        self.assertEqual(self.post_event(self._paid_event(), secret="whsec_new").status_code, 200)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_status, "paid")

    @override_settings(STRIPE_WEBHOOK_SECRET="", STRIPE_CONNECT_WEBHOOK_SECRET="", STRIPE_WEBHOOK_SECRETS=[])
    def test_without_any_secret_the_webhook_is_refused(self):
        self.assertEqual(self.post_event(self._paid_event(), secret="whsec_x").status_code, 503)


@override_settings(STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="whsec_platform")
class SavedCardAccountTests(StripeTestBase):
    """Bug sospetti del 24/09, voce 8: la carta salvata porta salone e account, come i pagamenti.

    Il SetupIntent aveva nei metadata solo `client_id`: il filtro per salone
    del webhook non si applicava mai, e una carta salvata mentre il titolare
    collegava Stripe arrivava dall'account di prima e veniva scartata.
    """

    def _setup_intent_metadata(self):
        """I metadata che `create_setup_intent` manda davvero a Stripe."""
        from .. import stripe_service

        http = self.fake([
            ("POST", "/v1/customers", {"id": "cus_1", "object": "customer"}),
            ("POST", "/v1/setup_intents", {
                "id": "seti_1", "object": "setup_intent", "client_secret": "seti_1_secret_x",
            }),
        ])
        stripe_service.create_setup_intent(self.client_obj)
        sent = http.calls_to("/v1/setup_intents")[0]["data"]
        return {
            key[len("metadata["):-1]: value for key, value in sent.items() if key.startswith("metadata[")
        }

    def _card_saved(self, metadata, *, account=""):
        return self.post_event(event_payload("setup_intent.succeeded", {
            "id": "seti_1", "object": "setup_intent", "customer": "cus_1", "payment_method": "pm_1",
            "metadata": metadata,
        }, account=account))

    def test_the_setup_intent_carries_the_salon_and_the_signed_account(self):
        from .. import stripe_service

        self.connect_stripe()
        metadata = self._setup_intent_metadata()
        self.assertEqual(metadata.get("client_id"), str(self.client_obj.id))
        self.assertEqual(metadata.get("salon_id"), str(self.salon.id))
        self.assertTrue(stripe_service.account_token_matches(self.salon, metadata.get("acct", ""), "acct_salon"))

    def test_a_card_saved_while_the_owner_changes_account_is_kept(self):
        self.connect_stripe("acct_vecchio")
        metadata = self._setup_intent_metadata()  # sull'account di prima
        # Il titolare passa a un altro account prima che arrivi l'evento.
        self.connect_stripe("acct_nuovo")
        self.assertEqual(self._card_saved(metadata, account="acct_vecchio").status_code, 200)
        self.client_obj.refresh_from_db()
        self.assertEqual(self.client_obj.stripe_payment_method_id, "pm_1")
        # La carta vale sull'account dove è stata salvata.
        self.assertEqual(self.client_obj.stripe_account_id, "acct_vecchio")
        self.assertTrue(ActivityLog.objects.filter(salon=self.salon, type="client.card_saved").exists())

    def test_a_foreign_account_stays_out_even_with_a_copied_signature(self):
        self.connect_stripe()
        metadata = self._setup_intent_metadata()
        self.assertEqual(self._card_saved(metadata, account="acct_estraneo").status_code, 200)
        self.client_obj.refresh_from_db()
        self.assertEqual(self.client_obj.stripe_payment_method_id, "")
        self.assertFalse(ActivityLog.objects.filter(type="client.card_saved").exists())


@override_settings(
    STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="whsec_platform", STRIPE_CONNECT_CLIENT_ID="ca_ours",
)
class AccountRevokedTests(StripeTestBase):
    """Revoca di Stripe: dal pulsante «Scollega» o dalla dashboard Stripe del titolare."""

    def setUp(self):
        super().setUp()
        from apps.core.models import SalonSettings

        self.connect_stripe()
        SalonSettings.objects.filter(salon=self.salon).update(deposit_hold_minutes=60)
        self.salon.refresh_from_db()
        due = timezone.now() + dt.timedelta(minutes=40)
        from apps.agenda.models import Appointment

        Appointment.objects.filter(pk=self.appointment.pk).update(
            deposit_due_at=due, deposit_hold_until=due,
            deposit_payment_link="https://checkout.stripe.com/c/pay/cs_open",
            deposit_checkout_session_id="cs_open", deposit_stripe_account="acct_salon",
        )

    def _revoked(self, *, application="ca_ours", account="acct_salon"):
        return self.post_event(event_payload("account.application.deauthorized", {
            "id": application, "object": "application", "name": "Youty",
        }, account=account))

    def _account(self):
        from apps.core.models import SalonSettings

        return SalonSettings.objects.get(salon=self.salon).stripe_account_id

    def test_a_revocation_from_the_stripe_dashboard_disconnects_the_salon(self):
        from apps.agenda.services.deposit_holds import process_deposit_holds

        from .. import stripe_service

        self.assertEqual(self._revoked().status_code, 200)
        self.assertEqual(self._account(), "")
        self.salon.refresh_from_db()
        self.assertIsNone(self.salon.settings.stripe_connected_at)
        self.assertFalse(stripe_service.payments_enabled(self.salon))
        # La caparra resta da pagare, ma senza scadenza: un pagamento sul conto
        # del titolare non ci arriverebbe più, e lo slot si libererebbe da solo.
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.deposit_status, "required")
        self.assertIsNone(self.appointment.deposit_due_at)
        result = process_deposit_holds(self.salon, now=timezone.now() + dt.timedelta(hours=2))
        self.assertEqual(result["released"], 0)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.status, "confirmed")
        log = ActivityLog.objects.get(salon=self.salon, type="settings.stripe_disconnected")
        self.assertEqual(log.payload["source"], "stripe")
        self.assertEqual(log.payload["deposits_suspended"], 1)

    def test_another_application_or_an_unknown_account_changes_nothing(self):
        self.assertEqual(self._revoked(application="ca_altra").status_code, 200)
        self.assertEqual(self._revoked(account="acct_ignoto").status_code, 200)
        self.assertEqual(self._account(), "acct_salon")
        self.appointment.refresh_from_db()
        self.assertIsNotNone(self.appointment.deposit_due_at)
        self.assertFalse(ActivityLog.objects.filter(type="settings.stripe_disconnected").exists())

    def test_the_disconnect_button_closes_the_open_links_before_revoking(self):
        from .. import stripe_service

        http = self.fake([
            ("POST", "/v1/checkout/sessions/cs_open/expire", {"id": "cs_open", "object": "checkout.session"}),
            ("POST", "/oauth/deauthorize", {"stripe_user_id": "acct_salon"}),
        ])
        self.assertEqual(stripe_service.connect_disconnect(self.salon), 1)
        expire = http.calls_to("/v1/checkout/sessions/cs_open/expire")
        self.assertEqual(len(expire), 1)
        self.assertEqual(expire[0]["headers"].get("Stripe-Account"), "acct_salon")
        # prima si chiude il link, poi si revoca: dopo non avremmo più accesso
        urls = [c["url"] for c in http.calls]
        self.assertLess(
            next(i for i, u in enumerate(urls) if "/expire" in u),
            next(i for i, u in enumerate(urls) if "/oauth/deauthorize" in u),
        )
        self.assertEqual(self._account(), "")
        self.appointment.refresh_from_db()
        self.assertIsNone(self.appointment.deposit_due_at)
