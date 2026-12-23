"""Il lavoro col plugin in linea (`worker.py`): dopo un errore si riprende, e niente resta indietro."""

import asyncio
import datetime as dt
from unittest import mock

from asgiref.sync import sync_to_async
from django.db import OperationalError
from django.test import TransactionTestCase
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.agenda.models import Appointment
from apps.clients.models import Client
from apps.core.models import ActivityLog
from apps.integrations.voice import hash_key
from apps.staff.models import Operator
from apps.treatwell import mapping, pairing, services, store, worker
from apps.treatwell.models import TreatwellAppointment, TreatwellConnection, TreatwellOp
from common.testing import aware

from .fake_treatwell import GIULIA, MANICURE, MARTA, TT, VENUE, FakeTreatwell
from .test_consumer import SalonFixture

KEY = "ytw_chiave-a"
NO_LOGIN = {"error": "Serve il login al gestionale", "code": "NOT_LOGGED_IN"}
NO_ANSWER = {"error": "Il plugin non ha risposto in tempo", "code": "TIMEOUT"}
# La pagina di Treatwell non è riuscita a fare la chiamata: rete, o una risposta che il browser non fa leggere.
NOT_READABLE = {"error": "TypeError: Failed to fetch", "code": "CONTENT_ERROR"}


class WorkerTestBase(TransactionTestCase):
    def setUp(self):
        from apps.treatwell import signals

        signals._linked_cache.clear()
        self.a = SalonFixture("salone-a", KEY)
        self.day = timezone.localdate() + dt.timedelta(days=5)
        self.tw = FakeTreatwell()
        self.trouble = None   # quello che risponde il plugin invece di chiamare Treatwell
        self.worker = None
        self.patch(worker, NEWS_PAUSE=0.02, FIRST_REST=0.02, LONGEST_REST=0.05, IDLE=0.1)
        self.patch(store, REQUEST_PAUSE=dt.timedelta(0))

    def patch(self, module, **values):
        for name, value in values.items():
            patcher = mock.patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def call(self, method, path, query=None, body=None):
        await asyncio.sleep(0)
        return self.trouble or await self.tw.call(method, path, query, body)

    def conn(self) -> TreatwellConnection:
        return TreatwellConnection.objects.get(pk=self.a.conn.pk)

    def set(self, **fields):
        TreatwellConnection.objects.filter(pk=self.a.conn.pk).update(**fields)

    def ops(self):
        return list(TreatwellOp.objects.exclude(status="superseded").order_by("id").values_list("kind", "status", "attempts"))

    def visits(self, **filters):
        found = Appointment.objects.filter(salon=self.a.salon, **filters).order_by("start", "id")
        return [(timezone.localtime(a.start).strftime("%d %H:%M"), a.status) for a in found]

    def at(self, *times, status="confirmed"):
        return [(f"{self.day:%d} {time}", status) for time in times]

    async def start(self):
        self.worker = worker.Worker(self.call, store.Store(self.a.conn.pk, self.a.salon.pk, hash_key(KEY)))
        self.running = asyncio.ensure_future(self.worker.run())
        self.worker.login(VENUE)

    async def stop(self):
        self.worker.stop()
        await asyncio.wait_for(self.running, 5)

    async def until(self, condition, timeout=5):
        """Aspetta che `condition` (che legge il database) sia vera; intanto il lavoro va avanti."""
        deadline = asyncio.get_running_loop().time() + timeout
        while not await sync_to_async(condition)():
            if self.running.done():
                self.running.result()   # se si è fermato per un errore, è quello da mostrare
            self.assertLess(asyncio.get_running_loop().time(), deadline, "non è successo in tempo")
            await asyncio.sleep(0.01)

    async def settled(self):
        """Il lavoro ha finito un giro intero: tutto quello che c'era da fare è fatto."""
        await self.until(lambda: self.worker._well and not self.worker._behind and not self.worker._news)


