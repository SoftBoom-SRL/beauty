"""`core.once`: un incasso mandato due volte si registra una volta sola."""

import datetime as dt
import threading

from django.db import connection
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone
from ninja.errors import HttpError

from common.schemas import SentOnceIn

from ..models import ActivityLog, Salon, SubmittedRequest
from ..once import purge_expired, record_once


class BillIn(SentOnceIn):
    amount: int = 50


class RecordOnceTests(TestCase):
    """03-17 della revisione del 22/12/2026. Come incasso fa una riga del registro attività."""

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")

    def send(self, kind="pos", salon=None, fails=False, **body):
        salon = salon or self.salon

        def write():
            row = ActivityLog.objects.create(salon=salon, type="prova", summary="Incasso")
            if fails:
                raise HttpError(422, "Giacenza insufficiente")
            return row

        return record_once(
            salon, kind, BillIn(**body), write, find=lambda pk: ActivityLog.objects.filter(pk=pk).first()
        )

    def recorded(self):
        return ActivityLog.objects.filter(type="prova").count()

    def test_the_same_request_twice_is_recorded_once(self):
        first = self.send(request_key="k1")
        self.assertEqual(self.send(request_key="k1").pk, first.pk)
        self.assertEqual(self.recorded(), 1)
        # un altro invio, un altro salone, e chi non manda la chiave: ognuno registra il suo
        other = Salon.objects.create(name="Altro", slug="altro")
        self.send(request_key="k2")
        self.send(request_key="k1", salon=other)
        self.send()
        self.send()
        self.assertEqual(self.recorded(), 5)

    def test_a_changed_bill_with_the_same_key_says_that_the_first_one_went_through(self):
        self.send(request_key="k1")
        for changed in ({"amount": 60}, {"kind": "top_up:1"}):
            with self.assertRaisesMessage(HttpError, "era già stato registrato") as caught:
                self.send(request_key="k1", **changed)
            self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.recorded(), 1)

    def test_a_payment_that_failed_can_be_sent_again(self):
        with self.assertRaises(HttpError):
            self.send(request_key="k1", fails=True)
        self.assertFalse(SubmittedRequest.objects.exists())
        self.send(request_key="k1")
        self.assertEqual(self.recorded(), 1)

    def test_a_payment_undone_meanwhile_is_not_given_back(self):
        self.send(request_key="k1").delete()
        with self.assertRaisesMessage(HttpError, "registrato e poi annullato"):
            self.send(request_key="k1")

    def test_old_keys_are_cleaned_up(self):
        self.send(request_key="k1")
        self.assertEqual(purge_expired(), 0)
        self.assertEqual(purge_expired(now=timezone.now() + dt.timedelta(days=8)), 1)


@skipUnlessDBFeature("has_select_for_update")
class SentTwiceTogetherTests(TransactionTestCase):
    """Su PostgreSQL: il secondo invio arriva mentre il primo sta ancora registrando."""

    def test_the_second_one_waits_and_gets_what_the_first_recorded(self):
        salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        writing, go = threading.Event(), threading.Event()
        got = []

        def write():
            row = ActivityLog.objects.create(salon=salon, type="prova", summary="Incasso")
            writing.set()
            go.wait(10)
            return row

        def send():
            try:
                got.append(record_once(
                    salon, "pos", BillIn(request_key="k1"), write, find=lambda pk: ActivityLog.objects.get(pk=pk)
                ).pk)
            except Exception as exc:  # noqa: BLE001 — il test lo riporta
                got.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=send) for _ in range(2)]
        threads[0].start()
        self.assertTrue(writing.wait(10))
        threads[1].start()
        threads[1].join(0.5)
        self.assertTrue(threads[1].is_alive())  # aspetta il primo
        go.set()
        for thread in threads:
            thread.join(10)
        row = ActivityLog.objects.get(type="prova")
        self.assertEqual(got, [row.pk, row.pk])
