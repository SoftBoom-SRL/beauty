"""Il WebSocket del plugin: il portale guida, il plugin esegue le chiamate. E più saloni insieme."""

import asyncio
import datetime as dt
import json

from asgiref.sync import sync_to_async
from asgiref.testing import ApplicationCommunicator
from channels.routing import URLRouter
from django.test import TransactionTestCase
from django.utils import timezone

from apps.agenda.models import Appointment, AppointmentService
from apps.catalog.models import Service, ServiceCategory
from apps.clients.models import Client
from apps.core.models import Salon, SalonSettings
from apps.integrations.voice import hash_key
from apps.staff.models import Operator
from apps.treatwell import mapping, pairing
from apps.treatwell.models import TreatwellAppointment, TreatwellConnection, TreatwellOp
from apps.treatwell.routing import websocket_urlpatterns
from common.testing import aware

from .fake_treatwell import GIULIA, MANICURE, VENUE, FakeTreatwell

APP = URLRouter(websocket_urlpatterns)


class WebsocketCommunicator(ApplicationCommunicator):
    """Il minimo di `channels.testing.WebsocketCommunicator`, che richiede daphne."""

    def __init__(self, app, path):
        super().__init__(app, {"type": "websocket", "path": path, "headers": [], "subprotocols": [], "query_string": b""})

    async def connect(self, timeout=2):
        await self.send_input({"type": "websocket.connect"})
        response = await self.receive_output(timeout)
        return response["type"] == "websocket.accept", response

    async def send_json_to(self, data):
        await self.send_input({"type": "websocket.receive", "text": json.dumps(data)})

    async def receive_json_from(self, timeout=2):
        response = await self.receive_output(timeout)
        assert response["type"] == "websocket.send", response
        return json.loads(response["text"])

    async def disconnect(self, code=1000, timeout=2):
        await self.send_input({"type": "websocket.disconnect", "code": code})
        await self.wait(timeout)


class FakePlugin:
    """Il plugin: risponde alle chiamate del portale con il Treatwell finto."""

    def __init__(self, ws, tw):
        self.ws, self.tw, self.seen = ws, tw, []

    async def serve_until(self, condition, timeout=10):
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            if await condition():
                return True
            # `receive_output` con un timeout scaduto annulla l'applicazione:
            # prima si guarda se c'è qualcosa, senza aspettare.
            if await self.ws.receive_nothing(timeout=0.1, interval=0.02):
                continue
            msg = await self.ws.receive_json_from(timeout=5)
            self.seen.append(msg)
            if msg["type"] == "call":
                res = await self.tw.call(msg["method"], msg["path"], msg.get("query"), msg.get("body"))
                await self.ws.send_json_to({"type": "call_result", "id": msg["id"], **res})
        return await condition()


class SalonFixture:
    def __init__(self, slug, key, venue=None):
        self.salon = Salon.objects.create(name=slug.title(), slug=slug)
        SalonSettings.objects.create(salon=self.salon)
        self.key = key
        self.conn = TreatwellConnection.objects.create(salon=self.salon, bridge_key_hash=hash_key(key), writes_enabled=True, venue_id=venue)
        cat = ServiceCategory.objects.create(salon=self.salon, name_it="Mani")
        self.service = Service.objects.create(salon=self.salon, category=cat, name_it="Manicure", duration_min=60, price=30)
        self.op = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="")
        self.client = Client.objects.create(salon=self.salon, first_name="Anna", last_name="R", phone="+393330000001")
        mapping.link(self.salon, mapping.STAFF, GIULIA, self.op)
        mapping.link(self.salon, mapping.SERVICE, MANICURE, self.service)
        mapping.link(self.salon, mapping.CUSTOMER, 5001, self.client)

    def book_here(self, day, hour=10):
        appt = Appointment.objects.create(
            salon=self.salon, client=self.client, operator=self.op, start=aware(day, hour), created_via=Appointment.CreatedVia.YOURANG,
        )
        AppointmentService.objects.create(appointment=appt, service=self.service, operator=self.op, duration_min=60, price=30)
        return appt


