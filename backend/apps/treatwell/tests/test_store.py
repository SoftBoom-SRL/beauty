"""I passi del lavoro col plugin sul database (`store.py`), uno per uno."""

import datetime as dt
import functools
from unittest import mock

from django.utils import timezone

from apps.agenda.models import Appointment
from apps.treatwell import inbound, outbound, pairing, store
from apps.treatwell.models import TreatwellAppointment, TreatwellConnection, TreatwellOp
from common.testing import aware

from .base import KEY, TreatwellTestBase, tw_appointment
from .test_connections import MARE_KEY, TwoLocationsTestBase


def _open(key):
    """Il lavoro sul database di chi si presenta con questa chiave, un passo per volta.

    Si chiama la funzione che sta sotto `database_sync_to_async`: quella, uscendo dal
    suo thread, chiude la connessione, e con lei la transazione del test.
    """
    opened, _ = store.open_store.func(key)

    class Steps:
        def __getattr__(self, name):
            return functools.partial(vars(store.Store)[name].func, opened)
    return Steps()


class KeyTests(TreatwellTestBase):
    """06-11: la chiave si controllava al saluto, e «Scollega il plugin» non fermava chi era già in linea."""

    def test_every_step_checks_the_key(self):
        db = _open(KEY)
        pairing.disconnect(self.salon, None)
        steps = {
            "load": (), "check_venue": (27405,), "all_well": (), "apply": ([tw_appointment(9001, date=self.day)], []),
            "unknown_customers": ([5001],), "missing": ([], self.day, self.day), "save_catalog": ({},), "match_catalog": ({},),
            "import_catalog": ({},), "import_customers": ([{"id": 1, "full_name": "Carla Neri"}],), "claim": (),
            "touched_since": (timezone.now(),), "not_there_yet": (), "take_request": (), "request_done": ({},),
        }
        for name, args in steps.items():
            with self.subTest(name), self.assertRaises(store.Revoked):
                getattr(db, name)(*args)
        for name, kwargs in {
            "save": {"cursor": "x"}, "presence": {"online": True}, "trouble": {"error": "x", "login_lost": False},
            "align": {"appointment_ids": [1], "retry_failed": False}, "request_not_done": {"ask": {}, "error": "x", "waiting": False},
        }.items():
            with self.subTest(name), self.assertRaises(store.Revoked):
                getattr(db, name)(**kwargs)
        self.assertFalse(Appointment.objects.filter(salon=self.salon).exists())
        self.conn.refresh_from_db()
        self.assertEqual((self.conn.online, self.conn.cursor), (False, ""))


class PanelTests(TreatwellTestBase):
    """Che cosa resta scritto nel pannello quando il lavoro riprende."""

    def error_after(self, before, **fields):
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(last_error=before, **fields)
        _open(KEY).all_well()
        self.conn.refresh_from_db()
        return self.conn.last_error

    def test_a_passing_error_goes_away(self):
        self.assertEqual(self.error_after("Il gestionale esterno ha risposto 500"), "")
        self.assertTrue(self.conn.treatwell_logged_in)

    def test_what_waits_for_someone_stays(self):
        for error in (f"{inbound.UNMAPPED_PREFIX} Nora", f"{store.REQUEST_FAILED} (import): boom. Riprova dal pannello."):
            self.assertEqual(self.error_after(error), error)

    def test_a_passing_error_does_not_make_the_unmatched_ones_forgotten(self):
        """L'avviso è uno solo: l'errore passeggero copriva le operatrici non abbinate, e poi non c'era più niente."""
        self.assertEqual(self.error_after("boom", unmapped_staff=[55555]), f"{inbound.UNMAPPED_PREFIX} #55555")


