"""Listino per sede in agenda: lo snapshot della visita e la ricerca degli orari.

Scenario: «Manicure completa» costa 50 € e dura un'ora nel listino del salone;
in Periferia costa 40 € e dura 45', e la «Copertura gel» lì non si fa. Prima
la prenotazione in Periferia scriveva sulla visita il prezzo e la durata del
centro, e la ricerca proponeva orari per un'ora. Senza righe per sede tutto
resta come prima.
"""

from decimal import Decimal

from ninja.errors import HttpError

from apps.catalog.models import ServiceLocationOverride
from apps.core.models import Location

from ..services.appointments import create_appointment, edit_appointment, move_appointment
from ..services.availability import get_free_slots
from .base import WIDE, AgendaTestBase, _aware, hm


class LocationPriceListTests(AgendaTestBase):
    def setUp(self):
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.periferia = Location.objects.create(salon=self.salon, name="Periferia")
        self.wide = {self.op1.id: WIDE}

    def override(self, service, location, **values):
        return ServiceLocationOverride.objects.create(service=service, location=location, **values)

    def book(self, items, hour=10, location=None, **kwargs):
        with self._windows(self.wide):
            return create_appointment(
                self.salon, self.client_obj, items, _aware(self.day, hour), via="dashboard",
                location=location, **kwargs,
            )

    def manicure(self):
        return [{"service_id": self.svc60.id, "operator_id": self.op1.id}]

    def rows(self, appointment):
        return [(row.duration_min, row.price) for row in appointment.items.order_by("order")]

    def test_without_rows_the_visit_takes_the_salon_price_list(self):
        for hour, location in ((9, None), (11, self.centro), (13, self.periferia)):
            visit = self.book(self.manicure(), hour=hour, location=location)
            self.assertEqual(self.rows(visit), [(60, Decimal("50.00"))])

    def test_the_visit_takes_price_and_duration_of_its_location(self):
        self.override(self.svc60, self.periferia, price=Decimal("40.00"), duration_min=45)
        visit = self.book(self.manicure(), location=self.periferia)
        self.assertEqual(self.rows(visit), [(45, Decimal("40.00"))])
        other = self.book(self.manicure(), hour=14, location=self.centro)
        self.assertEqual(self.rows(other), [(60, Decimal("50.00"))])

    def test_a_service_not_bookable_there_is_refused_even_forcing(self):
        self.override(self.svc30, self.periferia, available=False)
        items = [{"service_id": self.svc30.id, "operator_id": self.op1.id}]
        with self.assertRaises(HttpError) as raised:
            self.book(items, location=self.periferia, force=True)
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(self.rows(self.book(items, location=self.centro)), [(30, Decimal("30.00"))])

    def test_search_uses_the_duration_of_the_location(self):
        self.override(self.svc60, self.periferia, duration_min=45)
        self.book([{"service_id": self.svc30.id, "operator_id": self.op1.id}], hour=11, location=self.centro)
        with self._windows(self.wide):
            here = [hm(s["start"]) for s in get_free_slots(self.salon, self.day, self.manicure(), self.periferia)]
            there = [hm(s["start"]) for s in get_free_slots(self.salon, self.day, self.manicure(), self.centro)]
        self.assertIn("10:15", here)  # 45' finiscono alle 11
        self.assertNotIn("10:15", there)  # un'ora no

    def test_search_refuses_a_service_not_bookable_there(self):
        self.override(self.svc60, self.periferia, available=False)
        with self._windows(self.wide), self.assertRaises(HttpError) as raised:
            get_free_slots(self.salon, self.day, self.manicure(), self.periferia)
        self.assertEqual(raised.exception.status_code, 400)

    def test_editing_keeps_the_agreed_price_and_new_items_take_the_location_one(self):
        visit = self.book(self.manicure(), location=self.periferia)
        self.override(self.svc60, self.periferia, price=Decimal("40.00"))
        self.override(self.svc30, self.periferia, price=Decimal("25.00"))
        existing = visit.items.get()
        with self._windows(self.wide):
            edit_appointment(visit, items=[
                {"id": existing.id, "service_id": self.svc60.id, "operator_id": self.op1.id},
                {"service_id": self.svc30.id, "operator_id": self.op1.id},
            ])
        self.assertEqual(self.rows(visit), [(60, Decimal("50.00")), (30, Decimal("25.00"))])

    def test_a_visit_keeps_moving_after_its_service_leaves_the_location(self):
        visit = self.book(self.manicure(), location=self.periferia)
        self.override(self.svc60, self.periferia, available=False)
        with self._windows(self.wide):
            moved = move_appointment(visit, _aware(self.day, 15))
        self.assertEqual(hm(moved.start.isoformat()), "15:00")
