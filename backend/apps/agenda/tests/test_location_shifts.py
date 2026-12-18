"""Turni e orari per sede nell'agenda e nelle prenotazioni (rilievo 11 della verifica generale).

Anna lavora lunedì-mercoledì al Centro e giovedì-sabato a Mare. Con «Tutte le
sedi» la web app e l'assistente vocale la proponevano a Mare anche il lunedì,
e l'agenda di Mare la mostrava in turno tutti i giorni. Con le righe di turno
legate a una sede, in una sede valgono solo i turni di lì; con gli orari di
una sede (Mare aperta la domenica) valgono quelli. Senza niente di tutto questo
disponibilità e agenda restano quelle di prima.
"""

import datetime as dt
import json
from unittest import mock

from django.utils import timezone

from apps.agenda.models import Appointment
from apps.agenda.services.availability import get_free_slots
from apps.core.models import Location
from apps.staff.models import Operator, WeeklyShift
from common.testing import aware, post_json

from .base import RealShiftsTestBase


def _next(weekday: int, after: dt.date) -> dt.date:
    return after + dt.timedelta(days=(weekday - after.weekday()) % 7 or 7)


class LocationShiftsTestBase(RealShiftsTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.centro = Location.objects.create(salon=cls.salon, name="Centro", is_default=True)
        cls.mare = Location.objects.create(salon=cls.salon, name="Mare", bookable_online=True)
        # Giulia è del Centro, Marta di Mare: turni 9–19 tutti i giorni, senza sede
        Operator.objects.filter(pk=cls.giulia.pk).update(location=cls.centro)
        Operator.objects.filter(pk=cls.marta.pk).update(location=cls.mare)
        cls.monday = _next(0, timezone.localdate() + dt.timedelta(days=7))
        cls.thursday = cls.monday + dt.timedelta(days=3)
        cls.sunday = cls.monday + dt.timedelta(days=6)

    def anna_between_two_locations(self):
        """Anna, «Tutte le sedi»: lunedì-mercoledì al Centro, giovedì-sabato a Mare."""
        anna = Operator.objects.create(salon=self.salon, first_name="Anna", last_name="T", order=2)
        anna.services.add(self.cut30, self.color30s20, self.man60)
        for weekday in range(6):
            WeeklyShift.objects.create(
                operator=anna, weekday=weekday, start_min=9 * 60, end_min=19 * 60,
                location=self.centro if weekday < 3 else self.mare,
            )
        return anna

    def public_slots(self, day, location, operator=None):
        params = {
            "salon": self.salon.slug,
            "date": day.isoformat(),
            "items": json.dumps([{"service_id": self.cut30.id, "operator_id": operator.id if operator else None}]),
            "location_id": location.id,
        }
        res = self.client.get("/api/agenda/public/availability", params)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    @staticmethod
    def operators_in(slots):
        return {a["operator_id"] for s in slots for a in s["assignment"]}


class AnnaBetweenTwoLocationsTests(LocationShiftsTestBase):
    def setUp(self):
        self.anna_t = self.anna_between_two_locations()

    def test_the_web_app_offers_her_only_where_she_works_that_day(self):
        self.assertEqual(self.public_slots(self.monday, self.mare, self.anna_t), [])
        self.assertTrue(self.public_slots(self.monday, self.centro, self.anna_t))
        self.assertTrue(self.public_slots(self.thursday, self.mare, self.anna_t))
        self.assertEqual(self.public_slots(self.thursday, self.centro, self.anna_t), [])
        # «qualsiasi operatrice» a Mare il lunedì: solo Marta
        self.assertEqual(self.operators_in(self.public_slots(self.monday, self.mare)), {self.marta.id})

    def test_the_voice_assistant_does_the_same(self):
        from apps.integrations.voice import _free_slots

        monday = _free_slots(self.salon, self.monday, [self.cut30.id], location=self.mare)
        self.assertNotIn(self.anna_t.id, {a["operator_id"] for s in monday.values() for a in s["assignment"]})
        Operator.objects.filter(pk=self.marta.pk).update(active=False)
        self.assertEqual(_free_slots(self.salon, self.monday, [self.cut30.id], location=self.mare), {})
        self.assertTrue(_free_slots(self.salon, self.thursday, [self.cut30.id], location=self.mare))

    def test_booking_her_at_mare_on_monday_is_refused_unless_the_desk_forces_it(self):
        auth = self.staff_auth()
        body = {
            "client_id": self.anna.id, "start": aware(self.monday, 10).isoformat(),
            "items": [{"service_id": self.cut30.id, "operator_id": self.anna_t.id}],
            "location_id": self.mare.id,
        }
        res = post_json(self.client, "/api/agenda/appointments", body, **auth)
        self.assertEqual(res.status_code, 409, res.content)
        res = post_json(self.client, "/api/agenda/appointments", {**body, "location_id": self.centro.id}, **auth)
        self.assertEqual(res.status_code, 200, res.content)
        res = post_json(
            self.client, "/api/agenda/appointments",
            {**body, "start": aware(self.monday, 12).isoformat(), "force": True}, **auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(Appointment.objects.get(pk=res.json()["id"]).forced)

    def test_the_agenda_of_mare_shows_her_off_shift_on_monday(self):
        auth = self.staff_auth()

        def windows(day, location=None):
            params = {"date": day.isoformat(), **({"location_id": location.id} if location else {})}
            rows = self.client.get("/api/agenda/day", params, **auth).json()
            return next(r["windows"] for r in rows if r["operator"]["id"] == self.anna_t.id)

        self.assertEqual(windows(self.monday, self.mare), [])
        self.assertEqual(windows(self.monday, self.centro), [["09:00", "19:00"]])
        self.assertEqual(windows(self.monday), [["09:00", "19:00"]])
        week = self.client.get(
            "/api/agenda/week", {"start": self.monday.isoformat(), "location_id": self.mare.id}, **auth
        ).json()
        mare_days = [next(s["windows"] for s in day["shifts"] if s["operator_id"] == self.anna_t.id) for day in week]
        self.assertEqual([bool(w) for w in mare_days], [False] * 3 + [True] * 3 + [False])
        month = self.client.get(
            "/api/agenda/range",
            {"start": self.monday.isoformat(), "end": self.monday.isoformat(), "location_id": self.mare.id}, **auth,
        ).json()
        capacity = {o["operator_id"]: o["capacity_min"] for o in month[0]["operators"]}
        self.assertEqual(capacity[self.anna_t.id], 0)


class MareOpenOnSundayTests(LocationShiftsTestBase):
    """Il salone è chiuso la domenica, Mare (con orari suoi) apre 10–14."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        week = {str(d): [["09:00", "19:00"]] for d in range(6)} | {"6": []}
        cls.settings_row.opening_hours_week = week
        cls.settings_row.location_opening_hours = {str(cls.mare.id): week | {"6": [["10:00", "14:00"]]}}
        cls.settings_row.save()

    def test_sunday_is_bookable_at_mare_within_its_hours_and_closed_at_centro(self):
        at_mare = self.public_slots(self.sunday, self.mare)
        self.assertTrue(at_mare)
        self.assertEqual(self.operators_in(at_mare), {self.marta.id})
        starts = [timezone.localtime(dt.datetime.fromisoformat(s["start"])).time() for s in at_mare]
        self.assertGreaterEqual(min(starts), dt.time(10))
        self.assertLessEqual(max(starts), dt.time(13, 30))
        self.assertEqual(self.public_slots(self.sunday, self.centro), [])

    def test_a_visit_must_end_before_mare_closes(self):
        auth = self.staff_auth()
        body = {
            "client_id": self.anna.id, "location_id": self.mare.id,
            "items": [{"service_id": self.man60.id, "operator_id": self.marta.id}],
        }
        late = post_json(self.client, "/api/agenda/appointments", {**body, "start": aware(self.sunday, 13, 30).isoformat()}, **auth)
        self.assertEqual(late.status_code, 409, late.content)
        ok = post_json(self.client, "/api/agenda/appointments", {**body, "start": aware(self.sunday, 12).isoformat()}, **auth)
        self.assertEqual(ok.status_code, 200, ok.content)


class WithoutConfigurationTests(LocationShiftsTestBase):
    """Nessun turno legato a una sede e nessun orario di sede: passare la sede
    a `shift_windows` non cambia un solo orario."""

    def test_the_slots_are_those_of_before(self):
        from apps.staff import services as staff_services

        real = staff_services.shift_windows
        items = [{"service_id": self.cut30.id}]
        for offset in range(7):
            day = self.monday + dt.timedelta(days=offset)
            for location in (self.centro, self.mare):
                with mock.patch(
                    "apps.staff.services.shift_windows",
                    side_effect=lambda op, d, location=None: real(op, d),
                ) as before:
                    expected = get_free_slots(self.salon, day, items, location)
                self.assertTrue(before.called)
                with mock.patch("apps.staff.services.shift_windows", wraps=real) as now:
                    self.assertEqual(get_free_slots(self.salon, day, items, location), expected, (day, location))
                now.assert_any_call(mock.ANY, day, location)

    def test_the_agenda_day_is_the_same_with_and_without_the_location(self):
        auth = self.staff_auth()
        for location in (self.centro, self.mare):
            placed = self.client.get(
                "/api/agenda/day", {"date": self.monday.isoformat(), "location_id": location.id}, **auth
            ).json()
            plain = {
                r["operator"]["id"]: r["windows"]
                for r in self.client.get("/api/agenda/day", {"date": self.monday.isoformat()}, **auth).json()
            }
            for row in placed:
                self.assertEqual(row["windows"], plain[row["operator"]["id"]])


class FreedSlotsWhereSheWorksTests(LocationShiftsTestBase):
    """Turni per sede e lista d'attesa per sede insieme.

    Anna il lunedì lavora al Centro. Una sua visita a Mare di lunedì (messa con
    «conferma comunque») veniva annunciata, una volta annullata, a chi aspetta a
    Mare: gli annunci guardavano tutti i suoi turni del giorno, e il lunedì al
    Centro c'è; ma a Mare il lunedì non è prenotabile, e la cliente avvisata non
    trovava il posto né nell'app né al telefono. Si annuncia il tempo dentro i
    turni della sede della visita (la principale per una visita senza sede),
    quella che l'annuncio dice e in cui la cliente prenota.
    """

    def setUp(self):
        from ..models import WaitlistEntry

        self.anna_t = self.anna_between_two_locations()
        self.waiting = WaitlistEntry.objects.create(
            salon=self.salon, client=self.bea, service=self.cut30, location=self.mare,
        )

    def _visit(self, day, location):
        from ..services.appointments import create_appointment

        return create_appointment(
            self.salon, self.anna, [{"service_id": self.cut30.id, "operator_id": self.anna_t.id}],
            aware(day, 11), via="dashboard", location=location, force=True,
        )

    def _freed(self):
        from apps.core.models import OutboxEvent

        return [
            (e.payload["operator_id"], e.payload["location"]["id"], e.payload["matching_waitlist"])
            for e in OutboxEvent.objects.filter(event_type="slot.freed").order_by("id")
        ]

    def test_a_visit_at_mare_on_monday_frees_nothing(self):
        from ..services.transitions import cancel_appointment

        cancel_appointment(self._visit(self.monday, self.mare))
        self.assertEqual(self._freed(), [])

    def test_a_visit_at_mare_on_thursday_is_offered_to_who_waits_there(self):
        from ..services.transitions import cancel_appointment

        cancel_appointment(self._visit(self.thursday, self.mare))
        self.assertEqual(self._freed(), [(self.anna_t.id, self.mare.id, [self.waiting.id])])

    def test_a_visit_without_location_counts_the_shifts_of_the_main_location(self):
        """Senza sede la visita è della principale (l'annuncio dice Centro): il
        giovedì Anna al Centro non c'è, il lunedì sì."""
        from ..services.freed_slots import free_slot_event

        self.assertIsNone(free_slot_event(self._visit(self.thursday, None)))
        self.assertIsNotNone(free_slot_event(self._visit(self.monday, None)))
        self.assertEqual([where for _, where, _ in self._freed()], [self.centro.id])


class RestoreAtMareTests(LocationShiftsTestBase):
    """«Ripristina» (visita liberata per caparra) e «Indietro» controllavano
    l'orario senza la sede della visita: con gli orari del salone (9–19) invece
    di quelli di Mare (12–22). Una visita di Ilaria a Mare alle 20 non tornava
    più in agenda: 409 «il servizio finirebbe dopo la chiusura del centro» al
    ripristino, «nel frattempo quell'orario è stato occupato» a «Indietro»."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        week = {str(d): [["09:00", "19:00"]] for d in range(7)}
        cls.settings_row.opening_hours_week = week
        cls.settings_row.location_opening_hours = {
            str(cls.mare.id): {str(d): [["12:00", "22:00"]] for d in range(7)},
        }
        cls.settings_row.save()
        cls.ilaria = Operator.objects.create(salon=cls.salon, first_name="Ilaria", last_name="M", order=3)
        cls.ilaria.services.add(cls.cut30, cls.man60)
        for weekday in range(7):
            WeeklyShift.objects.create(
                operator=cls.ilaria, weekday=weekday, start_min=12 * 60, end_min=22 * 60, location=cls.mare,
            )

    def visit_at_mare(self, hour):
        appointment = self.book(self.anna, self.ilaria, aware(self.thursday, hour), [(self.man60, 60, 0)])
        Appointment.objects.filter(pk=appointment.pk).update(location=self.mare)
        appointment.refresh_from_db()
        return appointment

    def test_a_released_visit_at_mare_in_the_evening_comes_back(self):
        from ..services.deposit_holds import restore_released

        appointment = self.visit_at_mare(20)
        Appointment.objects.filter(pk=appointment.pk).update(
            status=Appointment.Status.CANCELLED, auto_released=True,
        )
        appointment.refresh_from_db()
        restore_released(appointment)
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.Status.CONFIRMED)

    def test_undoing_a_move_at_mare_in_the_evening_goes_back(self):
        from apps.accounts.models import User

        from ..services.appointments import move_appointment

        auth = self.staff_auth()
        appointment = self.visit_at_mare(20)
        move_appointment(appointment, aware(self.thursday, 21), actor=User.objects.get(email="desk@caccia22.it"))
        res = post_json(self.client, "/api/agenda/undo", {}, **auth)
        self.assertEqual(res.status_code, 200, res.content)
        appointment.refresh_from_db()
        self.assertEqual(appointment.start, aware(self.thursday, 20))
