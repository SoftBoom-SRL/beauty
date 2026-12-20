"""Profili sede in agenda: chi è limitato ad alcune sedi vede e tocca solo quelle.

Giulia lavora al Centro, Marta a Nord, Lia gira (nessuna sede). Una
receptionist limitata al Centro vede le visite del Centro e quelle senza sede,
non quelle di Nord; una sede che non è sua è un 403, una visita di Nord è un
404 come se non esistesse. Chi non ha sedi assegnate (cioè tutti, finché il
titolare non sceglie) vede quello che vedeva prima.
"""

import datetime as dt

from apps.core.models import Location

from ..models import Pause
from .base import RealShiftsTestBase, _aware


class LocationAccessTests(RealShiftsTestBase):
    def setUp(self):
        from apps.accounts.models import Membership

        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.nord = Location.objects.create(salon=self.salon, name="Nord")
        self.giulia.location = self.centro
        self.giulia.save(update_fields=["location"])
        self.marta.location = self.nord
        self.marta.save(update_fields=["location"])
        self.lia = self.operator("Lia", order=5)
        self.in_centro = self.book(self.anna, self.giulia, _aware(self.day, 10), [(self.cut30, 30, 0)])
        self.in_centro.location = self.centro
        self.in_centro.save(update_fields=["location"])
        self.in_nord = self.book(self.bea, self.marta, _aware(self.day, 11), [(self.cut30, 30, 0)])
        self.in_nord.location = self.nord
        self.in_nord.save(update_fields=["location"])
        self.nowhere = self.book(self.anna, self.lia, _aware(self.day, 15), [(self.cut30, 30, 0)])

        self.everywhere = self.staff_auth(("agenda", "sales"), email="tutte@caccia22.it")
        self.limited = self.staff_auth(("agenda", "sales"), email="centro@caccia22.it")
        Membership.objects.get(user__email="centro@caccia22.it").locations.set([self.centro])

    def _day(self, auth, **params):
        return self.client.get("/api/agenda/day", {"date": self.day.isoformat(), **params}, **auth)

    def _visit_ids(self, rows):
        return {a["id"] for row in rows for a in row["appointments"]}

    # ---- senza sedi assegnate: com'era ---------------------------------------

    def test_without_locations_the_day_is_the_same_as_before(self):
        rows = self._day(self.everywhere).json()
        self.assertEqual(self._visit_ids(rows), {self.in_centro.id, self.in_nord.id, self.nowhere.id})
        self.assertEqual({r["operator"]["id"] for r in rows}, {self.giulia.id, self.marta.id, self.lia.id})
        # e con la sede scelta, come sempre: la sede più quello che non ha sede
        rows = self._day(self.everywhere, location_id=self.nord.id).json()
        self.assertEqual(self._visit_ids(rows), {self.in_nord.id, self.nowhere.id})

    # ---- limitata al Centro --------------------------------------------------

    def test_the_day_shows_only_her_locations_and_what_has_none(self):
        res = self._day(self.limited)
        self.assertEqual(res.status_code, 200, res.content)
        rows = res.json()
        self.assertEqual(self._visit_ids(rows), {self.in_centro.id, self.nowhere.id})
        self.assertEqual({r["operator"]["id"] for r in rows}, {self.giulia.id, self.lia.id})

    def test_another_location_is_forbidden(self):
        self.assertEqual(self._day(self.limited, location_id=self.nord.id).status_code, 403)
        self.assertEqual(self._day(self.limited, location_id=self.centro.id).status_code, 200)
        monday = (self.day - dt.timedelta(days=self.day.weekday())).isoformat()
        for url, params in (
            ("/api/agenda/week", {"start": monday}),
            ("/api/agenda/range", {"start": self.day.isoformat(), "end": self.day.isoformat()}),
            ("/api/agenda/day-money", {"date": self.day.isoformat()}),
        ):
            res = self.client.get(url, {**params, "location_id": self.nord.id}, **self.limited)
            self.assertEqual(res.status_code, 403, url)

    def test_week_and_month_leave_out_the_other_location(self):
        monday = (self.day - dt.timedelta(days=self.day.weekday())).isoformat()
        week = self.client.get("/api/agenda/week", {"start": monday}, **self.limited).json()
        ids = {a["id"] for day in week for a in day["appointments"]}
        self.assertEqual(ids, {self.in_centro.id, self.nowhere.id})
        month = self.client.get(
            "/api/agenda/range", {"start": self.day.isoformat(), "end": self.day.isoformat()}, **self.limited
        ).json()
        self.assertEqual({a["id"] for a in month[0]["appointments"]}, {self.in_centro.id, self.nowhere.id})
        self.assertEqual({o["operator_id"] for o in month[0]["operators"]}, {self.giulia.id, self.lia.id})

    def test_a_visit_of_the_other_location_does_not_exist_for_her(self):
        url = f"/api/agenda/appointments/{self.in_nord.id}"
        self.assertEqual(self.client.get(url, **self.limited).status_code, 404)
        self.assertEqual(self.client.get(url, **self.everywhere).status_code, 200)
        moved = self.post(f"{url}/move", {"start": _aware(self.day, 12).isoformat()}, self.limited)
        self.assertEqual(moved.status_code, 404)
        self.assertEqual(self.post(f"{url}/check-in", {}, self.limited).status_code, 404)
        self.assertEqual(self.post(f"{url}/cancel", {}, self.limited).status_code, 404)
        self.in_nord.refresh_from_db()
        self.assertEqual(self.in_nord.status, "confirmed")
        own = f"/api/agenda/appointments/{self.in_centro.id}"
        self.assertEqual(self.client.get(own, **self.limited).status_code, 200)

    def test_booking_in_the_other_location_is_forbidden(self):
        body = {
            "client_id": self.bea.id,
            "start": _aware(self.day, 16).isoformat(),
            "items": [{"service_id": self.cut30.id, "operator_id": self.giulia.id}],
            "location_id": self.nord.id,
        }
        self.assertEqual(self.post("/api/agenda/appointments", body, self.limited).status_code, 403)
        res = self.post("/api/agenda/appointments", {**body, "location_id": self.centro.id}, self.limited)
        self.assertEqual(res.status_code, 200, res.content)

    # ---- rilievo 18: niente visite senza sede da chi è limitato ---------------

    def _booking(self, operator, **extra):
        return {
            "client_id": self.bea.id,
            "start": _aware(self.day, 16).isoformat(),
            "items": [{"service_id": self.cut30.id, "operator_id": operator.id}],
            **extra,
        }

    def test_a_booking_without_location_goes_to_her_only_location(self):
        from ..models import Appointment

        res = self.post("/api/agenda/appointments", self._booking(self.giulia), self.limited)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Appointment.objects.get(id=res.json()["id"]).location_id, self.centro.id)

    def test_a_booking_without_location_on_a_stylist_of_the_other_location_is_refused(self):
        from ..models import Appointment

        before = Appointment.objects.count()
        res = self.post("/api/agenda/appointments", self._booking(self.marta), self.limited)
        self.assertEqual(res.status_code, 404)
        self.assertEqual(Appointment.objects.count(), before)

    def test_with_several_locations_she_has_to_choose_one(self):
        from apps.accounts.models import Membership

        Membership.objects.get(user__email="centro@caccia22.it").locations.set([self.centro, self.nord])
        res = self.post("/api/agenda/appointments", self._booking(self.giulia), self.limited)
        self.assertEqual(res.status_code, 400)
        self.assertIn("sede", res.json()["detail"])
        res = self.client.get(
            "/api/agenda/availability",
            {"date": self.day.isoformat(), "items": '[{"service_id": %d}]' % self.cut30.id}, **self.limited,
        )
        self.assertEqual(res.status_code, 400)

    def _search(self, auth, operator):
        items = '[{"service_id": %d, "operator_id": %d}]' % (self.cut30.id, operator.id)
        return self.client.get("/api/agenda/availability", {"date": self.day.isoformat(), "items": items}, **auth)

    def test_the_search_without_location_looks_only_at_her_location(self):
        res = self._search(self.limited, self.giulia)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json())
        # Marta è di Nord: senza sede la ricerca proponeva anche i suoi orari
        res = self._search(self.limited, self.marta)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json(), [])

    def test_the_import_without_location_goes_to_her_location_and_refuses_the_other_stylists(self):
        from ..models import Appointment

        def visit(hour, operator):
            return {
                "first_name": "Anna", "last_name": "R", "phone": self.anna.phone, "email": "",
                "start": _aware(self.day, hour).isoformat(), "note": "",
                "items": [{"service_id": self.cut30.id, "operator_id": operator.id, "duration_min": 30, "price": None}],
            }

        res = self.post(
            "/api/agenda/appointments/import", {"visits": [visit(17, self.giulia), visit(17, self.marta)]}, self.limited
        )
        self.assertEqual(res.status_code, 200, res.content)
        out = res.json()
        self.assertEqual(out["created"], 1)
        self.assertEqual([e["row"] for e in out["errors"]], [1])
        imported = Appointment.objects.filter(operator=self.giulia, start=_aware(self.day, 17)).get()
        self.assertEqual(imported.location_id, self.centro.id)
        self.assertFalse(Appointment.objects.filter(operator=self.marta, start=_aware(self.day, 17)).exists())

    def test_without_locations_a_booking_without_location_is_as_before(self):
        from ..models import Appointment

        res = self.post("/api/agenda/appointments", self._booking(self.marta), self.everywhere)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIsNone(Appointment.objects.get(id=res.json()["id"]).location_id)
        res = self._search(self.everywhere, self.marta)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json())

    def test_moving_onto_a_stylist_of_the_other_location_is_refused(self):
        url = f"/api/agenda/appointments/{self.in_centro.id}/move"
        body = {"start": _aware(self.day, 12).isoformat(), "operator_id": self.marta.id}
        self.assertEqual(self.post(url, body, self.limited).status_code, 404)

    def test_the_search_finds_only_her_visits(self):
        res = self.client.get("/api/agenda/appointments/search", {"q": "Bea"}, **self.limited)
        self.assertEqual(res.json(), [])
        res = self.client.get("/api/agenda/appointments/search", {"q": "Bea"}, **self.everywhere)
        self.assertEqual([h["id"] for h in res.json()], [self.in_nord.id])

    def test_the_history_of_a_visit_of_the_other_location_does_not_exist_for_her(self):
        # Lo storico mostra chi ha creato, spostato o incassato la visita: con
        # salon_get da solo una receptionist del Centro leggeva quello di Nord.
        url = f"/api/agenda/appointments/{self.in_nord.id}/history"
        self.assertEqual(self.client.get(url, **self.limited).status_code, 404)
        own = self.client.get(f"/api/agenda/appointments/{self.in_centro.id}/history", **self.limited)
        self.assertEqual(own.status_code, 200, own.content)
        self.assertEqual(self.client.get(f"/api/agenda/appointments/{self.nowhere.id}/history", **self.limited).status_code, 200)

    def test_without_locations_the_history_is_the_same_as_before(self):
        for visit in (self.in_centro, self.in_nord, self.nowhere):
            res = self.client.get(f"/api/agenda/appointments/{visit.id}/history", **self.everywhere)
            self.assertEqual(res.status_code, 200, res.content)

    def test_pauses_of_the_other_location_are_hidden_and_untouchable(self):
        pause = Pause.objects.create(salon=self.salon, operator=self.marta, start=_aware(self.day, 13), duration_min=30)
        listed = self.client.get("/api/agenda/pauses", {"date": self.day.isoformat()}, **self.limited).json()
        self.assertEqual(listed, [])
        self.assertEqual(self.client.delete(f"/api/agenda/pauses/{pause.id}", **self.limited).status_code, 404)
        body = {"operator_id": self.marta.id, "start": _aware(self.day, 17).isoformat(), "duration_min": 15}
        self.assertEqual(self.post("/api/agenda/pauses", body, self.limited).status_code, 404)
        listed = self.client.get("/api/agenda/pauses", {"date": self.day.isoformat()}, **self.everywhere).json()
        self.assertEqual([p["id"] for p in listed], [pause.id])

    def test_the_waitlist_shows_only_her_locations_and_any_location(self):
        """Rilievo #1: le iscrizioni ora hanno una sede (null = qualsiasi)."""
        from ..models import WaitlistEntry

        at_nord = WaitlistEntry.objects.create(salon=self.salon, client=self.anna, service=self.cut30, location=self.nord)
        anywhere = WaitlistEntry.objects.create(salon=self.salon, client=self.bea, service=self.cut30)
        at_centro = WaitlistEntry.objects.create(
            salon=self.salon, client=self.bea, service=self.cut30, location=self.centro,
        )
        listed = self.client.get("/api/agenda/waitlist", **self.limited).json()
        self.assertEqual({e["id"] for e in listed}, {anywhere.id, at_centro.id})
        self.assertEqual(self.post(f"/api/agenda/waitlist/{at_nord.id}/contacted", {}, self.limited).status_code, 404)
        everyone = self.client.get("/api/agenda/waitlist", **self.everywhere).json()
        self.assertEqual({e["id"] for e in everyone}, {at_nord.id, anywhere.id, at_centro.id})
        self.assertEqual(
            {e["id"]: e["location_name"] for e in everyone},
            {at_nord.id: "Nord", anywhere.id: None, at_centro.id: "Centro"},
        )

    def test_the_owner_sees_everything_even_with_locations_written_on_her(self):
        from apps.accounts.models import Membership

        owner = self.staff_auth(email="titolare@caccia22.it", owner=True)
        Membership.objects.get(user__email="titolare@caccia22.it").locations.set([self.centro])
        rows = self._day(owner).json()
        self.assertEqual(self._visit_ids(rows), {self.in_centro.id, self.in_nord.id, self.nowhere.id})
