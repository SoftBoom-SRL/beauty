"""Nota della cliente: «Note per il salone» scritta prenotando dall'app.

Sta in `client_note`, accanto alla nota interna dello staff (`note`), che non
cambia. Senza nota la visita è quella di sempre.
"""

from ..models import Appointment
from .base import RealShiftsTestBase, aware


class ClientNoteTests(RealShiftsTestBase):
    def app_book(self, **extra):
        return self.post(
            "/api/agenda/client/appointments",
            {"items": [{"service_id": self.cut30.id}], "start": aware(self.day, 10).isoformat(), **extra},
            self.client_auth(),
        )

    def test_the_note_from_the_app_lands_in_its_field(self):
        res = self.app_book(client_note="  Arrivo con il passeggino  ")
        self.assertEqual(res.status_code, 200, res.content)
        visit = Appointment.objects.get(id=res.json()["id"])
        self.assertEqual(visit.client_note, "Arrivo con il passeggino")
        self.assertEqual(visit.note, "")
        staff = self.client.get(f"/api/agenda/appointments/{visit.id}", **self.staff_auth()).json()
        self.assertEqual((staff["client_note"], staff["note"]), ("Arrivo con il passeggino", ""))

    def test_without_a_note_nothing_changes(self):
        res = self.app_book()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Appointment.objects.get(id=res.json()["id"]).client_note, "")

    def test_a_note_too_long_is_refused(self):
        res = self.app_book(client_note="x" * 501)
        self.assertEqual(res.status_code, 422)
        self.assertFalse(Appointment.objects.exists())

    def test_the_staff_note_is_untouched_by_a_staff_edit(self):
        visit = Appointment.objects.get(id=self.app_book(client_note="Allergica al nichel").json()["id"])
        res = self.put(f"/api/agenda/appointments/{visit.id}", {"note": "Chiamare il giorno prima"}, self.staff_auth())
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.json()["note"], res.json()["client_note"]), ("Chiamare il giorno prima", "Allergica al nichel"))

    def test_the_week_view_carries_it(self):
        self.app_book(client_note="Arrivo tardi")
        week = self.client.get(f"/api/agenda/week?start={self.day.isoformat()}", **self.staff_auth()).json()
        rows = [a for day in week for a in day["appointments"]]
        self.assertEqual([a["client_note"] for a in rows], ["Arrivo tardi"])