class CatchingUpTests(WorkerTestBase):
    async def test_an_error_at_the_start_does_not_leave_the_link_dead(self):
        """06-04: un 500 sulla prima lettura, e per tutta la connessione non passava più niente."""
        self.tw.fail("GET", "staff_members", times=2)
        here = await sync_to_async(self.a.book_here)(self.day)
        self.tw.add(day=self.day, time="15:00", staff=GIULIA)
        await self.start()
        await self.until(lambda: self.visits() == self.at("10:00", "15:00") and self.ops() == [("book", "done", 1)])
        self.assertTrue(await sync_to_async(TreatwellAppointment.objects.filter(appointment=here).exists)())
        await self.until(lambda: self.conn().last_error == "")
        await self.stop()

    async def test_the_panel_says_why_it_is_not_working(self):
        self.tw.fail_on = ("GET", "staff_members")
        await self.start()
        await self.until(lambda: "500" in self.conn().last_error)
        self.tw.fail_on = None
        await self.until(lambda: self.conn().last_error == "")
        await self.stop()

    async def test_what_happened_while_the_channel_was_down_comes_in_when_it_is_back(self):
        """06-03: il canale cade e torna, e la prenotazione presa nel frattempo non arrivava mai."""
        await self.start()
        await self.settled()
        self.tw.add(day=self.day, time="12:00")   # nessuno la annuncia
        self.worker.login(VENUE)   # il plugin: «il canale è tornato»
        await self.until(lambda: self.visits() == self.at("12:00"))
        await self.stop()

    async def test_a_failed_recovery_is_tried_again_and_news_do_not_jump_over_the_gap(self):
        """06-03: il recupero prendeva un 500, e la prima novità dopo spostava il segno oltre il buco."""
        cursor = timezone.now() - dt.timedelta(minutes=30)
        await sync_to_async(self.set)(cursor=cursor.isoformat())
        self.tw.add(day=self.day, time="09:00")
        self.tw.fail_on = ("GET", "synch|appointments")
        await self.start()
        await self.until(lambda: "500" in self.conn().last_error)
        self.worker.tell(self.tw.packet(self.tw.add(day=self.day, time="16:00")))
        await asyncio.sleep(0.1)
        self.assertEqual(parse_datetime((await sync_to_async(self.conn)()).cursor), cursor)
        self.tw.fail_on = None
        await self.until(lambda: self.visits() == self.at("09:00", "16:00"))
        await self.until(lambda: parse_datetime(self.conn().cursor) > cursor)
        await self.stop()

    async def test_when_the_list_of_changes_does_not_work_the_whole_agenda_is_read(self):
        await sync_to_async(self.set)(cursor=timezone.now().isoformat())
        self.tw.add(day=self.day, time="09:00")
        self.tw.fail_on = ("GET", "synch")
        await self.start()
        await self.until(lambda: self.visits() == self.at("09:00"))
        await self.stop()

    async def test_the_page_that_cannot_read_the_changes_reads_the_whole_agenda(self):
        await sync_to_async(self.set)(cursor=timezone.now().isoformat())
        self.tw.add(day=self.day, time="09:00")
        self.tw.fail("GET", "synch", times=99, response=NOT_READABLE)
        await self.start()
        await self.until(lambda: self.visits() == self.at("09:00"))
        await self.stop()

    async def test_a_silent_channel_is_noticed_by_the_periodic_check(self):
        """06-01: ricaricata la scheda di Treatwell il canale moriva senza dirlo, e l'agenda restava indietro."""
        self.patch(worker, CHECK_UP=0.05)
        await self.start()
        await self.settled()
        self.tw.add(day=self.day, time="12:00")
        await self.until(lambda: self.visits() == self.at("12:00"))
        await self.stop()

    async def test_after_a_long_pause_the_cancelled_ones_are_looked_for_one_by_one(self):
        """Se Treatwell non elenca i disdetti, la visita disdetta a computer spento restava in agenda."""
        cancelled = self.tw.add(day=self.day, time="09:00")
        gone = self.tw.add(day=self.day, time="11:00")
        self.tw.add(day=self.day, time="14:00")
        await self.start()
        await self.until(lambda: self.visits() == self.at("09:00", "11:00", "14:00"))
        await self.stop()
        self.tw.edit(cancelled, state="canceled")
        del self.tw.appointments[gone]
        self.tw.hide_cancelled = True
        await sync_to_async(self.set)(cursor=(timezone.now() - dt.timedelta(hours=9)).isoformat())
        await self.start()
        await self.until(lambda: self.visits(status="confirmed") == self.at("14:00"))
        self.assertEqual(await sync_to_async(self.visits)(status="cancelled"), self.at("09:00", "11:00", status="cancelled"))
        await self.stop()

    async def one_that_cannot_be_read(self, response):
        hidden = self.tw.add(day=self.day, time="09:00")
        await self.start()
        await self.until(lambda: self.visits() == self.at("09:00"))
        await self.stop()
        del self.tw.appointments[hidden]
        self.tw.add(day=self.day, time="14:00")
        self.tw.fail("GET", rf"appointments/{hidden}\.json", times=99, response=response)
        await sync_to_async(self.set)(cursor=(timezone.now() - dt.timedelta(hours=9)).isoformat())
        await self.start()
        await self.until(lambda: self.visits() == self.at("09:00", "14:00"))
        await self.until(lambda: self.conn().last_error == "")
        await self.stop()

    async def test_one_that_cannot_be_read_does_not_keep_the_others_out(self):
        """Quello che manca dalla rilettura si chiede da solo: se dava sempre errore, l'agenda si fermava lì per sempre."""
        await self.one_that_cannot_be_read({"status": 500, "data": {}})

    async def test_nor_does_one_the_page_cannot_ask_for(self):
        await self.one_that_cannot_be_read(NOT_READABLE)

    async def test_a_stumble_while_looking_for_the_cancelled_ones_loses_nothing(self):
        cancelled = self.tw.add(day=self.day, time="09:00")
        await self.start()
        await self.until(lambda: self.visits() == self.at("09:00"))
        await self.stop()
        del self.tw.appointments[cancelled]
        self.tw.fail("GET", rf"appointments/{cancelled}\.json", times=2, response=NOT_READABLE)
        await sync_to_async(self.set)(cursor=(timezone.now() - dt.timedelta(hours=9)).isoformat())
        await self.start()
        await self.until(lambda: self.visits() == self.at("09:00", status="cancelled"))
        await self.stop()

    async def test_after_a_long_pause_shifts_and_staff_are_read_again_too(self):
        await self.start()
        await self.settled()
        await self.stop()
        old = await sync_to_async(self.conn)()
        reference = {**old.reference, "loaded_at": (timezone.now() - dt.timedelta(hours=5)).isoformat()}
        await sync_to_async(self.set)(reference=reference, cursor=(timezone.now() - dt.timedelta(hours=4)).isoformat())
        self.tw.staff.append({"id": 900, "first_name": "Sara", "last_name": "", "full_name": "Sara", "time_table": TT})
        await self.start()
        await self.until(lambda: "900" in self.conn().reference["staff"])
        await self.stop()


