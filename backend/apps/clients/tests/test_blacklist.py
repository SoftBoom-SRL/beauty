"""Lista nera: il salone segna la cliente, che non prenota più da sola.

Lo staff la vede e la può ancora prenotare; l'app e l'assistente vocale le
dicono di contattare il salone (mai «lista nera»); gli annunci dei posti
liberi la saltano. Senza segno tutto resta com'era.
"""

from apps.agenda.models import Appointment, WaitlistEntry
from apps.agenda.services.freed_slots import free_slot_event
from apps.agenda.tests.base import RealShiftsTestBase
from apps.clients.blacklist import BOOKING_BLOCKED_MESSAGE
from apps.clients.models import Client
from apps.core.models import ActivityLog
from common.testing import aware


class BlacklistTestBase(RealShiftsTestBase):
    def blacklist(self, client, reason="", auth=None):
        return self.post(f"/api/clients/{client.id}/blacklist", {"reason": reason}, auth or self.staff_auth(("clients",)))

    def app_book(self, client, hour=10):
        return self.post(
            "/api/agenda/client/appointments",
            {"items": [{"service_id": self.cut30.id}], "start": aware(self.day, hour).isoformat()},
            self.client_auth(client),
        )


class BlacklistEndpointTests(BlacklistTestBase):
    def test_staff_puts_and_removes_the_mark_with_a_log_row(self):
        res = self.blacklist(self.anna, "Tre no-show senza avvisare")
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        self.assertTrue(data["blacklisted"])
        self.assertEqual(data["blacklist_reason"], "Tre no-show senza avvisare")
        self.assertIsNotNone(data["blacklisted_at"])
        self.anna.refresh_from_db()
        self.assertIsNotNone(self.anna.blacklisted_by_id)
        row = ActivityLog.objects.filter(type="client.updated", payload__client_id=self.anna.id).latest("id")
        self.assertTrue(row.payload["blacklisted"])
        self.assertIn("lista nera", row.summary)

        res = self.client.delete(f"/api/clients/{self.anna.id}/blacklist", **self.staff_auth(("clients",)))
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(res.json()["blacklisted"])
        self.anna.refresh_from_db()
        self.assertIsNone(self.anna.blacklisted_at)
        self.assertEqual(self.anna.blacklist_reason, "")
        self.assertFalse(
            ActivityLog.objects.filter(type="client.updated", payload__client_id=self.anna.id)
            .latest("id").payload["blacklisted"]
        )

    def test_changing_the_reason_keeps_the_date(self):
        first = self.blacklist(self.anna, "Scortese").json()["blacklisted_at"]
        again = self.blacklist(self.anna, "Scortese e morosa").json()
        self.assertEqual(again["blacklisted_at"], first)
        self.assertEqual(again["blacklist_reason"], "Scortese e morosa")

    def test_needs_the_clients_scope(self):
        res = self.blacklist(self.anna, auth=self.staff_auth(("agenda",), email="solo-agenda@caccia22.it"))
        self.assertEqual(res.status_code, 403)
        self.anna.refresh_from_db()
        self.assertIsNone(self.anna.blacklisted_at)

    def test_a_client_of_another_salon_is_404(self):
        from apps.core.models import Salon

        other = Salon.objects.create(name="Altro", slug="altro-lista-nera")
        stranger = Client.objects.create(salon=other, first_name="Eva", phone="+393339999999")
        self.assertEqual(self.blacklist(stranger).status_code, 404)

    def test_list_filter_and_fields(self):
        self.blacklist(self.anna, "x")
        auth = self.staff_auth(("clients",))
        res = self.client.get("/api/clients/?blacklisted=true", **auth).json()
        self.assertEqual([c["id"] for c in res["items"]], [self.anna.id])
        res = self.client.get("/api/clients/?blacklisted=false", **auth).json()
        self.assertEqual([c["id"] for c in res["items"]], [self.bea.id])

    def test_without_the_mark_the_list_is_the_same_as_before(self):
        res = self.client.get("/api/clients/", **self.staff_auth(("clients",))).json()
        self.assertEqual(res["count"], 2)
        self.assertTrue(all(c["blacklisted"] is False and c["blacklist_reason"] == "" for c in res["items"]))


class BlacklistBookingTests(BlacklistTestBase):
    def test_the_app_refuses_with_a_neutral_message(self):
        self.blacklist(self.anna, "Tre no-show")
        res = self.app_book(self.anna)
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"], BOOKING_BLOCKED_MESSAGE)
        self.assertNotIn("nera", res.json()["detail"].lower())
        self.assertFalse(Appointment.objects.filter(client=self.anna).exists())

    def test_the_app_refuses_the_waitlist_too(self):
        self.blacklist(self.anna)
        res = self.post(
            "/api/agenda/client/waitlist", {"service_id": self.cut30.id}, self.client_auth(self.anna)
        )
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"], BOOKING_BLOCKED_MESSAGE)
        self.assertFalse(WaitlistEntry.objects.filter(client=self.anna).exists())

    def test_without_the_mark_the_app_books_as_before(self):
        self.blacklist(self.anna)
        res = self.app_book(self.bea)
        self.assertEqual(res.status_code, 200, res.content)

    def test_after_removing_the_mark_the_app_books_again(self):
        self.blacklist(self.anna)
        self.client.delete(f"/api/clients/{self.anna.id}/blacklist", **self.staff_auth(("clients",)))
        self.assertEqual(self.app_book(self.anna).status_code, 200)

    def test_the_staff_can_still_book_her(self):
        self.blacklist(self.anna)
        res = self.post(
            "/api/agenda/appointments",
            {
                "client_id": self.anna.id,
                "items": [{"service_id": self.cut30.id, "operator_id": self.giulia.id}],
                "start": aware(self.day, 11).isoformat(),
            },
            self.staff_auth(("agenda",), email="banco@caccia22.it"),
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["client"]["blacklisted"])


class BlacklistWaitlistTests(BlacklistTestBase):
    def test_freed_slot_announcements_skip_her(self):
        for client in (self.anna, self.bea):
            WaitlistEntry.objects.create(salon=self.salon, client=client, service=self.cut30)
        self.blacklist(self.anna)
        visit = self.book(Client.objects.create(salon=self.salon, first_name="Cora", phone="+393330000003"),
                          self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        event = free_slot_event(visit)
        bea_entry = WaitlistEntry.objects.get(client=self.bea)
        self.assertEqual(event.payload["matching_waitlist"], [bea_entry.id])

    def test_without_the_mark_both_are_announced(self):
        for client in (self.anna, self.bea):
            WaitlistEntry.objects.create(salon=self.salon, client=client, service=self.cut30)
        visit = self.book(Client.objects.create(salon=self.salon, first_name="Cora", phone="+393330000003"),
                          self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        event = free_slot_event(visit)
        self.assertEqual(len(event.payload["matching_waitlist"]), 2)
