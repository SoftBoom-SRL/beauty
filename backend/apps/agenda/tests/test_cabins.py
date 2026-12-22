"""Cabine: due visite non finiscono nella stessa cabina alla stessa ora.

Scenario che si rompeva: l'assistente prenotava un semipermanente piedi alle 9
con la cabina piedi già occupata da un'altra operatrice, perché la
disponibilità guardava solo se l'operatrice era libera.
"""


from ninja.errors import HttpError

from apps.catalog.models import Cabin, Service
from apps.clients.models import Client
from common.testing import bearer, post_json

from ..services.appointments import create_appointment, edit_appointment, move_appointment, split_appointment
from ..services.availability import get_free_slots
from .base import AgendaTestBase, _aware, hm


class CabinTests(AgendaTestBase):
    def setUp(self):
        self.op2.services.add(self.svc60, self.svc30)
        self.wide = {self.op1.id: [(8 * 60, 20 * 60)], self.op2.id: [(8 * 60, 20 * 60)]}
        self.cabin = Cabin.objects.create(salon=self.salon, name="Cabina piedi", quantity=1)
        self.svc60.cabin = self.cabin
        self.svc60.save()
        self.other = Client.objects.create(
            salon=self.salon, first_name="Elena", last_name="Boschini", phone="+390000000002"
        )

    def _book(self, op, hour, client=None, **kwargs):
        with self._windows(self.wide):
            return create_appointment(
                self.salon, client or self.client_obj,
                [{"service_id": self.svc60.id, "operator_id": op.id}],
                _aware(self.day, hour), via="dashboard", **kwargs,
            )

    def _starts(self, operator_id=None):
        with self._windows(self.wide):
            slots = get_free_slots(
                self.salon, self.day, [{"service_id": self.svc60.id, "operator_id": operator_id}]
            )
        return [hm(s["start"]) for s in slots]

    def test_search_skips_hours_when_the_cabin_is_taken(self):
        self._book(self.op1, 9)
        starts = self._starts(self.op2.id)  # Marta è libera, ma la cabina no
        self.assertNotIn("09:00", starts)
        self.assertNotIn("09:45", starts)
        self.assertIn("10:00", starts)

    def test_booking_in_a_taken_cabin_is_refused(self):
        self._book(self.op1, 9)
        with self.assertRaises(HttpError) as raised:
            self._book(self.op2, 9, client=self.other)
        self.assertEqual(raised.exception.status_code, 409)

    def test_staff_can_force_into_a_taken_cabin(self):
        self._book(self.op1, 9)
        self._book(self.op2, 9, client=self.other, force=True)

    def test_two_places_hold_two_visits(self):
        self.cabin.quantity = 2
        self.cabin.save()
        self._book(self.op1, 9)
        self._book(self.op2, 9, client=self.other)
        self.assertNotIn("09:00", self._starts(self.op1.id))

    def test_service_without_cabin_is_not_constrained(self):
        self._book(self.op1, 9)
        with self._windows(self.wide):
            slots = get_free_slots(
                self.salon, self.day, [{"service_id": self.svc30.id, "operator_id": self.op2.id}]
            )
        self.assertIn("09:00", [hm(s["start"]) for s in slots])

    def test_moving_into_a_taken_cabin_is_refused(self):
        self._book(self.op1, 9)
        mine = self._book(self.op2, 14, client=self.other)
        with self._windows(self.wide), self.assertRaises(HttpError) as raised:
            move_appointment(mine, _aware(self.day, 9, 30))
        self.assertEqual(raised.exception.status_code, 409)

    def test_moving_inside_the_same_cabin_ignores_itself(self):
        mine = self._book(self.op1, 9)
        with self._windows(self.wide):
            moved = move_appointment(mine, _aware(self.day, 9, 15))
        self.assertEqual(hm(moved.start.isoformat()), "09:15")

    def test_splitting_a_service_into_a_taken_cabin_is_refused(self):
        self._book(self.op1, 9)
        with self._windows(self.wide):
            visit = create_appointment(
                self.salon, self.other,
                [
                    {"service_id": self.svc30.id, "operator_id": self.op2.id},
                    {"service_id": self.svc60.id, "operator_id": self.op2.id},
                ],
                _aware(self.day, 14), via="dashboard",
            )
        item = visit.items.get(service=self.svc60)
        with self._windows(self.wide), self.assertRaises(HttpError) as raised:
            split_appointment(visit, item.id, _aware(self.day, 9, 30))
        self.assertEqual(raised.exception.status_code, 409)

    def _released(self, appointment):
        from ..models import Appointment

        Appointment.objects.filter(pk=appointment.pk).update(
            status=Appointment.Status.CANCELLED, auto_released=True,
        )
        appointment.refresh_from_db()
        return appointment

    def test_the_gap_left_by_a_detached_service_does_not_keep_the_cabin(self):
        """01-08 della revisione del 22/12/2026: staccato il servizio in mezzo, la cabina restava presa nel buco."""
        with self._windows(self.wide):
            visit = create_appointment(
                self.salon, self.client_obj,
                [{"service_id": s.id, "operator_id": self.op1.id} for s in (self.svc60, self.svc30, self.svc30)],
                _aware(self.day, 9), via="dashboard",
            )
            middle = visit.items.order_by("order")[1]
            split_appointment(visit, middle.id, _aware(self.day, 15))
        first, last = visit.items.order_by("order")
        self.assertEqual((first.soak_min, last.duration_min), (30, 30))  # l'attesa al posto del servizio staccato
        self.assertIn("10:00", self._starts(self.op2.id))
        self.assertNotIn("09:45", self._starts(self.op2.id))
        taken = self._book(self.op2, 10, client=self.other)
        self.assertFalse(taken.forced)
        # e la visita col buco si sposta senza volere la cabina anche per l'attesa
        self._book(self.op2, 13, client=self.other)
        with self._windows(self.wide):
            move_appointment(visit, _aware(self.day, 12))

    def test_the_soak_of_the_list_keeps_the_cabin(self):
        self.svc60.soak_min = 30
        self.svc60.save()
        self._book(self.op1, 9)
        self.assertNotIn("10:15", self._starts(self.op2.id))
        self.assertIn("10:30", self._starts(self.op2.id))

    def test_restoring_into_a_taken_cabin_is_refused(self):
        """«Ripristina» una visita liberata per caparra non guardava la cabina:
        nel frattempo Marta l'aveva presa alla stessa ora, e si ritrovavano in
        due nella stessa cabina."""
        from ..services.deposit_holds import restore_released

        released = self._released(self._book(self.op1, 9))
        self._book(self.op2, 9, client=self.other)
        with self._windows(self.wide), self.assertRaises(HttpError) as raised:
            restore_released(released)
        self.assertEqual(raised.exception.status_code, 409)

    def _desk(self):
        from apps.accounts.models import Membership, Role, User

        user = User.objects.create_user(email="banco@theparlour.it", password="x" * 10)
        role = Role.objects.create(salon=self.salon, name="Banco cabine di prova", scopes=["agenda"])
        Membership.objects.create(user=user, salon=self.salon, role=role)
        return user

    def _undo_as(self, user):
        with self._windows(self.wide):
            return post_json(self.client, "/api/agenda/undo", {}, **bearer(user, self.salon))

    def test_undoing_a_move_into_a_taken_cabin_is_refused(self):
        """«Indietro» dopo uno spostamento rimetteva la visita nella cabina che
        intanto un'altra visita aveva preso."""
        user = self._desk()
        mine = self._book(self.op1, 9, actor=user)
        with self._windows(self.wide):
            move_appointment(mine, _aware(self.day, 14), actor=user)
        self._book(self.op2, 9, client=self.other)
        res = self._undo_as(user)
        self.assertEqual(res.status_code, 409, res.content)
        mine.refresh_from_db()
        self.assertEqual(mine.start, _aware(self.day, 14))

    def _without_cabin(self, visit, user):
        """Il servizio della visita diventa un altro, lungo uguale e senza cabina: la cabina si libera."""
        plain = Service.objects.create(
            salon=self.salon, category=self.svc60.category, name_it="Massaggio", duration_min=60, price=50,
        )
        self.op1.services.add(plain)
        with self._windows(self.wide):
            edit_appointment(visit, items=[{"service_id": plain.id, "operator_id": self.op1.id}], actor=user)

    def test_undoing_an_edit_that_freed_the_cabin_is_refused_when_someone_took_it(self):
        """01-01 della revisione del 22/12/2026: stessa operatrice e stessa durata, il
        controllo non partiva e in cabina finivano in due."""
        user = self._desk()
        mine = self._book(self.op1, 9, actor=user)
        self._without_cabin(mine, user)
        self._book(self.op2, 9, client=self.other)
        res = self._undo_as(user)
        self.assertEqual(res.status_code, 409, res.content)
        self.assertEqual(mine.items.get().service.name_it, "Massaggio")

    def test_undoing_an_edit_goes_back_into_a_cabin_still_free(self):
        user = self._desk()
        mine = self._book(self.op1, 9, actor=user)
        self._without_cabin(mine, user)
        self._book(self.op2, 10, client=self.other)
        self.assertEqual(self._undo_as(user).status_code, 200)
        self.assertEqual(mine.items.get().service, self.svc60)

    def test_an_undo_that_takes_nothing_back_does_not_look_at_the_cabin(self):
        """Elena ci è entrata forzando, dopo: la nota di prima si rimette lo stesso."""
        user = self._desk()
        mine = self._book(self.op1, 9, actor=user)
        with self._windows(self.wide):
            edit_appointment(mine, note="allergica al lattice", actor=user)
        self._book(self.op2, 9, client=self.other, force=True)
        self.assertEqual(self._undo_as(user).status_code, 200)
        mine.refresh_from_db()
        self.assertEqual(mine.note, "")

    def test_items_tell_the_cabin_name(self):
        from ..presenters import _item_out

        visit = self._book(self.op1, 9)
        self.assertEqual(_item_out(visit.items.get())["cabin_name"], "Cabina piedi")