class NotAppliedTests(WorkerTestBase):
    """N. 3 della revisione del 23/12/2026: un errore del database, e la prenotazione restava fuori."""

    def broken(self, tw_id, times):
        from apps.treatwell import inbound

        real, left = inbound._Arrivals._create, [times]

        def create(arrivals, row, *args):
            if row.id == tw_id and left[0]:
                left[0] -= 1
                raise OperationalError("deadlock detected")
            return real(arrivals, row, *args)

        patcher = mock.patch.object(inbound._Arrivals, "_create", create)
        patcher.start()
        self.addCleanup(patcher.stop)
        return left

    async def test_a_stumble_of_the_database_is_tried_again(self):
        await self.start()
        await self.settled()
        new = self.tw.add(day=self.day, time="09:00")
        left = self.broken(new, 1)
        with self.assertLogs("youty.treatwell", "ERROR"):
            self.worker.tell(self.tw.packet(new, self.tw.add(day=self.day, time="16:00")))
            await self.until(lambda: self.visits() == self.at("09:00", "16:00"))
        self.assertEqual(left, [0])
        await self.until(lambda: self.conn().last_error == "")
        self.assertFalse(await sync_to_async(ActivityLog.objects.filter(type="treatwell.not_applied").exists)())
        await self.stop()

    async def test_one_that_never_enters_does_not_stop_the_others_and_is_told_once(self):
        cursor = timezone.now() - dt.timedelta(minutes=30)
        await sync_to_async(self.set)(cursor=cursor.isoformat())
        never = self.tw.add(day=self.day, time="09:00")
        self.tw.add(day=self.day, time="16:00")
        self.broken(never, 99)
        logs = ActivityLog.objects.filter(type="treatwell.not_applied")
        with self.assertLogs("youty.treatwell", "ERROR"):
            await self.start()
            await self.until(lambda: parse_datetime(self.conn().cursor) > cursor)
            await self.until(lambda: self.conn().last_error == "")
            self.worker.login(VENUE)   # si rilegge, e lo si ritrova
            await self.settled()
        self.assertEqual(await sync_to_async(self.visits)(), self.at("16:00"))
        log = await sync_to_async(logs.get)()
        self.assertEqual(log.payload["treatwell_id"], never)
        self.assertIn(f"{self.day:%d/%m/%Y} alle 09:00", log.summary)
        await self.stop()


