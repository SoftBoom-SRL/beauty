"""Assistente vocale: l'agente Yourang legge servizi e orari e prenota al telefono."""

import datetime as dt
import importlib
import json
from decimal import Decimal
from unittest.mock import Mock, patch

import httpx
from django.apps import apps as django_apps
from django.test import override_settings
from django.utils import timezone

from apps.agenda.models import Appointment
from apps.agenda.services.messages import confirmed_elsewhere
from apps.agenda.tests.base import RealShiftsTestBase
from apps.catalog.models import Service
from apps.clients.models import Client
from apps.core.models import ActivityLog, OutboxEvent, Salon
from apps.integrations import sync, voice
from apps.integrations.models import YourangConnection
from apps.integrations.sync import SyncReport
from common.testing import aware, post_json

from .base import API_SETTINGS, _connection


class VoiceTestBase(RealShiftsTestBase):
    def setUp(self):
        self.key = voice.rotate_key(self.salon, None)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.key}"}

    def services(self):
        return self.client.get("/api/integrations/voice/services", **self.auth)

    def availability(self, services, day=None):
        day = (day or self.day).isoformat()
        return self.client.get(
            f"/api/integrations/voice/availability?date={day}&services={services}", **self.auth
        )

    def book_call(self, **fields):
        body = {
            "date": self.day.isoformat(),
            "time": "10:00",
            "services": f"{self.cut30.id}",
            "customer_name": "Carla Neri",
            "customer_phone": "+39 345 111 2233",
            **fields,
        }
        res = post_json(self.client, "/api/integrations/voice/appointments", body, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()


class VoiceAuthTests(VoiceTestBase):
    def test_without_a_valid_key_the_agent_gets_401(self):
        self.assertEqual(self.client.get("/api/integrations/voice/services").status_code, 401)
        wrong = {"HTTP_AUTHORIZATION": "Bearer yrb_sbagliata"}
        self.assertEqual(self.client.get("/api/integrations/voice/services", **wrong).status_code, 401)

    def test_a_new_key_retires_the_old_one_and_revoking_switches_off(self):
        new_key = voice.rotate_key(self.salon, None)
        self.assertEqual(self.services().status_code, 401)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {new_key}"}
        self.assertEqual(self.services().status_code, 200)
        voice.revoke_key(self.salon, None)
        self.assertEqual(self.services().status_code, 401)

    def test_without_the_integrations_permission_the_assistant_is_off_limits(self):
        desk = self.staff_auth(("agenda", "settings"))
        self.assertEqual(self.client.post("/api/integrations/voice/assistant", **desk).status_code, 403)
        self.assertEqual(self.client.get("/api/integrations/voice/assistant", **desk).status_code, 403)
        self.assertEqual(self.client.delete("/api/integrations/voice/assistant", **desk).status_code, 403)
        self.assertEqual(self.client.get("/api/integrations/yourang/oauth/start", **desk).status_code, 403)

    def test_the_technician_with_the_permission_reaches_the_assistant_not_the_disconnect(self):
        # Il tecnico che aiuta la titolare: vede e ricollega, ma non scollega il salone.
        tech = self.staff_auth(("integrations",))
        self.assertEqual(self.client.get("/api/integrations/voice/assistant", **tech).status_code, 200)
        self.assertEqual(self.client.delete("/api/integrations/yourang/connection", **tech).status_code, 403)


@override_settings(**API_SETTINGS, PUBLIC_API_URL="https://beautyapi.test")
class VoiceInstallTests(VoiceTestBase):
    """Il titolare non importa più file né copia chiavi: il backend installa da sé."""

    def setUp(self):
        super().setUp()
        self.conn = _connection(
            self.salon, "org-voce", status=YourangConnection.Status.CONNECTED,
            scope="openid contacts:write agents:read agents:write",
        )
        self.owner = self.staff_auth(email="titolare@voce.it", owner=True)

    def yourang(self, fail_on=None):
        """`_request` finto: risponde come l'external API, o fallisce su un metodo."""
        def answer(method, path, **kwargs):
            if method == fail_on:
                raise httpx.HTTPStatusError("x", request=Mock(), response=Mock(status_code=500))
            resp = Mock()
            resp.json.return_value = {"ok": True, "data": [{"id": "ag-1"}, {"id": "ag-2"}] if method == "GET" else {}}
            return resp
        return patch("apps.integrations.client.YourangClient._request", side_effect=answer)

    def test_activating_installs_the_tools_and_switches_off_the_builtin_booking(self):
        with self.yourang() as req:
            res = self.client.post("/api/integrations/voice/assistant", **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["active"])

        puts = [c for c in req.call_args_list if c.args[0] == "PUT"]
        self.assertEqual([c.args[1] for c in puts], [f"/external-tools/{n}" for n in voice.TOOL_NAMES])
        tool = puts[1].kwargs["json"]
        self.assertEqual(tool["webhook_url"], "https://beautyapi.test/api/integrations/voice/availability")
        self.assertEqual(
            tool["parameter_routing"],
            {
                "date": {"location": "query"}, "services": {"location": "query"},
                "appointment_id": {"location": "query"}, "customer_phone": {"location": "query"},
            },
        )
        self.assertEqual(
            [c.args[1] for c in req.call_args_list if c.args[0] == "PATCH"],
            ["/agents/ag-1/tools/make-reservation", "/agents/ag-2/tools/make-reservation"],
        )
        # La chiave installata su Yourang è quella che il backend accetta; la vecchia non più.
        self.assertEqual(self.services().status_code, 401)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {tool['auth_config']['token']}"}
        self.assertEqual(self.services().status_code, 200)

    def test_choosing_what_the_agent_may_do_reinstalls_only_those_tools(self):
        with self.yourang():
            self.client.post("/api/integrations/voice/assistant", **self.owner)
        with self.yourang() as req:
            res = self.client.put(
                "/api/integrations/voice/assistant/tools", data='{"tools": ["cancel_appointment"]}',
                content_type="application/json", **self.owner,
            )
        self.assertEqual(res.status_code, 200, res.content)
        # Annullare porta con sé la lettura degli appuntamenti, senza la quale non saprebbe quale.
        self.assertEqual(res.json()["tools"], ["find_appointments", "cancel_appointment"])
        calls = [(c.args[0], c.args[1].rsplit("/", 1)[1]) for c in req.call_args_list if "external-tools" in c.args[1]]
        self.assertEqual([n for m, n in calls if m == "PUT"], ["find_appointments", "cancel_appointment"])
        self.assertEqual(
            [n for m, n in calls if m == "DELETE"],
            ["list_services", "check_availability", "create_appointment", "reschedule_appointment"],
        )

    def test_a_failed_upload_keeps_the_key_the_agent_already_has(self):
        with self.yourang(fail_on="PUT"):
            res = self.client.post("/api/integrations/voice/assistant", **self.owner)
        self.assertEqual(res.status_code, 409)
        self.assertIn("riprova", res.json()["detail"])
        self.assertEqual(self.services().status_code, 200)

    def test_a_connection_from_before_the_agents_scope_asks_to_reconnect(self):
        YourangConnection.objects.filter(pk=self.conn.pk).update(scope="openid contacts:write")
        self.assertTrue(self.client.get("/api/integrations/voice/assistant", **self.owner).json()["needs_reconnect"])
        with self.yourang() as req:
            res = self.client.post("/api/integrations/voice/assistant", **self.owner)
        self.assertEqual((res.status_code, res.json()["detail"]), (409, voice.RECONNECT))
        req.assert_not_called()

    def test_switching_off_revokes_the_key_and_removes_the_tools(self):
        with self.yourang() as req:
            res = self.client.delete("/api/integrations/voice/assistant", **self.owner)
        self.assertFalse(res.json()["active"])
        self.assertEqual(
            [c.args[:2] for c in req.call_args_list],
            [("DELETE", f"/external-tools/{n}") for n in voice.TOOL_NAMES],
        )
        self.assertEqual(self.services().status_code, 401)

    def test_connecting_installs_it_without_the_owner_doing_anything(self):
        with patch("apps.integrations.voice.auto_install") as auto, \
             patch("apps.integrations.sync.sync_clients", return_value=SyncReport()), \
             patch("apps.integrations.sync.sync_services", return_value=SyncReport()):
            sync.initial_sync(self.conn.pk)
        auto.assert_called_once_with(self.conn.pk)

    def _first_sync(self):
        """Quello che parte ricollegando Yourang, o al primo accesso dopo un errore del giro orario."""
        with self.yourang() as req, \
             patch("apps.integrations.sync.sync_clients", return_value=SyncReport()), \
             patch("apps.integrations.sync.sync_services", return_value=SyncReport()):
            sync.initial_sync(self.conn.pk)
        return req

    def test_switched_off_by_the_salon_it_stays_off_until_they_switch_it_on(self):
        """05-07: si riaccendeva da solo, e l'agente tornava a prenotare."""
        with self.yourang():
            status = self.client.delete("/api/integrations/voice/assistant", **self.owner).json()
        self.assertEqual((status["active"], status["switched_off"]), (False, True))
        self._first_sync().assert_not_called()
        status = self.client.get("/api/integrations/voice/assistant", **self.owner).json()
        self.assertEqual((status["active"], status["switched_off"]), (False, True))
        with self.yourang():
            status = self.client.post("/api/integrations/voice/assistant", **self.owner).json()
        self.assertEqual((status["active"], status["switched_off"]), (True, False))
        self._first_sync().assert_called()  # acceso, si reinstalla come prima

    def test_disconnecting_yourang_takes_the_assistant_away(self):
        """05-15: gli strumenti restavano sull'org con la chiave ancora buona, e l'agente prenotava."""
        with self.yourang() as req:
            res = self.client.delete("/api/integrations/yourang/connection", **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(
            [c.args[:2] for c in req.call_args_list],
            [("DELETE", f"/external-tools/{n}") for n in voice.TOOL_NAMES],
        )
        self.assertEqual(self.services().status_code, 401)
        # Non l'ha spento il salone: collegando di nuovo si riattiva da solo.
        self.salon.refresh_from_db()
        self.assertFalse(self.salon.voice_switched_off)

    def test_the_salons_that_had_already_switched_it_off(self):
        """La migrazione li riconosce dal registro: la scelta non era scritta da nessuna parte."""
        never = Salon.objects.create(name="Mai acceso", slug="mai-acceso")
        off = Salon.objects.create(name="Spento", slug="spento")
        voice.rotate_key(off, None)
        for salon in (self.salon, off):
            voice.revoke_key(salon, None)
        voice.rotate_key(self.salon, None)  # riacceso dopo
        migration = importlib.import_module("apps.core.migrations.0028_assistente_spento")
        migration.mark_switched_off(django_apps, None)
        self.assertEqual(
            {salon.id: salon.voice_switched_off for salon in Salon.objects.all()},
            {self.salon.id: False, never.id: False, off.id: True},
        )


class VoiceAvailabilityTests(VoiceTestBase):
    def test_services_are_the_public_price_list(self):
        names = {row["name"] for row in self.services().json()}
        self.assertEqual(names, {"Taglio", "Colore", "Manicure"})

    def test_services_carry_the_price_list_of_the_location(self):
        """Listino per sede: l'agente dice il prezzo della sede di cui parla."""
        from apps.catalog.models import ServiceLocationOverride
        from apps.core.models import Location

        Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        location = Location.objects.create(salon=self.salon, name="Periferia", bookable_online=True)
        ServiceLocationOverride.objects.create(service=self.cut30, location=location, price=Decimal("25.00"))
        ServiceLocationOverride.objects.create(service=self.man60, location=location, available=False)
        rows = {row["name"]: row for row in voice.services_reply(self.salon, "Periferia")}
        self.assertEqual(rows["Taglio"]["price"], "25.00")
        self.assertNotIn("Manicure", rows)
        # senza sede: quella predefinita, su cui l'assistente prenota, che non ha righe
        self.assertEqual({row["name"]: row["price"] for row in voice.services_reply(self.salon)}["Taglio"], "30.00")

    def test_times_skip_the_slot_where_both_operators_are_busy(self):
        for op, client in ((self.giulia, self.anna), (self.marta, self.bea)):
            self.book(client, op, aware(self.day, 10), [(self.cut30, 30, 0)])
        data = self.availability(self.cut30.id).json()
        self.assertTrue(data["success"])
        self.assertTrue(data["times"])
        self.assertNotIn("10:00", data["times"])
        self.assertEqual(data["date_label"], voice.date_label(self.day))

    def test_a_bad_date_or_service_is_answered_200_for_the_agent(self):
        res = self.client.get(
            "/api/integrations/voice/availability?date=domani&services=1", **self.auth
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["error"], "invalid_request")
        self.assertEqual(self.availability("taglio").json()["error"], "invalid_request")
        self.assertEqual(self.availability(999999).json()["error"], "invalid_request")


class VoiceBookingTests(VoiceTestBase):
    def test_books_a_new_client_through_the_normal_path(self):
        data = self.book_call(notes="Prima volta")
        self.assertTrue(data["success"], data)
        self.assertEqual((data["time"], data["services"]), ("10:00", ["Taglio"]))
        appointment = Appointment.objects.get(id=data["appointment_id"])
        self.assertEqual(appointment.created_via, Appointment.CreatedVia.YOURANG)
        self.assertEqual(appointment.start, aware(self.day, 10))
        self.assertIn("Prima volta", appointment.note)
        self.assertEqual(appointment.client.phone, "+393451112233")
        self.assertEqual((appointment.client.first_name, appointment.client.last_name), ("Carla", "Neri"))
        self.assertTrue(OutboxEvent.objects.filter(event_type="appointment.created").exists())
        # La conferma la mandiamo noi, anche con l'automazione «Appuntamento creato».
        self.assertFalse(Appointment.objects.filter(confirmed_elsewhere(), pk=appointment.pk).exists())

    def test_finds_an_existing_client_by_phone_written_differently(self):
        data = self.book_call(customer_phone="333 000 0001", customer_name="Anna Rossi")
        self.assertEqual(Appointment.objects.get(id=data["appointment_id"]).client, self.anna)
        self.assertFalse(Client.objects.filter(first_name="Carla").exists())

    def test_a_retry_returns_the_same_appointment(self):
        first = self.book_call()
        again = self.book_call()
        self.assertEqual(first["appointment_id"], again["appointment_id"])
        self.assertEqual(Appointment.objects.filter(salon=self.salon).count(), 1)

    def test_another_time_for_the_same_client_is_a_new_booking(self):
        first = self.book_call()
        second = self.book_call(time="15:00")
        self.assertNotEqual(first["appointment_id"], second["appointment_id"])

    def test_a_taken_time_offers_alternatives_and_leaves_no_client_behind(self):
        for op, client in ((self.giulia, self.anna), (self.marta, self.bea)):
            self.book(client, op, aware(self.day, 10), [(self.cut30, 30, 0)])
        data = self.book_call()
        self.assertEqual(data["error"], "unavailable")
        self.assertTrue(data["alternatives"])
        self.assertNotIn("10:00", data["alternatives"])
        self.assertFalse(Client.objects.filter(first_name="Carla").exists())

    def test_an_archived_client_who_calls_is_a_client_again(self):
        """05-16 della revisione del 22/12/2026: la visita entrava in agenda e la
        cliente restava archiviata, fuori dalle liste e saltata dai promemoria."""
        Client.objects.filter(pk=self.anna.pk).update(is_active=False)
        data = self.book_call(customer_phone="333 000 0001", customer_name="anna")
        self.assertEqual(Appointment.objects.get(id=data["appointment_id"]).client, self.anna)
        self.anna.refresh_from_db()
        self.assertTrue(self.anna.is_active)
        row = ActivityLog.objects.get(type="client.updated")
        self.assertEqual(row.summary, f"Cliente riattivato: {self.anna.full_name} ha prenotato al telefono")
        self.assertEqual(row.payload, {"client_id": self.anna.id, "fields": ["is_active"], "source": "yourang"})

    def test_a_number_that_changed_hands_is_left_to_the_salon(self):
        Client.objects.filter(pk=self.anna.pk).update(is_active=False)
        self.assertTrue(self.book_call(customer_phone="333 000 0001", customer_name="Carla Neri")["success"])
        self.anna.refresh_from_db()
        self.assertFalse(self.anna.is_active)
        row = ActivityLog.objects.get(type="client.reactivation_requested")
        self.assertIn("Carla Neri, arrivata al telefono", row.summary)
        self.assertEqual(row.payload["client_id"], self.anna.id)

    def test_a_booking_that_fails_leaves_the_archived_card_alone(self):
        Client.objects.filter(pk=self.bea.pk).update(is_active=False)
        self.book(self.anna, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        self.book(self.anna, self.marta, aware(self.day, 10), [(self.cut30, 30, 0)])
        data = self.book_call(customer_phone=self.bea.phone, customer_name=self.bea.first_name)
        self.assertEqual(data["error"], "unavailable")
        self.bea.refresh_from_db()
        self.assertFalse(self.bea.is_active)

    def test_bad_data_is_answered_200_with_the_reason(self):
        self.assertEqual(self.book_call(time="mattina")["error"], "invalid_request")
        self.assertEqual(self.book_call(customer_phone="")["error"], "invalid_request")
        self.assertEqual(self.book_call(customer_name=" ")["error"], "invalid_request")
        self.assertEqual(self.book_call(date="2026-02-30")["error"], "invalid_request")
        # Tipi «sbagliati» che un agente manda davvero: si accettano.
        data = self.book_call(services=[self.cut30.id], customer_phone=393451112233, time="9.30")
        self.assertTrue(data["success"], data)
        self.assertEqual(data["time"], "09:30")


class VoiceAddonTests(VoiceTestBase):
    """15/10: un aggiuntivo (nail art) si fa durante un altro servizio: l'agente
    lo sa dal listino, e da solo non lo prenota."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.nail_art = Service.objects.create(
            salon=cls.salon, category=cls.cat, name_it="Nail art", duration_min=15,
            price=Decimal("10.00"), is_addon=True,
        )
        cls.giulia.services.add(cls.nail_art)
        cls.marta.services.add(cls.nail_art)

    def test_the_agent_knows_which_services_are_addons(self):
        flags = {row["name"]: row["addon"] for row in self.services().json()}
        self.assertEqual(flags, {"Taglio": False, "Colore": False, "Manicure": False, "Nail art": True})

    def test_the_agent_knows_under_which_services_an_addon_goes(self):
        """`Service.addon_for`: con dei servizi l'aggiuntivo si applica solo a loro, vuoto a tutti.

        Il listino diceva solo `addon: true`: l'agente metteva «Capelli lunghi» sotto la manicure,
        la prenotazione tornava `invalid_request` e la cliente aspettava al telefono un altro giro.
        """
        long_hair = Service.objects.create(
            salon=self.salon, category=self.cat, name_it="Capelli lunghi", duration_min=15,
            price=Decimal("8.00"), is_addon=True, addon_adds_time=True,
        )
        long_hair.addon_for.set([self.cut30, self.color30s20])
        self.giulia.services.add(long_hair)
        rows = {row["name"]: row for row in self.services().json()}
        self.assertEqual(rows["Capelli lunghi"]["addon_for"], sorted([self.cut30.id, self.color30s20.id]))
        self.assertEqual(rows["Nail art"]["addon_for"], [])  # vuoto: dopo qualunque servizio
        self.assertNotIn("addon_for", rows["Manicure"])
        # La prenotazione applica la stessa regola che l'agente legge.
        wrong = self.book_call(services=f"{self.man60.id},{long_hair.id}", time="15:00")
        self.assertEqual(wrong["error"], "invalid_request")
        right = self.book_call(services=f"{self.cut30.id},{long_hair.id}", time="15:00")
        self.assertTrue(right["success"], right)

    def test_the_tool_tells_the_agent_what_addon_for_means(self):
        [spec] = voice.tool_specs("https://api.example.it", "ytk_x", ("list_services",))
        self.assertIn("addon_for", spec["description"])

    def test_an_addon_alone_is_answered_with_the_reason(self):
        data = self.availability(self.nail_art.id).json()
        self.assertEqual(data["error"], "invalid_request")
        self.assertIn("aggiuntivo", data["message"])
        data = self.book_call(services=f"{self.nail_art.id}")
        self.assertEqual(data["error"], "invalid_request")
        self.assertFalse(Client.objects.filter(first_name="Carla").exists())

    def test_an_addon_after_its_service_takes_no_time(self):
        data = self.book_call(services=f"{self.man60.id},{self.nail_art.id}", time="18:00")
        self.assertTrue(data["success"], data)
        appointment = Appointment.objects.get(id=data["appointment_id"])
        self.assertEqual([row.duration_min for row in appointment.items.all()], [60, 0])
        self.assertEqual(appointment.end, aware(self.day, 19))


class VoiceRescheduleCancelTests(VoiceTestBase):
    """Al telefono o in chat la cliente sposta e annulla, con le regole dell'app."""

    def setUp(self):
        super().setUp()
        self.appt = self.book(self.anna, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        self.phone = "333 000 0001"  # Anna, scritto come lo detta lei

    def find(self, phone=None):
        res = self.client.get(
            f"/api/integrations/voice/appointments?customer_phone={phone or self.phone}", **self.auth
        )
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def call(self, action, **fields):
        body = {"appointment_id": str(self.appt.id), "customer_phone": self.phone, **fields}
        res = post_json(self.client, f"/api/integrations/voice/appointments/{action}", body, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_finds_the_callers_upcoming_appointments_only(self):
        self.book(self.bea, self.marta, aware(self.day, 11), [(self.cut30, 30, 0)])
        data = self.find()
        self.assertEqual([a["appointment_id"] for a in data["appointments"]], [self.appt.id])
        self.assertEqual((data["appointments"][0]["time"], data["appointments"][0]["services"]), ("10:00", ["Taglio"]))
        self.assertEqual(self.find("+39 345 999 9999")["appointments"], [])

    def test_a_daughter_booked_with_her_mothers_number_is_found_too(self):
        daughter = Client.objects.create(salon=self.salon, first_name="Lia", last_name="R", contact_client=self.anna)
        self.book(daughter, self.marta, aware(self.day, 12), [(self.cut30, 30, 0)])
        self.assertEqual([a["client_name"] for a in self.find()["appointments"]], ["Anna", "Lia"])

    def test_moving_checks_the_visits_own_times_and_moves_it(self):
        times = self.client.get(
            f"/api/integrations/voice/availability?date={self.day.isoformat()}&appointment_id={self.appt.id}", **self.auth
        ).json()["times"]
        self.assertIn("10:00", times)  # la visita stessa non occupa il suo orario
        data = self.call("reschedule", date=self.day.isoformat(), time="15:00")
        self.assertTrue(data["success"], data)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.start, aware(self.day, 15))
        self.assertTrue(OutboxEvent.objects.filter(event_type="appointment.moved").exists())
        self.assertTrue(self.call("reschedule", date=self.day.isoformat(), time="15:00")["success"])  # ritentativo

    def test_a_taken_time_offers_alternatives(self):
        for op, client in ((self.giulia, self.bea), (self.marta, self.bea)):
            self.book(client, op, aware(self.day, 15), [(self.cut30, 30, 0)])
        data = self.call("reschedule", date=self.day.isoformat(), time="15:00")
        self.assertEqual(data["error"], "unavailable")
        self.assertTrue(data["alternatives"])
        self.assertNotIn("15:00", data["alternatives"])
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.start, aware(self.day, 10))

    def test_cancelling_frees_the_slot_and_counts_as_the_clients_cancellation(self):
        data = self.call("cancel")
        self.assertTrue(data["success"], data)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CANCELLED)
        self.assertTrue(OutboxEvent.objects.filter(event_type="appointment.cancelled").exists())
        self.assertTrue(self.call("cancel")["success"])  # ritentativo
        self.assertEqual(self.find()["appointments"], [])

    def test_someone_elses_appointment_is_not_touched(self):
        for action, extra in (("cancel", {}), ("reschedule", {"date": self.day.isoformat(), "time": "15:00"})):
            data = self.call(action, customer_phone="+39 333 000 0002", **extra)  # Bea
            self.assertEqual(data["error"], "invalid_request")
        self.appt.refresh_from_db()
        self.assertEqual((self.appt.status, self.appt.start), (Appointment.Status.CONFIRMED, aware(self.day, 10)))

    def test_too_close_to_the_visit_the_salon_decides(self):
        soon = self.book(self.anna, self.marta, timezone.now() + dt.timedelta(hours=3), [(self.cut30, 30, 0)])
        for action, extra in (("cancel", {}), ("reschedule", {"date": self.day.isoformat(), "time": "15:00"})):
            data = self.call(action, appointment_id=soon.id, **extra)
            self.assertEqual(data["error"], "too_late", data)
        soon.refresh_from_db()
        self.assertEqual(soon.status, Appointment.Status.CONFIRMED)

    def test_bad_ids_and_phones_are_answered_200(self):
        self.assertEqual(self.call("cancel", appointment_id="domani")["error"], "invalid_request")
        self.assertEqual(self.call("cancel", appointment_id="²")["error"], "invalid_request")
        self.assertEqual(self.call("cancel", customer_phone="")["error"], "invalid_request")
        self.assertEqual(self.find("abc")["error"], "invalid_request")


class VoiceToolPermissionTests(VoiceTestBase):
    """Il salone decide cosa l'agente legge e fa; le rotte lo rispettano anche se Yourang non è aggiornato."""

    def set_tools(self, tools, auth=None):
        with patch.object(voice, "install"):  # l'installazione su Yourang la prova VoiceInstallTests
            return self._put(tools, auth)

    def _put(self, tools, auth):
        return self.client.put(
            "/api/integrations/voice/assistant/tools", data=json.dumps({"tools": tools}),
            content_type="application/json", **(auth or self.staff_auth(("integrations",))),
        )

    def test_everything_is_allowed_by_default(self):
        self.assertEqual(voice.enabled_tools(self.salon), list(voice.TOOL_NAMES))

    def test_a_tool_switched_off_answers_not_allowed(self):
        res = self.set_tools(["list_services", "check_availability"])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["tools"], ["list_services", "check_availability"])
        self.assertEqual(self.services().status_code, 200)
        self.assertIsInstance(self.services().json(), list)
        self.assertEqual(self.book_call()["error"], "not_allowed")
        self.assertFalse(Appointment.objects.exists())
        found = self.client.get("/api/integrations/voice/appointments?customer_phone=3330000001", **self.auth)
        self.assertEqual(found.json()["error"], "not_allowed")

    def test_writing_brings_the_reads_it_needs(self):
        self.set_tools(["create_appointment"])
        self.salon.refresh_from_db()
        self.assertEqual(
            voice.enabled_tools(self.salon), ["list_services", "check_availability", "create_appointment"]
        )
        self.salon.voice_disabled_tools = ["list_services"]  # salvato a mano: prenotare resta spento
        self.assertNotIn("create_appointment", voice.enabled_tools(self.salon))

    def test_only_who_manages_integrations_decides(self):
        self.assertEqual(self.set_tools([], self.staff_auth(("agenda",), email="desk2@x.it")).status_code, 403)
        self.salon.refresh_from_db()
        self.assertEqual(voice.enabled_tools(self.salon), list(voice.TOOL_NAMES))


class VoiceNewClientTests(VoiceTestBase):
    """Le clienti nuove: i servizi che il salone riserva loro vanno alle operatrici scelte.

    Il salone voleva le manicure delle clienti nuove a una collega, per lasciare
    libera chi fa i trattamenti avanzati; l'agente non sapeva né chi è nuova né
    come scegliere l'operatrice. Giulia è la prima in ordine: senza regola la
    ricerca dà la manicure a lei.
    """

    def setUp(self):
        super().setUp()
        self.marta.new_client_services.add(self.man60)
        # Anna è già venuta: una visita chiusa il mese scorso.
        past = self.book(self.anna, self.giulia, aware(self.day - dt.timedelta(days=40), 10), [(self.cut30, 30, 0)])
        past.status = Appointment.Status.CLOSED
        past.save(update_fields=["status"])

    def booked_operator(self, data):
        self.assertTrue(data["success"], data)
        return Appointment.objects.get(id=data["appointment_id"]).items.get().operator

    def test_a_new_client_gets_the_operator_chosen_by_the_salon(self):
        data = self.book_call(services=f"{self.man60.id}")
        self.assertEqual(self.booked_operator(data), self.marta)

    def test_a_regular_client_is_booked_as_before(self):
        data = self.book_call(services=f"{self.man60.id}", customer_phone="+393330000001")
        self.assertEqual(self.booked_operator(data), self.giulia)

    def test_a_service_without_a_rule_is_booked_as_before(self):
        self.assertEqual(self.booked_operator(self.book_call()), self.giulia)

    def test_a_client_on_file_who_never_came_is_still_new(self):
        # Bea è in rubrica (la scheda arriva anche dalla rubrica Yourang) ma in salone non è mai venuta.
        data = self.book_call(services=f"{self.man60.id}", customer_phone="+393330000002")
        self.assertEqual(self.booked_operator(data), self.marta)

    def test_availability_with_the_phone_follows_the_rule(self):
        self.book(self.bea, self.marta, aware(self.day, 10), [(self.man60, 60, 0)])
        url = f"/api/integrations/voice/availability?date={self.day.isoformat()}&services={self.man60.id}"
        new = self.client.get(url + "&customer_phone=%2B393451112233", **self.auth).json()
        regular = self.client.get(url + "&customer_phone=%2B393330000001", **self.auth).json()
        anyone = self.client.get(url, **self.auth).json()
        self.assertNotIn("10:00", new["times"])
        self.assertIn("10:00", regular["times"])
        self.assertIn("10:00", anyone["times"])
        bad = self.client.get(url + "&customer_phone=boh", **self.auth).json()
        self.assertEqual(bad["error"], "invalid_request")

    def test_a_busy_chosen_operator_offers_her_own_free_times(self):
        self.book(self.bea, self.marta, aware(self.day, 10), [(self.man60, 60, 0)])
        data = self.book_call(services=f"{self.man60.id}")
        self.assertEqual(data["error"], "unavailable")
        self.assertNotIn("10:00", data["alternatives"])

    def test_a_rule_left_on_an_operator_who_cannot_do_it_is_ignored(self):
        self.marta.services.remove(self.man60)
        data = self.book_call(services=f"{self.man60.id}")
        self.assertEqual(self.booked_operator(data), self.giulia)

    def test_find_appointments_says_if_the_client_is_new(self):
        url = "/api/integrations/voice/appointments?customer_phone="
        self.assertTrue(self.client.get(url + "%2B393451112233", **self.auth).json()["is_new_client"])
        self.assertTrue(self.client.get(url + "%2B393330000002", **self.auth).json()["is_new_client"])
        self.assertFalse(self.client.get(url + "%2B393330000001", **self.auth).json()["is_new_client"])


class VoiceBlacklistAndNoteTests(VoiceTestBase):
    """Lista nera, nota della cliente e operatrice assegnata nelle prenotazioni al telefono."""

    def test_a_blacklisted_caller_is_sent_politely_to_the_salon(self):
        Client.objects.filter(pk=self.anna.pk).update(blacklisted_at=timezone.now(), blacklist_reason="No-show")
        data = self.book_call(customer_phone="333 000 0001", customer_name="Anna Rossi")
        self.assertFalse(data["success"])
        self.assertEqual(data["error"], "not_allowed")
        self.assertIn("contattare direttamente il salone", data["message"])
        self.assertNotIn("nera", data["message"].lower())
        self.assertFalse(Appointment.objects.filter(client=self.anna).exists())

    def test_without_the_mark_the_same_caller_books_as_before(self):
        data = self.book_call(customer_phone="333 000 0001", customer_name="Anna Rossi")
        self.assertTrue(data["success"], data)

    def test_the_mark_is_checked_on_who_the_booking_is_for(self):
        """Rilievo #29: la lista nera si guarda sulla cliente della prenotazione,
        non sul titolare del numero. La figlia in lista nera prenotava col
        numero della mamma, e la mamma in lista nera non poteva prenotare per
        la figlia."""
        daughter = Client.objects.create(
            salon=self.salon, first_name="Lia", last_name="R", contact_client=self.anna,
            blacklisted_at=timezone.now(),
        )
        data = self.book_call(customer_phone="333 000 0001", customer_name="Lia R")
        self.assertEqual(data["error"], "not_allowed")
        self.assertIn("contattare direttamente il salone", data["message"])
        self.assertFalse(Appointment.objects.filter(client=daughter).exists())
        # La mamma, che non è segnata, prenota per sé come prima.
        self.assertTrue(self.book_call(customer_phone="333 000 0001", customer_name="Anna R")["success"])

        Client.objects.filter(pk=daughter.pk).update(blacklisted_at=None)
        Client.objects.filter(pk=self.anna.pk).update(blacklisted_at=timezone.now())
        data = self.book_call(time="15:00", customer_phone="333 000 0001", customer_name="Lia R")
        self.assertTrue(data["success"], data)
        self.assertEqual(Appointment.objects.get(id=data["appointment_id"]).client, daughter)
        self.assertEqual(
            self.book_call(time="16:00", customer_phone="333 000 0001", customer_name="Anna R")["error"],
            "not_allowed",
        )

    def test_client_note_goes_to_its_field_and_notes_stay_where_they_were(self):
        data = self.book_call(notes="Richiesta", client_note="Arrivo con il passeggino")
        appointment = Appointment.objects.get(id=data["appointment_id"])
        self.assertEqual(appointment.client_note, "Arrivo con il passeggino")
        self.assertIn("Richiesta", appointment.note)
        self.assertNotIn("passeggino", appointment.note)

    def test_without_client_note_nothing_changes(self):
        appointment = Appointment.objects.get(id=self.book_call()["appointment_id"])
        self.assertEqual(appointment.client_note, "")
        self.assertEqual(appointment.note, voice.PHONE_NOTE)

    def test_the_operator_found_by_the_search_is_marked_assigned(self):
        appointment = Appointment.objects.get(id=self.book_call()["appointment_id"])
        self.assertEqual([item.operator_requested for item in appointment.items.all()], [False])


class VoiceLocationTestBase(VoiceTestBase):
    """Due sedi: Giulia lavora in centro (la principale), Marta al mare."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from apps.core.models import Location

        cls.centro = Location.objects.create(salon=cls.salon, name="Centro", address="Via Roma 1", is_default=True)
        # Aperta alle prenotazioni delle clienti: per l'assistente, come per la
        # web app, esistono solo la principale e le sedi `bookable_online`.
        cls.mare = Location.objects.create(
            salon=cls.salon, name="Riviera Mare", address="Lungomare Diaz 5", bookable_online=True,
        )
        cls.giulia.location = cls.centro
        cls.giulia.save(update_fields=["location"])
        cls.marta.location = cls.mare
        cls.marta.save(update_fields=["location"])

    def available(self, **params):
        query = "&".join(f"{k}={v}" for k, v in {"date": self.day.isoformat(), "services": self.cut30.id, **params}.items())
        res = self.client.get(f"/api/integrations/voice/availability?{query}", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()


class VoiceLocationTests(VoiceLocationTestBase):
    """Con più sedi la cliente al telefono sceglie dove venire."""

    def test_the_agent_lists_the_locations_main_first(self):
        res = self.client.get("/api/integrations/voice/locations", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(
            [(loc["name"], loc["main"]) for loc in res.json()["locations"]],
            [("Centro", True), ("Riviera Mare", False)],
        )

    def test_times_are_those_of_the_chosen_location(self):
        self.book(self.bea, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        main = self.available()
        self.assertNotIn("10:00", main["times"])
        self.assertEqual(main["location"], "Centro")
        sea = self.available(location="riviera mare")
        self.assertIn("10:00", sea["times"])
        self.assertEqual(sea["location"], "Riviera Mare")

    def test_the_booking_lands_in_the_chosen_location_with_its_operator(self):
        data = self.book_call(location="Mare")  # un pezzo del nome basta, se è di una sede sola
        self.assertTrue(data["success"], data)
        self.assertEqual(data["location"], "Riviera Mare")
        appointment = Appointment.objects.get(id=data["appointment_id"])
        self.assertEqual((appointment.location, appointment.operator), (self.mare, self.marta))

    def test_without_a_location_it_books_in_the_main_one(self):
        data = self.book_call()
        appointment = Appointment.objects.get(id=data["appointment_id"])
        self.assertEqual((appointment.location, appointment.operator), (self.centro, self.giulia))
        self.assertEqual(data["location"], "Centro")

    def test_an_unknown_location_is_answered_with_the_right_names(self):
        data = self.book_call(location="Milano")
        self.assertEqual(data["error"], "invalid_request")
        self.assertIn("«Centro», «Riviera Mare»", data["message"])
        self.assertEqual(self.available(location="Milano")["error"], "invalid_request")
        res = self.client.get("/api/integrations/voice/services?location=Milano", **self.auth)
        self.assertEqual(res.json()["error"], "invalid_request")
        self.assertFalse(Appointment.objects.exists())

    def test_the_address_finds_the_location_too(self):
        self.assertEqual(self.available(location="lungomare")["location"], "Riviera Mare")

    def test_find_appointments_says_where(self):
        visit = self.book(self.anna, self.marta, aware(self.day, 11), [(self.cut30, 30, 0)])
        Appointment.objects.filter(pk=visit.pk).update(location=self.mare)
        res = self.client.get("/api/integrations/voice/appointments?customer_phone=%2B393330000001", **self.auth)
        self.assertEqual([a["location"] for a in res.json()["appointments"]], ["Riviera Mare"])

    def test_moving_stays_in_the_location_of_the_visit(self):
        visit = Appointment.objects.get(id=self.book_call(location="Riviera Mare")["appointment_id"])
        data = self.available(appointment_id=visit.id, location="Centro")
        self.assertEqual(data["location"], "Riviera Mare")
        self.assertTrue(data["times"])

    def test_a_visit_without_location_moves_to_the_times_the_agent_reads(self):
        """01-09 della revisione del 22/12/2026: orari della principale letti al telefono e poi rifiutati."""
        self.settings_row.opening_hours_week = {str(d): [["09:00", "18:00"]] for d in range(7)}
        self.settings_row.location_opening_hours = {
            str(self.centro.id): {str(d): [["09:00", "21:00"]] for d in range(7)},
        }
        self.settings_row.save()
        visit = self.book(self.anna, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        self.assertIsNone(visit.location_id)
        res = post_json(
            self.client, "/api/integrations/voice/appointments/reschedule",
            {
                "appointment_id": str(visit.id), "customer_phone": self.anna.phone,
                "date": self.day.isoformat(), "time": "18:30",
            },
            **self.auth,
        )
        self.assertTrue(res.json()["success"], res.content)
        visit.refresh_from_db()
        self.assertEqual(visit.start, aware(self.day, 18, 30))

    def test_the_new_client_rule_counts_only_the_operators_of_the_location(self):
        # La collega scelta per le clienti nuove lavora al mare: in centro la
        # manicure resta a chi c'è, invece di non trovare nessun orario.
        self.marta.new_client_services.add(self.man60)
        self.assertEqual(voice.new_client_operator_ids(self.salon, [self.man60.id], self.centro), {})
        self.assertEqual(
            voice.new_client_operator_ids(self.salon, [self.man60.id], self.mare), {self.man60.id: [self.marta.id]}
        )
        data = self.book_call(services=f"{self.man60.id}")
        self.assertTrue(data["success"], data)
        self.assertEqual(Appointment.objects.get(id=data["appointment_id"]).operator, self.giulia)


class VoiceClosedLocationTests(VoiceLocationTestBase):
    """Rilievi #8 e #44: una sede che il titolare non ha aperto alle prenotazioni
    online (la sede creata per la cassa) non esiste nemmeno per l'assistente.

    L'assistente contava, elencava e prenotava in tutte le sedi: il giorno del
    deploy il cassetto chiedeva «Aggiorna» a ogni salone con una seconda sede,
    e dopo la reinstallazione una cliente al telefono finiva prenotata in una
    sede che la reception non guarda.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from apps.core.models import Location

        from apps.staff.models import Operator

        cls.fiera = Location.objects.create(salon=cls.salon, name="Fiera", address="Viale Fiera 9")
        # Alla fiera lavora Sara: gli orari ci sarebbero, è la sede a non esserci.
        sara = Operator.objects.create(salon=cls.salon, first_name="Sara", last_name="F", order=2, location=cls.fiera)
        sara.services.add(cls.cut30)
        cls.shifts(sara, 9 * 60, 19 * 60)

    def test_only_the_locations_open_online_are_listed(self):
        res = self.client.get("/api/integrations/voice/locations", **self.auth)
        self.assertEqual([loc["name"] for loc in res.json()["locations"]], ["Centro", "Riviera Mare"])

    def test_a_closed_location_is_never_booked_by_name(self):
        data = self.book_call(location="Fiera")
        self.assertFalse(data["success"])
        self.assertEqual(data["error"], "invalid_request")
        self.assertIn("«Centro», «Riviera Mare»", data["message"])
        self.assertEqual(self.available(location="fiera")["error"], "invalid_request")
        self.assertFalse(Appointment.objects.filter(location=self.fiera).exists())

    @override_settings(**API_SETTINGS)
    def test_with_one_location_open_online_nothing_asks_to_update(self):
        from apps.core.models import Location

        Location.objects.filter(pk=self.mare.pk).update(bookable_online=False)
        self.assertFalse(voice.many_locations(self.salon))
        _connection(
            self.salon, "org-chiusa", status=YourangConnection.Status.CONNECTED,
            scope="openid contacts:write agents:read agents:write",
        )
        self.assertFalse(voice.status(self.salon)["tools_outdated"])
        # Come un salone con una sede: nessun campo `location`, e un nome
        # qualunque non sposta la prenotazione altrove...
        data = self.book_call(location="Boh")
        self.assertTrue(data["success"], data)
        self.assertNotIn("location", data)
        self.assertEqual(Appointment.objects.get(id=data["appointment_id"]).location, self.centro)
        # ...ma una sede chiusa nominata dalla cliente non si prenota in silenzio.
        refused = self.book_call(time="15:00", location="Riviera Mare")
        self.assertEqual(refused["error"], "invalid_request")
        self.assertIn("«Centro»", refused["message"])


class VoiceOneLocationTests(VoiceTestBase):
    """Con una sede sola niente cambia: nessun campo `location`, il nome si ignora."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from apps.core.models import Location

        cls.only = Location.objects.create(salon=cls.salon, name="Unica", is_default=True)

    def test_replies_are_those_of_before(self):
        data = self.book_call()
        self.assertTrue(data["success"], data)
        self.assertNotIn("location", data)
        self.assertEqual(Appointment.objects.get(id=data["appointment_id"]).location, self.only)
        self.assertNotIn("location", self.availability(self.cut30.id).json())
        found = self.client.get("/api/integrations/voice/appointments?customer_phone=%2B393451112233", **self.auth)
        self.assertNotIn("location", found.json()["appointments"][0])
        # Un nome qualunque non fa danni: la sede è quella.
        self.assertTrue(self.book_call(time="15:00", location="Boh")["success"])
        self.assertIsInstance(self.services().json(), list)


@override_settings(**API_SETTINGS, PUBLIC_API_URL="https://beautyapi.test")
class VoiceLocationInstallTests(VoiceLocationTestBase):
    """Gli strumenti su Yourang: le sedi ci sono solo per chi ne ha più d'una."""

    def setUp(self):
        super().setUp()
        self.conn = _connection(
            self.salon, "org-sedi", status=YourangConnection.Status.CONNECTED,
            scope="openid contacts:write agents:read agents:write",
        )
        self.owner = self.staff_auth(email="titolare@sedi.it", owner=True)

    def yourang(self):
        def answer(method, path, **kwargs):
            resp = Mock()
            resp.json.return_value = {"ok": True, "data": [] if method == "GET" else {}}
            return resp
        return patch("apps.integrations.client.YourangClient._request", side_effect=answer)

    def install(self):
        with self.yourang() as req:
            res = self.client.post("/api/integrations/voice/assistant", **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        return req, res.json()

    def test_with_more_locations_the_tools_take_the_location(self):
        req, status = self.install()
        puts = {c.args[1].rsplit("/", 1)[1]: c.kwargs["json"] for c in req.call_args_list if c.args[0] == "PUT"}
        self.assertEqual(list(puts), [*voice.TOOL_NAMES, "list_locations"])
        for name in voice.LOCATION_TOOLS:
            self.assertIn("location", puts[name]["parameters_schema"]["properties"], name)
            self.assertNotIn("location", puts[name]["parameters_schema"]["required"], name)
        self.assertEqual(puts["check_availability"]["parameter_routing"]["location"], {"location": "query"})
        self.assertEqual(puts["create_appointment"]["parameter_routing"]["location"], {"location": "body"})
        self.assertNotIn("location", puts["reschedule_appointment"]["parameters_schema"]["properties"])
        self.assertEqual(puts["list_locations"]["webhook_url"], "https://beautyapi.test/api/integrations/voice/locations")
        self.assertFalse(status["tools_outdated"])
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.voice_locations)

    def test_tools_installed_before_the_second_location_are_flagged_until_reinstalled(self):
        # Installati quando la sede era una: il salone li ha ancora così su Yourang.
        voice.rotate_key(self.salon, None)
        status = self.client.get("/api/integrations/voice/assistant", **self.owner).json()
        self.assertTrue(status["tools_outdated"])
        # Intanto l'agente vecchio, che la sede non la manda, prenota nella principale.
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {voice.rotate_key(self.salon, None)}"}
        appointment = Appointment.objects.get(id=self.book_call()["appointment_id"])
        self.assertEqual(appointment.location, self.centro)
        self.assertFalse(self.install()[1]["tools_outdated"])

    def test_switching_off_removes_the_locations_tool_too(self):
        self.install()
        with self.yourang() as req:
            self.client.delete("/api/integrations/voice/assistant", **self.owner)
        deleted = [c.args[1].rsplit("/", 1)[1] for c in req.call_args_list if c.args[0] == "DELETE"]
        self.assertEqual(deleted, [*voice.TOOL_NAMES, "list_locations"])
        self.conn.refresh_from_db()
        self.assertFalse(self.conn.voice_locations)

    def test_back_to_one_location_the_tools_are_those_of_before(self):
        self.install()
        self.mare.delete()
        req, status = self.install()
        puts = [c.args[1].rsplit("/", 1)[1] for c in req.call_args_list if c.args[0] == "PUT"]
        self.assertEqual(puts, list(voice.TOOL_NAMES))
        deleted = [c.args[1].rsplit("/", 1)[1] for c in req.call_args_list if c.args[0] == "DELETE"]
        self.assertEqual(deleted, ["list_locations"])
        self.assertFalse(status["tools_outdated"])

    def test_one_location_installs_exactly_the_tools_of_before(self):
        self.mare.delete()
        req, status = self.install()
        puts = [c.kwargs["json"] for c in req.call_args_list if c.args[0] == "PUT"]
        key = puts[0]["auth_config"]["token"]
        self.assertEqual(puts, voice.tool_specs("https://beautyapi.test", key))
        self.assertFalse(any("location" in tool["parameters_schema"]["properties"] for tool in puts))
        self.assertFalse([c for c in req.call_args_list if c.args[0] == "DELETE"])
        self.assertFalse(status["tools_outdated"])
