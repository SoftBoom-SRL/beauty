"""Storico della visita: le righe del registro attività che la riguardano, con chi e quando."""

from apps.core.models import ActivityLog, Salon

from ..models import Appointment
from .base import RealShiftsTestBase, aware


class AppointmentHistoryTests(RealShiftsTestBase):
    def setUp(self):
        self.auth = self.staff_auth(("agenda",))

    def create(self, items=None, hour=10):
        res = self.post(
            "/api/agenda/appointments",
            {
                "client_id": self.anna.id,
                "items": items or [{"service_id": self.cut30.id, "operator_id": self.giulia.id}],
                "start": aware(self.day, hour).isoformat(),
            },
            self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["id"]

    def history(self, appointment_id, auth=None):
        res = self.client.get(f"/api/agenda/appointments/{appointment_id}/history", **(auth or self.auth))
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_lists_the_gestures_in_order_with_who(self):
        visit = self.create()
        self.post(f"/api/agenda/appointments/{visit}/move", {"start": aware(self.day, 11).isoformat()}, self.auth)
        self.post(f"/api/agenda/appointments/{visit}/cancel", {"reason": "Malata"}, self.auth)
        other = self.create(hour=15)
        rows = self.history(visit)
        self.assertEqual(
            [r["type"] for r in rows],
            ["appointment.created", "appointment.moved", "appointment.cancelled"],
        )
        self.assertTrue(all(r["actor_name"] == "desk@caccia22.it" for r in rows))
        others = self.history(other)
        self.assertEqual([r["type"] for r in others], ["appointment.created"])
        self.assertFalse({r["id"] for r in rows} & {r["id"] for r in others})

    def test_split_and_undo_are_found_by_their_keys(self):
        visit = self.create([
            {"service_id": self.cut30.id, "operator_id": self.giulia.id},
            {"service_id": self.man60.id, "operator_id": self.giulia.id},
        ])
        item = Appointment.objects.get(id=visit).items.order_by("order")[1]
        split = self.post(
            f"/api/agenda/appointments/{visit}/split", {"item_id": item.id, "start": aware(self.day, 15).isoformat()}, self.auth
        ).json()
        created = split["created"]["id"]
        self.assertEqual([r["type"] for r in self.history(created)], ["appointment.split"])
        self.post("/api/agenda/undo", {}, self.auth)
        self.assertEqual(
            [r["type"] for r in self.history(visit)],
            ["appointment.created", "appointment.split", "appointment.undone"],
        )

    def test_cash_rows_only_with_the_sales_scope(self):
        visit = self.create()
        ActivityLog.objects.create(
            salon=self.salon, type="sale.no_show_charged", summary="Addebito no-show € 30",
            payload={"appointment_id": visit},
        )
        self.assertNotIn("sale.no_show_charged", [r["type"] for r in self.history(visit)])
        cash = self.staff_auth(("agenda", "sales"), email="cassa@caccia22.it")
        self.assertIn("sale.no_show_charged", [r["type"] for r in self.history(visit, cash)])

    def test_rows_of_another_salon_never_show(self):
        visit = self.create()
        other = Salon.objects.create(name="Altro", slug="altro-storico")
        ActivityLog.objects.create(salon=other, type="appointment.moved", summary="x", payload={"appointment_id": visit})
        self.assertEqual([r["type"] for r in self.history(visit)], ["appointment.created"])

    def test_needs_the_agenda_scope_and_the_same_salon(self):
        visit = self.create()
        nope = self.staff_auth(("clients",), email="solo-clienti@caccia22.it")
        self.assertEqual(self.client.get(f"/api/agenda/appointments/{visit}/history", **nope).status_code, 403)
        self.assertEqual(self.client.get("/api/agenda/appointments/999999/history", **self.auth).status_code, 404)

    def test_visits_from_before_have_their_rows_too(self):
        visit = self.book(self.anna, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        ActivityLog.objects.create(
            salon=self.salon, type="appointment.checked_in", summary="Check-in", payload={"appointment_id": visit.id},
        )
        self.assertEqual([r["type"] for r in self.history(visit.id)], ["appointment.checked_in"])