class NewsTests(WorkerTestBase):
    async def test_two_announcements_of_one_gesture_are_one_change(self):
        """Lo spostamento a un altro giorno toglie un appuntamento e ne crea uno, in quest'ordine o nell'altro."""
        old = self.tw.add(day=self.day, time="10:00")
        await self.start()
        await self.until(lambda: self.visits() == self.at("10:00"))
        await self.settled()
        later = self.day + dt.timedelta(days=1)
        self.tw.move_customer(5001, self.day.isoformat(), later.isoformat(), "10:00")
        new = max(self.tw.appointments)
        self.worker.tell(self.tw.packet(new))
        self.worker.tell(self.tw.packet(old))
        await self.until(lambda: self.visits() == [(f"{later:%d} 10:00", "confirmed")])
        types = await sync_to_async(lambda: set(ActivityLog.objects.values_list("type", flat=True)))()
        self.assertEqual(types & {"appointment.cancelled", "appointment.moved"}, {"appointment.moved"})
        await self.stop()

    async def test_the_second_announcement_of_a_gesture_may_come_a_moment_later(self):
        """Letti uno per volta erano una prenotazione nuova e una disdetta, con i messaggi alla cliente."""
        self.patch(worker, NEWS_PAUSE=0.3)
        old = self.tw.add(day=self.day, time="10:00")
        await self.start()
        await self.until(lambda: self.visits() == self.at("10:00"))
        await self.settled()
        later = self.day + dt.timedelta(days=1)
        self.tw.move_customer(5001, self.day.isoformat(), later.isoformat(), "10:00")
        self.worker.tell(self.tw.packet(max(self.tw.appointments)))
        await asyncio.sleep(0.1)
        self.worker.tell(self.tw.packet(old))
        await self.until(lambda: self.visits() == [(f"{later:%d} 10:00", "confirmed")])
        self.assertFalse(await sync_to_async(ActivityLog.objects.filter(type="appointment.cancelled").exists)())
        await self.stop()

    async def test_a_salon_that_never_rests_does_not_wait_forever(self):
        """Il silenzio che si aspetta prima di leggere le novità ha un limite."""
        await self.start()
        await self.settled()
        self.patch(worker, NEWS_PAUSE=60, NEWS_LIMIT=0.05)
        self.worker.tell(self.tw.packet(self.tw.add(day=self.day)))
        await self.until(lambda: self.visits() == self.at("10:00"))
        await self.stop()

    async def test_two_changes_to_staff_and_services_together_are_both_kept(self):
        await self.start()
        await self.settled()
        for i, name in ((900, "Sara"), (901, "Rita")):
            self.worker.tell({"data": {"staff_members": [{"id": i, "first_name": name, "full_name": name, "time_table": TT}]}})
        await self.until(lambda: {"900", "901"} <= self.conn().reference["staff"].keys())
        await self.stop()

    async def test_a_new_customer_arrives_with_her_card(self):
        """06-17: la lista nera di Treatwell sta sulla scheda della cliente, non sull'appuntamento."""
        await self.start()
        await self.settled()
        blocked = self.tw.add_customer("Rita Blu", "+393471112233", blacklisted_at="2026-05-01T10:00:00+02:00", email="rita@x.it")
        self.worker.tell(self.tw.packet(self.tw.add(day=self.day, customer=blocked)))
        await self.until(lambda: self.visits() == self.at("10:00"))
        client = await sync_to_async(Client.objects.get)(phone="+393471112233")
        self.assertEqual((client.full_name, client.email), ("Rita Blu", "rita@x.it"))
        self.assertIsNotNone(client.blacklisted_at)
        await self.stop()

    async def test_many_new_customers_are_read_from_the_directory(self):
        for i in range(8):
            customer = self.tw.add_customer(f"Cliente {i}", f"+39347000000{i}", blacklisted_at="2026-05-01T10:00:00+02:00")
            self.tw.add(day=self.day, time=f"{10 + i}:00", customer=customer)
        await self.start()
        await self.until(lambda: len(self.visits()) == 8)
        self.assertEqual(await sync_to_async(Client.objects.exclude(blacklisted_at=None).count)(), 8)
        self.assertFalse([path for _, path in self.tw.calls if "/customers/" in path])
        await self.stop()

    async def test_the_appointment_does_not_wait_for_a_card_that_cannot_be_read(self):
        await self.start()
        await self.settled()
        for hour, response in ((10, {"status": 500, "data": {}}), (11, NOT_READABLE)):
            self.tw.failures = [["GET", "/customers/", 99, response, False]]
            customer = self.tw.add_customer(f"Rita {hour}", f"+3934711122{hour}")
            self.worker.tell(self.tw.packet(self.tw.add(day=self.day, time=f"{hour}:00", customer=customer)))
            await self.until(lambda at=hour: self.visits(start=aware(self.day, at)) == self.at(f"{at}:00"))
        self.assertEqual((await sync_to_async(self.conn)()).last_error, "")
        await self.stop()

    async def test_the_login_lost_while_reading_a_card_does_not_lose_her_booking(self):
        """Qui invece si aspetta: rientrati, si rilegge tutto, scheda compresa."""
        await self.start()
        await self.settled()
        customer = self.tw.add_customer("Rita Blu", "+393471112233", blacklisted_at="2026-05-01T10:00:00+02:00")
        self.tw.fail("GET", "/customers/", response=NO_LOGIN)
        self.worker.tell(self.tw.packet(self.tw.add(day=self.day, customer=customer)))
        await self.until(lambda: self.visits() == self.at("10:00"))
        self.assertIsNotNone((await sync_to_async(Client.objects.get)(phone="+393471112233")).blacklisted_at)
        await self.stop()

    async def test_an_unreadable_appointment_does_not_stop_the_others(self):
        self.tw.add(day=self.day, time="11:00")
        self.tw.appointments[1] = {"id": 1, "state": "booked", "data": ["?"], "time_datepart": self.day.isoformat()}
        await self.start()
        with self.assertLogs("youty.treatwell", "ERROR"):
            await self.until(lambda: self.visits() == self.at("11:00"))
        await self.settled()
        await self.stop()

    async def test_a_new_colleague_can_be_mapped_at_once_and_her_bookings_come_in(self):
        """06-14: saltate finché non era abbinata, e saltate anche dopo."""
        await self.start()
        await self.settled()
        sara = {"id": 900, "first_name": "Sara", "last_name": "", "full_name": "Sara", "time_table": TT}
        self.tw.staff.append(sara)
        self.tw.smt.append({"id": 9, "staff_member_id": 900, "venue_treatment_id": MANICURE, "duration": 3600, "price": 30})
        booking = self.tw.appointments[self.tw.add(day=self.day, staff=900, smt=9)]
        self.worker.tell({"data": {"staff_members": [sara], "staff_member_treatments": [self.tw.smt[-1]], "appointments": [booking]}})
        await self.until(lambda: "Sara" in self.conn().last_error)
        self.assertIn(900, [row["treatwell_id"] for row in (await sync_to_async(lambda: services.mapping_view(self.conn()))())["staff"]])

        def hire():
            op = Operator.objects.create(salon=self.a.salon, first_name="Sonia", last_name="")
            services.save_mapping(self.conn(), [{"treatwell_id": 900, "operator_id": op.id}], [], None)
        await sync_to_async(hire)()
        await self.until(lambda: self.visits(operator__first_name="Sonia") == self.at("10:00"))
        await self.until(lambda: self.conn().last_error == "" and self.conn().pending_requests == [])
        await self.stop()

    async def test_a_new_colleague_with_a_name_known_here_needs_nobody(self):
        op = await sync_to_async(Operator.objects.create)(salon=self.a.salon, first_name="Sara", last_name="Verdi")
        await self.start()
        await self.settled()
        sara = {"id": 900, "first_name": "Sara", "last_name": "", "full_name": "Sara", "time_table": TT}
        self.tw.staff.append(sara)
        self.tw.smt.append({"id": 9, "staff_member_id": 900, "venue_treatment_id": MANICURE, "duration": 3600, "price": 30})
        booking = self.tw.appointments[self.tw.add(day=self.day, staff=900, smt=9)]
        self.worker.tell({"data": {"staff_members": [sara], "staff_member_treatments": [self.tw.smt[-1]], "appointments": [booking]}})
        await self.until(lambda: self.visits(operator=op) == self.at("10:00"))
        await self.stop()