class ConsumerTests(TransactionTestCase):
    def setUp(self):
        from apps.treatwell import signals

        signals._linked_cache.clear()
        self.a = SalonFixture("salone-a", "ytw_chiave-a")
        self.b = SalonFixture("salone-b", "ytw_chiave-b", venue=55555)
        self.day = timezone.localdate() + dt.timedelta(days=5)

    async def plug(self, key, venue=VENUE, tw=None):
        ws = WebsocketCommunicator(APP, "/ws/treatwell")
        connected, _ = await ws.connect()
        self.assertTrue(connected)
        await ws.send_json_to({"type": "hello", "key": key, "version": "3.0.0", "treatwell": {"logged_in": True, "venue_id": venue, "user": "cassa@nailys.it"}})
        return ws, FakePlugin(ws, tw or FakeTreatwell(venue=venue))

    async def test_a_wrong_key_is_refused(self):
        ws = WebsocketCommunicator(APP, "/ws/treatwell")
        await ws.connect()
        await ws.send_json_to({"type": "hello", "key": "ytw_sbagliata"})
        self.assertEqual((await ws.receive_json_from())["code"], "bad_key")
        self.assertEqual((await ws.receive_output())["type"], "websocket.close")

    async def test_welcome_brings_the_config_and_the_portal_drives_the_calls(self):
        ws, plugin = await self.plug(self.a.key)
        welcome = await ws.receive_json_from()
        self.assertEqual(welcome["type"], "welcome")
        self.assertEqual(welcome["config"]["login"]["path"], "/sessions.json")
        self.assertEqual(welcome["salon"], {"id": self.a.salon.id, "name": "Salone-A"})

        # All'avvio il portale legge da Treatwell operatrici e servizi e l'agenda.
        async def started():
            conn = await sync_to_async(TreatwellConnection.objects.get)(pk=self.a.conn.pk)
            return bool(conn.cursor) and bool(conn.catalog)
        self.assertTrue(await plugin.serve_until(started))
        conn = await sync_to_async(TreatwellConnection.objects.get)(pk=self.a.conn.pk)
        self.assertEqual(conn.venue_id, VENUE)  # fissata al primo collegamento
        self.assertIn("staff", conn.reference)

        # L'assistente prenota qui: il portale scrive su Treatwell tramite il plugin.
        appt = await sync_to_async(self.a.book_here)(self.day)

        async def linked():
            return await sync_to_async(TreatwellAppointment.objects.filter(appointment_id=appt.id).exists)()
        self.assertTrue(await plugin.serve_until(linked))
        booked = [a for a in plugin.tw.appointments.values() if a.get("state") == "booked"]
        self.assertEqual(len(booked), 1)
        self.assertEqual(booked[0]["customer_id"], 5001)
        op = await sync_to_async(TreatwellOp.objects.get)(appointment_id=appt.id)
        self.assertEqual(op.status, TreatwellOp.Status.DONE)
        await ws.disconnect()

    async def test_realtime_changes_from_treatwell_land_in_the_agenda(self):
        tw = FakeTreatwell()
        ws, plugin = await self.plug(self.a.key, tw=tw)
        await ws.receive_json_from()

        async def started():
            return bool((await sync_to_async(TreatwellConnection.objects.get)(pk=self.a.conn.pk)).cursor)
        await plugin.serve_until(started)
        new = tw.add(day=self.day, time="12:00")
        await ws.send_json_to({"type": "realtime", "payload": json.dumps({"success": True, "data": {"appointments": [tw.appointments[new]]}})})

        async def landed():
            return await sync_to_async(TreatwellAppointment.objects.filter(treatwell_id=new, salon=self.a.salon).exists)()
        self.assertTrue(await plugin.serve_until(landed))
        # Solo nel salone del plugin.
        self.assertFalse(await sync_to_async(Appointment.objects.filter(salon=self.b.salon).exists)())
        await ws.disconnect()

    async def test_a_login_of_another_treatwell_venue_is_refused(self):
        ws, plugin = await self.plug(self.b.key, venue=VENUE)  # il salone B è fissato alla venue 55555
        await ws.receive_json_from()  # welcome
        msg = await ws.receive_json_from()
        self.assertEqual(msg["code"], "wrong_venue")
        self.assertFalse(await plugin.serve_until(lambda: sync_to_async(lambda: False)(), timeout=0.5))
        self.assertFalse(any(m["type"] == "call" for m in plugin.seen))
        await ws.disconnect()

    async def test_one_treatwell_venue_cannot_serve_two_salons(self):
        await sync_to_async(TreatwellConnection.objects.filter(pk=self.a.conn.pk).update)(venue_id=VENUE)
        third = await sync_to_async(SalonFixture)("salone-c", "ytw_chiave-c")
        ws, plugin = await self.plug(third.key, venue=VENUE)
        await ws.receive_json_from()
        msg = await ws.receive_json_from()
        self.assertEqual(msg["code"], "wrong_venue")
        self.assertIn("già collegato", msg["message"])
        await ws.disconnect()