class CabinLocationTests(CabinTests):
    """Cabine per sede: con due sedi e una cabina laser per sede, la visita di
    una sede rendeva occupata anche la cabina dell'altra (tutte le cabine
    contavano tutte le visite del salone).

    Le prove di `CabinTests` girano anche qui, con due sedi e la cabina senza
    sede: per chi non sceglie una sede la cabina funziona come prima."""

    def setUp(self):
        super().setUp()
        from apps.core.models import Location

        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.periferia = Location.objects.create(salon=self.salon, name="Periferia")

    def _starts_at(self, location, operator_id=None):
        with self._windows(self.wide):
            slots = get_free_slots(
                self.salon, self.day, [{"service_id": self.svc60.id, "operator_id": operator_id}], location
            )
        return [hm(s["start"]) for s in slots]

    def place(self, location):
        self.cabin.location = location
        self.cabin.save()

    def test_a_cabin_without_location_is_shared_by_every_location(self):
        """Il caso di sempre: senza sede la cabina la occupa ogni visita."""
        self._book(self.op1, 9, location=self.centro)
        self.assertNotIn("09:00", self._starts_at(self.periferia, self.op2.id))
        with self.assertRaises(HttpError):
            self._book(self.op2, 9, client=self.other, location=self.periferia)

    def test_a_visit_elsewhere_does_not_take_the_cabin(self):
        self.place(self.centro)
        self._book(self.op1, 9, location=self.periferia)
        self.assertIn("09:00", self._starts_at(self.centro, self.op2.id))
        self._book(self.op2, 9, client=self.other, location=self.centro)

    def test_the_cabin_does_not_bind_bookings_in_another_location(self):
        self.place(self.centro)
        self._book(self.op1, 9, location=self.centro)
        self.assertIn("09:00", self._starts_at(self.periferia, self.op2.id))
        self._book(self.op2, 9, client=self.other, location=self.periferia)

    def test_the_cabin_still_binds_its_own_location(self):
        self.place(self.centro)
        self._book(self.op1, 9, location=self.centro)
        self.assertNotIn("09:00", self._starts_at(self.centro, self.op2.id))
        with self.assertRaises(HttpError) as raised:
            self._book(self.op2, 9, client=self.other, location=self.centro)
        self.assertEqual(raised.exception.status_code, 409)

    def test_a_visit_without_location_counts_for_the_default_one(self):
        self.place(self.centro)
        self._book(self.op1, 9)  # senza sede: la predefinita, il Centro
        self.assertNotIn("09:00", self._starts_at(self.centro, self.op2.id))
        self.assertIn("09:00", self._starts_at(self.periferia, self.op2.id))

    def test_moving_a_visit_of_another_location_ignores_the_cabin(self):
        self.place(self.centro)
        self._book(self.op1, 9, location=self.centro)
        mine = self._book(self.op2, 14, client=self.other, location=self.periferia)
        with self._windows(self.wide):
            moved = move_appointment(mine, _aware(self.day, 9, 30))
        self.assertEqual(hm(moved.start.isoformat()), "09:30")

    def test_moving_a_visit_of_the_same_location_still_checks_the_cabin(self):
        self.place(self.centro)
        self._book(self.op1, 9, location=self.centro)
        mine = self._book(self.op2, 14, client=self.other, location=self.centro)
        with self._windows(self.wide), self.assertRaises(HttpError) as raised:
            move_appointment(mine, _aware(self.day, 9, 30))
        self.assertEqual(raised.exception.status_code, 409)

    # ---- la cabina del servizio per sede (ServiceLocationOverride.cabin) ----
    # Milano e Monza con una «Cabina laser» ciascuna, da una postazione, e un
    # solo servizio «Laser»: il servizio poteva puntare a una sola delle due, e
    # nell'altra sede due laser alla stessa ora passavano. Ora la cabina si
    # sceglie anche per sede, nei «Prezzi per sede».

    def one_cabin_per_location(self):
        from apps.catalog.models import ServiceLocationOverride

        self.place(self.centro)
        twin = Cabin.objects.create(salon=self.salon, name="Cabina piedi", quantity=1, location=self.periferia)
        ServiceLocationOverride.objects.create(service=self.svc60, location=self.periferia, cabin=twin)
        return twin

    def test_the_cabin_of_the_location_binds_bookings_there(self):
        self.one_cabin_per_location()
        self._book(self.op1, 9, location=self.periferia)
        self.assertNotIn("09:00", self._starts_at(self.periferia, self.op2.id))
        with self.assertRaises(HttpError) as raised:
            self._book(self.op2, 9, client=self.other, location=self.periferia)
        self.assertEqual(raised.exception.status_code, 409)

    def test_each_location_has_its_own_cabin(self):
        self.one_cabin_per_location()
        self._book(self.op1, 9, location=self.periferia)
        # il laser del Centro è libero: la visita di Periferia occupa il suo
        self.assertIn("09:00", self._starts_at(self.centro, self.op2.id))
        self._book(self.op2, 9, client=self.other, location=self.centro)
        # e con il laser del Centro occupato, la Periferia resta libera
        self.assertNotIn("09:00", self._starts_at(self.centro, self.op2.id))

    def test_moving_into_the_cabin_of_the_location_is_refused(self):
        self.one_cabin_per_location()
        self._book(self.op1, 9, location=self.periferia)
        mine = self._book(self.op2, 14, client=self.other, location=self.periferia)
        with self._windows(self.wide), self.assertRaises(HttpError) as raised:
            move_appointment(mine, _aware(self.day, 9, 30))
        self.assertEqual(raised.exception.status_code, 409)

    def test_restoring_into_the_cabin_of_the_location_is_refused(self):
        from ..services.deposit_holds import restore_released

        self.one_cabin_per_location()
        released = self._released(self._book(self.op1, 9, location=self.periferia))
        self._book(self.op2, 9, client=self.other, location=self.periferia)
        with self._windows(self.wide), self.assertRaises(HttpError) as raised:
            restore_released(released)
        self.assertEqual(raised.exception.status_code, 409)

    def test_restoring_next_to_the_cabin_of_another_location_is_allowed(self):
        from ..services.deposit_holds import restore_released

        self.one_cabin_per_location()
        released = self._released(self._book(self.op1, 9, location=self.periferia))
        self._book(self.op2, 9, client=self.other, location=self.centro)
        with self._windows(self.wide):
            restore_released(released)
        released.refresh_from_db()
        self.assertEqual(released.status, "confirmed")

    def test_the_visit_tells_the_cabin_of_its_location(self):
        from ..models import Appointment
        from ..presenters import _appointment_out

        twin = self.one_cabin_per_location()
        twin.name = "Laser Periferia"
        twin.save()
        visit = self._book(self.op1, 9, location=self.periferia)
        self.assertEqual(_appointment_out(visit)["items"][0]["cabin_name"], "Laser Periferia")
        visit = self._book(self.op2, 14, client=self.other, location=self.centro)
        self.assertEqual(_appointment_out(visit)["items"][0]["cabin_name"], "Cabina piedi")
        # e nella vista giorno, che legge il listino per sede di tutte le visite
        self.assertEqual(Appointment.objects.filter(salon=self.salon).count(), 2)
        from apps.accounts.models import Membership, User
        from common.testing import bearer

        owner = User.objects.create_user(email="titolare@cabine.it", password="pw-lunga-123")
        Membership.objects.create(user=owner, salon=self.salon, is_owner=True)
        with self._windows(self.wide):
            res = self.client.get("/api/agenda/day", {"date": self.day.isoformat()}, **bearer(owner, self.salon))
        self.assertEqual(res.status_code, 200, res.content)
        day = res.json()
        names = {i["cabin_name"] for row in day for a in row["appointments"] for i in a["items"]}
        self.assertEqual(names, {"Laser Periferia", "Cabina piedi"})