class QueueTests(WorkerTestBase):
    async def test_a_customer_registered_there_a_moment_ago_is_not_registered_again(self):
        """La rubrica di Treatwell si legge ogni sei ore: in mezzo, le schede nuove le annuncia il canale."""
        await self.start()
        await self.settled()

        def book(name, phone, hour):
            self.a.client = Client.objects.create(salon=self.a.salon, first_name=name, last_name="Blu", phone=phone)
            self.a.book_here(self.day, hour)
        await sync_to_async(book)("Eva", "+393479999999", 10)   # non c'è: si legge la rubrica, e si crea
        await self.until(lambda: self.ops() == [("book", "done", 1)])
        rita = self.tw.add_customer("Rita Blu", "+393471112233")
        self.worker.tell({"data": {"customers": [self.tw.customers[rita]]}})
        await self.settled()
        await sync_to_async(book)("Rita", "+393471112233", 15)
        await self.until(lambda: self.ops() == [("book", "done", 1)] * 2)
        self.assertEqual(self.tw.booked()[-1], (self.day.isoformat(), "15:00", GIULIA, rita))
        await self.stop()

    async def test_without_the_login_the_queue_waits_and_starts_again_by_itself(self):
        """06-21: la sessione scade di sera, e al mattino ogni visita andava rilanciata a mano."""
        await self.start()
        await self.settled()
        self.trouble = NO_LOGIN
        for hour in (10, 12, 14):
            await sync_to_async(self.a.book_here)(self.day, hour)
        self.worker.wake()
        await self.until(lambda: not self.conn().treatwell_logged_in)
        await asyncio.sleep(0.2)   # più giri a vuoto
        self.assertEqual(await sync_to_async(self.ops)(), [("book", "pending", 0)] * 3)
        self.trouble = None   # la reception è rientrata, e il plugin di prima non lo dice
        await sync_to_async(TreatwellOp.objects.update)(next_attempt_at=None)
        await self.until(lambda: self.ops() == [("book", "done", 1)] * 3)
        await self.until(lambda: self.conn().treatwell_logged_in)
        await self.stop()

    async def _book_and_lose_the_login(self, hour: int, already_made: int) -> int:
        """Una visita da portare di là, col login che sparisce dopo `already_made` chiamate: quante ne sono uscite."""
        await sync_to_async(self.a.book_here)(self.day, hour)
        before, real, claim = len(self.tw.calls), self.worker._call, store.Store.__dict__["claim"]

        async def call(*args, **kwargs):
            answer = await real(*args, **kwargs)
            if len(self.tw.calls) == before + already_made:
                self.worker.logout()
            return answer

        async def claimed(db):
            op = await claim.__get__(db, store.Store)()
            if op is not None and not already_made:
                self.worker.logout()
            return op

        with mock.patch.object(self.worker, "_call", call), mock.patch.object(store.Store, "claim", claimed):
            self.worker.wake()
            await self.until(lambda: TreatwellOp.objects.filter(status="pending", last_error__contains="non è più").exists())
            await asyncio.sleep(0.1)
        return len(self.tw.calls) - before

    async def test_the_login_that_changes_while_an_operation_starts_lets_no_call_out(self):
        """La reception entra in un altro salone proprio mentre si prende una visita dalla coda, o a metà."""
        await self.start()
        await self.settled()
        for already_made in (0, 2):
            with self.subTest(already_made=already_made):
                self.assertEqual(await self._book_and_lose_the_login(10 + already_made, already_made), already_made)
                self.assertEqual((await sync_to_async(self.ops)())[-1], ("book", "pending", 0))
                self.worker.login(VENUE)
                await sync_to_async(TreatwellOp.objects.update)(next_attempt_at=None)
                await self.until(lambda: self.ops()[-1] == ("book", "done", 1))
        self.assertEqual([time for _, time, _, _ in self.tw.booked()], ["10:00", "12:00"])
        await self.stop()

    async def test_a_plugin_that_does_not_answer_costs_one_attempt_not_one_per_visit(self):
        await self.start()
        await self.settled()
        for hour in (10, 12, 14):
            await sync_to_async(self.a.book_here)(self.day, hour)
        self.trouble = NO_ANSWER
        self.worker.wake()
        await self.until(lambda: "non ha risposto" in self.conn().last_error)
        await asyncio.sleep(0.2)
        self.assertEqual(sorted(attempts for _, _, attempts in await sync_to_async(self.ops)()), [0, 0, 1])
        await self.stop()

    async def test_a_change_whose_notice_got_lost_is_found_by_the_periodic_check(self):
        """06-22: «Treatwell recupera dopo», diceva il commento, ma nessuno recuperava."""
        self.patch(worker, CHECK_UP=0.05)
        appt = await sync_to_async(self.a.book_here)(self.day)
        await self.start()
        await self.until(lambda: self.ops() == [("book", "done", 1)])
        # `update()` non avvisa nessuno: come un errore del database subito dopo il salvataggio.
        await sync_to_async(Appointment.objects.filter(pk=appt.pk).update)(start=aware(self.day, 16), updated_at=timezone.now())
        await self.until(lambda: self.tw.booked() == [(self.day.isoformat(), "16:00", GIULIA, 5001)])
        await self.stop()

    async def test_turning_the_writes_on_sends_what_is_missing_and_doubles_nothing(self):
        """06-22: le visite prese qui a scritture spente restavano libere su Treatwell."""
        await sync_to_async(self.set)(writes_enabled=False)
        for hour in (10, 12):
            await sync_to_async(self.a.book_here)(self.day, hour)
        self.tw.add(day=self.day, time="12:00")   # quella delle 12 la reception l'ha scritta anche là
        await self.start()
        await self.settled()
        self.assertEqual(len(self.tw.booked()), 1)
        await sync_to_async(lambda: services.set_writes(self.conn(), True, None))()
        there = [(self.day.isoformat(), time, GIULIA, 5001) for time in ("10:00", "12:00")]
        await self.until(lambda: self.tw.booked() == there and self.conn().pending_requests == [])
        self.assertEqual(await sync_to_async(self.visits)(), self.at("10:00", "12:00"))
        await self.stop()

    async def test_realigning_reads_there_before_writing(self):
        """«Riallinea»: anche ciò che è cambiato là senza che nessuno lo dicesse."""
        await self.start()
        await self.settled()
        theirs = self.tw.add(day=self.day, time="12:00")
        await sync_to_async(self.set)(writes_enabled=False)
        from apps.treatwell import signals

        signals.forget_cache(self.a.salon.pk)
        await sync_to_async(self.a.book_here)(self.day, 10)
        await sync_to_async(self.set)(writes_enabled=True)
        signals.forget_cache(self.a.salon.pk)
        await sync_to_async(lambda: services.request_from_plugin(self.conn(), "resync"))()
        await self.until(lambda: self.conn().pending_requests == [])
        self.assertEqual(await sync_to_async(self.visits)(), self.at("10:00", "12:00"))
        self.assertTrue(await sync_to_async(TreatwellAppointment.objects.filter(treatwell_id=theirs).exists)())
        await self.until(lambda: [time for _, time, _, _ in self.tw.booked()] == ["10:00", "12:00"])
        await self.stop()

    async def test_a_visit_already_doubled_here_is_not_doubled_there(self):
        """Doppioni nati prima di riconoscere le visite che c'erano già (06-12): l'orario là è già occupato."""
        self.tw.add(day=self.day, time="10:00")
        await self.start()
        await self.until(lambda: self.visits() == self.at("10:00"))
        await sync_to_async(self.set)(writes_enabled=False)
        from apps.treatwell import signals

        signals.forget_cache(self.a.salon.pk)
        await sync_to_async(self.a.book_here)(self.day, 10)
        await sync_to_async(lambda: services.set_writes(self.conn(), True, None))()
        await self.until(lambda: self.conn().pending_requests == [])
        self.assertEqual((await sync_to_async(self.ops)(), len(self.tw.booked())), ([], 1))
        await self.stop()