class MissingTests(TwoLocationsTestBase):
    def link(self, tw_id, *, conn=None, location=None, day=None, status="confirmed", state="booked"):
        appt = self.book(self.anna, self.giulia, aware(day or self.day, 10), [(self.man60, 60, 0)])
        Appointment.objects.filter(pk=appt.pk).update(location=location or self.centro, status=status)
        TreatwellAppointment.objects.create(
            salon=self.salon, connection=(conn or self.conn).owner, treatwell_id=tw_id, appointment=appt, remote_start=appt.start, remote_state=state,
        )

    def test_only_live_visits_of_this_venue_in_the_days_that_were_read(self):
        """Quelle che la rilettura intera non ha riportato: là possono non esserci più."""
        self.link(1)
        self.link(2)
        self.link(3, status="cancelled")
        self.link(4, state="canceled")
        self.link(5, day=self.day + dt.timedelta(days=1))
        self.link(6, day=self.day - dt.timedelta(days=1))
        self.link(7, conn=self.sea, location=self.mare)
        missing = _open(KEY).missing({2}, self.day, self.day)
        self.assertEqual([row["id"] for row in missing], [1])

    def test_too_many_are_not_asked_one_by_one(self):
        for tw_id in (1, 2, 3):
            self.link(tw_id)
        with mock.patch.object(store, "MAX_MISSING", 2), self.assertLogs("youty.treatwell", "WARNING"):
            self.assertEqual(len(_open(KEY).missing(set(), self.day, self.day)), 2)


class QueueStepTests(TwoLocationsTestBase):
    def test_each_plugin_takes_only_its_own_work(self):
        self.book_here(self.centro, 10)
        at_sea = self.book_here(self.mare, 12)
        [op] = self.queued(at_sea)
        sea, centro = _open(MARE_KEY), _open(KEY)
        self.assertEqual(sea.claim()["id"], op.id)
        self.assertIsNone(sea.claim())
        self.assertIsNotNone(centro.claim())

    def test_the_visit_changed_while_it_was_being_written(self):
        """L'esito arriva, e la visita intanto si è spostata: si riparte da com'è adesso."""
        visit = self.book_here(self.centro, 10)
        db = _open(KEY)
        sent = db.claim()
        with self.captureOnCommitCallbacks(execute=True):
            visit.start = aware(self.day, 16)
            visit.save()
        self.assertEqual(self.queued(visit), [TreatwellOp.objects.get(pk=sent["id"])])
        item = sent["items"][0]
        wrote = tw_appointment(7001, date=item["date"], time=item["time"], duration=item["duration_min"], staff=item["staff_id"], service=item["service_id"])
        db.apply_result({"op_id": sent["id"], "ok": True, "appointments": [{**wrote, "order": item["order"]}]})
        self.assertEqual([op.kind for op in self.queued(visit)], ["move"])

    def test_realigning_tries_the_failed_ones_again(self):
        failed, missing = self.book_here(self.centro, 10), self.book_here(self.centro, 12)
        TreatwellOp.objects.filter(appointment=failed).update(status="failed")
        TreatwellOp.objects.filter(appointment=missing).delete()
        db = _open(KEY)
        self.assertEqual(sorted(db.not_there_yet()), [failed.pk, missing.pk])
        db.align([failed.pk, missing.pk], retry_failed=True)
        self.assertEqual([op.status for visit in (failed, missing) for op in self.queued(visit)], ["pending", "pending"])
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(writes_enabled=False)
        self.assertEqual(db.not_there_yet(), [])

    def test_a_visit_that_cannot_be_checked_does_not_stop_the_others(self):
        real, seen = outbound.reconcile_one, []

        def broken(conn, appointment_id, **kwargs):
            seen.append(appointment_id)
            if appointment_id == 1:
                raise ValueError("boom")
            return real(conn, appointment_id, **kwargs)

        with mock.patch.object(outbound, "reconcile_one", broken), self.assertLogs("youty.treatwell", "ERROR"):
            _open(KEY).align([1, 2], retry_failed=False)
        self.assertEqual(seen, [1, 2])


class PresenceTests(TreatwellTestBase):
    def test_the_plugin_introduces_itself(self):
        db = _open(KEY)
        db.presence(online=True, treatwell={"logged_in": True, "user": "u" * 300}, version="3.2.0")
        self.conn.refresh_from_db()
        self.assertEqual((self.conn.online, self.conn.treatwell_logged_in, self.conn.plugin_version), (True, True, "3.2.0"))
        self.assertEqual(len(self.conn.treatwell_user), 120)
        db.presence(online=True)   # un ping non dice niente del login
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.treatwell_logged_in)

    def test_a_wrong_key_opens_nothing(self):
        for key in ("ytw_sbagliata", "", None):
            self.assertEqual(store.open_store.func(key), (None, {}))