class TwoLocationsConsumerTests(TransactionTestCase):
    """Rilievo #3: due sedi, due venue su Treatwell, due plugin (un computer per sede).
    Ognuno esegue solo le visite della sua sede, con il protocollo di sempre."""

    def setUp(self):
        from apps.core.models import Location
        from apps.treatwell import signals

        signals._linked_cache.clear()
        self.a = SalonFixture("salone-sedi", "ytw_chiave-centro", venue=VENUE)
        self.centro = Location.objects.create(salon=self.a.salon, name="Centro", is_default=True)
        self.mare = Location.objects.create(salon=self.a.salon, name="Mare")
        TreatwellConnection.objects.filter(pk=self.a.conn.pk).update(location=self.centro)
        self.sea = TreatwellConnection.objects.create(
            salon=self.a.salon, location=self.mare, ref_source="treatwell:mare",
            bridge_key_hash=hash_key("ytw_chiave-mare"), writes_enabled=True, venue_id=55555,
        )
        # Nel Treatwell finto le operatrici hanno gli stessi id in ogni venue: gli
        # abbinamenti del Mare sono comunque suoi.
        for kind, tw_id, obj in ((mapping.STAFF, GIULIA, self.a.op), (mapping.SERVICE, MANICURE, self.a.service),
                                 (mapping.CUSTOMER, 5001, self.a.client)):
            mapping.link(self.a.salon, kind, tw_id, obj, source=self.sea.ref_source)
        self.day = timezone.localdate() + dt.timedelta(days=5)

    async def plug(self, key, venue):
        ws = WebsocketCommunicator(APP, "/ws/treatwell")
        connected, _ = await ws.connect()
        self.assertTrue(connected)
        await ws.send_json_to({"type": "hello", "key": key, "version": "3.1.0", "treatwell": {"logged_in": True, "venue_id": venue, "user": "cassa@nailys.it"}})
        plugin = FakePlugin(ws, FakeTreatwell(venue=venue))
        welcome = await ws.receive_json_from()
        self.assertEqual(welcome["type"], "welcome")
        conn_id = (await sync_to_async(pairing.authenticate)(key)).pk

        async def started():
            return bool((await sync_to_async(TreatwellConnection.objects.get)(pk=conn_id)).cursor)
        self.assertTrue(await plugin.serve_until(started))
        return ws, plugin, welcome

    async def test_each_plugin_books_only_the_visits_of_its_location(self):
        ws_c, centre, welcome_c = await self.plug(self.a.key, VENUE)
        ws_m, sea, welcome_m = await self.plug("ytw_chiave-mare", 55555)
        self.assertEqual(welcome_c["salon"]["name"], "Salone-Sedi · Centro")
        self.assertEqual(welcome_m["salon"]["name"], "Salone-Sedi · Mare")

        def book_at_sea():
            appt = self.a.book_here(self.day)
            appt.location = self.mare
            appt.save()
            return appt
        appt = await sync_to_async(book_at_sea)()

        async def linked():
            return await sync_to_async(TreatwellAppointment.objects.filter(appointment_id=appt.id).exists)()
        self.assertTrue(await sea.serve_until(linked))
        # Il plugin del Centro, svegliato anche lui, non ha niente da fare.
        await centre.serve_until(lambda: sync_to_async(lambda: False)(), timeout=1)
        self.assertEqual([a["state"] for a in sea.tw.appointments.values()], ["booked"])
        self.assertFalse(centre.tw.appointments)
        self.assertFalse(any(m == "POST" for m, _ in centre.tw.calls))
        link = await sync_to_async(TreatwellAppointment.objects.get)(appointment_id=appt.id)
        self.assertEqual(link.connection_id, self.sea.pk)
        await ws_c.disconnect()
        await ws_m.disconnect()