class RequestTests(WorkerTestBase):
    def ask(self, what):
        services.request_from_plugin(self.conn(), what)

    async def test_an_import_that_stops_halfway_starts_again_and_does_not_stop_the_queue(self):
        """06-23: la rubrica prendeva un 500 e l'import risultava fatto, senza un errore."""
        self.tw.add_customer("Rita Blu", "+393471112233")
        await self.start()
        await self.settled()
        self.tw.fail_on = ("GET", "customers")
        self.patch(store, REQUEST_PAUSE=dt.timedelta(minutes=5))
        await sync_to_async(self.ask)("import")
        await self.until(lambda: "Si riprova da sola" in self.conn().last_error)
        await sync_to_async(self.a.book_here)(self.day)
        await self.until(lambda: self.ops() == [("book", "done", 1)])
        conn = await sync_to_async(self.conn)()
        self.assertIsNone(conn.imported_at)
        self.assertEqual([ask["what"] for ask in conn.pending_requests], ["import"])

        self.tw.fail_on = None
        await sync_to_async(self.set)(pending_requests=[{**conn.pending_requests[0], "retry_at": None}])
        self.worker.wake()
        await self.until(lambda: self.conn().imported_at is not None and self.conn().pending_requests == [])
        self.assertEqual((await sync_to_async(self.conn)()).last_error, "")
        self.assertTrue(await sync_to_async(Client.objects.filter(phone="+393471112233").exists)())
        await self.stop()

    async def test_news_that_come_during_a_failed_reading_are_not_lost(self):
        """Chi rilegge tutto lascia perdere le novità appena arrivate: se poi non ci riesce, mancano."""
        await self.start()
        await self.settled()
        self.patch(store, REQUEST_PAUSE=dt.timedelta(minutes=5))
        real = self.tw.call

        async def busy_salon(method, path, query=None, body=None):
            if path.endswith("/customers.json"):
                self.worker.tell(self.tw.packet(self.tw.add(day=self.day, time="12:00")))
            return await real(method, path, query, body)

        self.tw.call = busy_salon
        self.tw.fail_on = ("GET", "/appointments.json")
        await sync_to_async(self.ask)("import")
        await self.until(lambda: self.visits() == self.at("12:00"))
        self.assertEqual(len((await sync_to_async(self.conn)()).pending_requests), 1)
        await self.stop()

    async def test_after_five_times_it_gives_up_and_says_so(self):
        await self.start()
        await self.settled()
        self.tw.fail_on = ("GET", "customers")
        await sync_to_async(self.ask)("import")
        await self.until(lambda: self.conn().pending_requests == [])
        conn = await sync_to_async(self.conn)()
        self.assertIn("500", conn.last_error)   # il motivo vero, non solo che non è riuscita
        self.assertIn("Riprova dal pannello", conn.last_error)
        self.assertIsNone(conn.imported_at)
        await self.stop()

    async def test_without_the_login_a_request_waits_and_does_not_give_up(self):
        await self.start()
        await self.settled()
        self.trouble = NO_LOGIN
        await sync_to_async(self.ask)("catalog")
        await self.until(lambda: not self.conn().treatwell_logged_in)
        await asyncio.sleep(0.3)
        self.assertEqual([ask["attempts"] for ask in (await sync_to_async(self.conn)()).pending_requests], [0])
        self.trouble = None
        await self.until(lambda: self.conn().pending_requests == [])
        await self.stop()

    async def test_asked_again_while_it_is_being_served_it_is_served_again(self):
        """Un abbinamento salvato durante una rilettura vuole una rilettura sua."""
        db = store.Store(self.a.conn.pk, self.a.salon.pk, hash_key(KEY))
        await sync_to_async(self.ask)("reread")
        first = await db.take_request()
        await sync_to_async(self.ask)("reread")
        await db.request_done(first)
        self.assertEqual((await db.take_request())["what"], "reread")

    async def test_requests_wait_side_by_side_and_each_one_once(self):
        for what in ("import", "reread", "import"):
            await sync_to_async(self.ask)(what)
        self.assertEqual([ask["what"] for ask in (await sync_to_async(self.conn)()).pending_requests], ["reread", "import"])

    async def test_a_request_that_kills_the_process_is_not_tried_forever(self):
        db = store.Store(self.a.conn.pk, self.a.salon.pk, hash_key(KEY))
        await sync_to_async(self.ask)("import")
        attempts = [(await db.take_request())["attempts"] for _ in range(store.REQUEST_ATTEMPTS)]
        self.assertEqual(attempts, [1, 2, 3, 4, 5])
        self.assertIsNone(await db.take_request())
        conn = await sync_to_async(self.conn)()
        self.assertEqual(conn.pending_requests, [])
        self.assertIn("Riprova dal pannello", conn.last_error)


class RevokedTests(WorkerTestBase):
    async def test_a_disconnected_plugin_stops_working_at_once(self):
        """06-11: continuava a scrivere là e a portare qui, finché non cadeva la connessione."""
        await self.start()
        await self.settled()
        await sync_to_async(lambda: pairing.disconnect(self.a.salon, None, conn=self.conn()))()
        self.worker.wake()
        with self.assertRaises(store.Revoked):
            await asyncio.wait_for(self.running, 5)

    async def test_the_computer_of_before_stops_when_another_one_is_connected(self):
        await self.start()
        await self.settled()
        code = (await sync_to_async(lambda: pairing.new_code(self.a.salon, None, conn=self.conn()))())["code"]
        await sync_to_async(pairing.redeem)(code)
        self.worker.wake()
        with self.assertRaises(store.Revoked):
            await asyncio.wait_for(self.running, 5)
        self.assertTrue((await sync_to_async(self.conn)()).paired)

    async def test_what_was_being_written_is_recorded_all_the_same(self):
        await self.start()
        await self.settled()
        real = self.tw.call

        async def disconnected_meanwhile(method, path, query=None, body=None):
            if path.endswith("/book.json"):
                await sync_to_async(lambda: pairing.disconnect(self.a.salon, None, conn=self.conn()))()
            return await real(method, path, query, body)

        self.tw.call = disconnected_meanwhile
        appt = await sync_to_async(self.a.book_here)(self.day)
        self.worker.wake()
        with self.assertRaises(store.Revoked):
            await asyncio.wait_for(self.running, 5)
        self.assertEqual(await sync_to_async(self.ops)(), [("book", "done", 1)])
        self.assertTrue(await sync_to_async(TreatwellAppointment.objects.filter(appointment=appt).exists)())


class ChunksTests(WorkerTestBase):
    def test_the_appointments_of_a_customer_stay_together(self):
        rows = [{"id": i, "customer_id": c} for i, c in enumerate([7, 8, None, 7, 9, 8, None])]
        with mock.patch.object(worker, "BATCH", 3):
            chunks = worker._chunks(rows)
        self.assertEqual(sorted(row["id"] for chunk in chunks for row in chunk), list(range(7)))
        for customer in (7, 8):
            self.assertEqual(sum(any(row["customer_id"] == customer for row in chunk) for chunk in chunks), 1)
        self.assertLessEqual(max(map(len, chunks)), 3)

    async def test_marta_and_giulia_are_not_confused(self):
        """Due operatrici, due colonne: la prenotazione di Marta non abbinata resta fuori e lo si dice."""
        self.tw.add(day=self.day, staff=MARTA, smt=2)
        await self.start()
        await self.until(lambda: "Marta" in self.conn().last_error)
        self.assertEqual(await sync_to_async(self.visits)(), [])
        self.assertIsNone(await sync_to_async(mapping.local_for)(self.a.salon, mapping.STAFF, MARTA))
        await self.stop()
