"""Import degli appuntamenti da un altro gestionale (POST /appointments/import).

Riconoscimento della cliente, durata e prezzo del file, niente conferme né
caparre, doppioni, visite forzate e visite rifiutate una per una.
"""

import datetime as dt
from decimal import Decimal

from apps.clients.models import Client
from apps.core.models import ActivityLog, DepositRule, OutboxEvent
from common.testing import aware

from ..models import Appointment
from ..services.appointments import move_appointment
from ..services.deposits import compute_deposit
from ..services.importer import SAME_DAY_WARNING, import_visits
from ..services.transitions import cancel_appointment
from .base import RealShiftsTestBase


class AppointmentImportTests(RealShiftsTestBase):
    def visit(self, hour=10, minute=0, *, items=None, **fields):
        base = {
            "first_name": "Anna", "last_name": "R", "phone": self.anna.phone, "email": "",
            "start": aware(self.day, hour, minute), "note": "",
            "items": items or [self.item()],
        }
        return {**base, **fields}

    def item(self, service=None, operator=None, duration_min=45, price=None):
        return {
            "service_id": (service or self.cut30).id,
            "operator_id": (operator or self.giulia).id,
            "duration_min": duration_min,
            "price": price,
        }

    def test_the_visit_keeps_the_duration_and_price_of_the_file(self):
        result = import_visits(self.salon, [
            self.visit(items=[self.item(duration_min=45), self.item(self.man60, self.marta, 90, Decimal("36.00"))]),
        ])
        self.assertEqual((result["created"], result["skipped"], result["errors"]), (1, 0, []))
        appointment = Appointment.objects.get(salon=self.salon)
        self.assertEqual((appointment.client, appointment.operator, appointment.forced), (self.anna, self.giulia, False))
        self.assertEqual(appointment.created_via, Appointment.CreatedVia.IMPORT)
        rows = list(appointment.items.order_by("order").values_list("operator_id", "duration_min", "soak_min", "price"))
        # senza prezzo nel file vale il listino; la durata è sempre quella del file
        self.assertEqual(rows, [
            (self.giulia.id, 45, 0, Decimal("30.00")),
            (self.marta.id, 90, 0, Decimal("36.00")),
        ])

    def test_no_confirmation_and_no_deposit_for_bookings_the_client_already_has(self):
        DepositRule.objects.create(salon=self.salon, name="Sempre", amount_type="pct", amount=Decimal("30"))
        # la stessa visita presa dal banco la caparra la chiederebbe
        self.assertGreater(compute_deposit(self.salon, self.anna, Decimal("30.00")), 0)
        import_visits(self.salon, [self.visit()])
        appointment = Appointment.objects.get(salon=self.salon)
        self.assertEqual(
            (appointment.deposit_status, appointment.deposit_amount),
            (Appointment.DepositStatus.NONE, Decimal("0")),
        )
        self.assertFalse(OutboxEvent.objects.filter(salon=self.salon).exists())

    def test_the_same_file_twice_does_not_double_the_agenda(self):
        visits = [self.visit(10), self.visit(15)]
        import_visits(self.salon, visits)
        again = import_visits(self.salon, visits)
        self.assertEqual((again["created"], again["duplicates"], again["skipped"]), (0, 2, 0))
        self.assertEqual(Appointment.objects.filter(salon=self.salon).count(), 2)

    def test_a_visit_already_here_with_another_service_is_not_doubled(self):
        """06-12 della revisione del 22/12/2026: arrivata dal gestionale collegato, il servizio è quello segnaposto."""
        self.book(self.anna, self.giulia, aware(self.day, 10), [(self.man60, 60, 0)])
        result = import_visits(self.salon, [self.visit(10)])
        self.assertEqual((result["created"], result["duplicates"]), (0, 1))
        # Un'altra operatrice o un'altra ora sono un'altra visita.
        result = import_visits(self.salon, [self.visit(10, items=[self.item(operator=self.marta)]), self.visit(12)])
        self.assertEqual((result["created"], result["duplicates"]), (2, 0))

    def test_a_visit_moved_or_given_to_a_colleague_is_still_the_one_of_the_file(self):
        """01-05 della revisione del 22/12/2026: si corregge una riga del file e lo si ricarica tutto."""
        visits = [self.visit(10), self.visit(12), self.visit(16, items=[self.item(self.man60)])]
        import_visits(self.salon, visits)
        ten, noon, four = Appointment.objects.filter(salon=self.salon).order_by("start")
        move_appointment(ten, aware(self.day + dt.timedelta(days=1), 15), actor=None)
        move_appointment(noon, noon.start, operator=self.marta, actor=None)
        cancel_appointment(four)
        again = import_visits(self.salon, visits)
        self.assertEqual((again["created"], again["duplicates"], again["warnings"]), (0, 3, []))
        self.assertEqual(Appointment.objects.filter(salon=self.salon).count(), 3)

    def test_the_same_hour_with_two_operators_stays_two_visits(self):
        """Madre e figlia con lo stesso telefono: due righe uguali tranne l'operatrice."""
        visits = [self.visit(10), self.visit(10, items=[self.item(operator=self.marta)])]
        self.assertEqual(import_visits(self.salon, visits[:1])["created"], 1)
        # la seconda la prima volta era stata rifiutata: ricaricando il file entra
        again = import_visits(self.salon, visits)
        self.assertEqual((again["created"], again["duplicates"]), (1, 1))
        self.assertEqual(import_visits(self.salon, visits)["duplicates"], 2)

    def test_the_same_service_twice_that_day_comes_with_a_warning(self):
        """Una visita di prima, senza la chiave del file, spostata dalle 10 alle 15: qui non si può sapere."""
        self.book(self.anna, self.giulia, aware(self.day, 15), [(self.cut30, 30, 0)])
        gone = self.book(self.bea, self.giulia, aware(self.day, 16), [(self.cut30, 30, 0)])
        cancel_appointment(gone)
        result = import_visits(self.salon, [
            self.visit(10),
            self.visit(11, items=[self.item(self.man60)]),       # un altro servizio
            self.visit(12, first_name="Bea", phone=self.bea.phone),  # la sua era annullata
            self.visit(13, first_name="Bea", phone=self.bea.phone),  # due nello stesso file: lo sa già
        ])
        self.assertEqual(result["created"], 4)
        self.assertEqual(result["warnings"], [
            {"row": 0, "reason": SAME_DAY_WARNING.format(at="15:00"), "client_id": self.anna.id},
        ])

    def test_a_cancelled_visit_does_not_hide_the_one_that_replaced_it(self):
        """Annullata la manicure, la cliente ha preso un taglio alla stessa ora: nel file c'è solo il taglio."""
        old = self.book(self.anna, self.giulia, aware(self.day, 10), [(self.man60, 60, 0)])
        Appointment.objects.filter(pk=old.pk).update(status=Appointment.Status.CANCELLED)
        self.assertEqual(import_visits(self.salon, [self.visit(10)])["created"], 1)

    def test_two_services_together_in_the_file_are_two_visits(self):
        result = import_visits(self.salon, [self.visit(10), self.visit(10, items=[self.item(self.man60)])])
        self.assertEqual((result["created"], result["duplicates"]), (2, 0))

    def test_the_client_is_found_by_phone_or_created(self):
        result = import_visits(self.salon, [
            self.visit(10, phone="333 000 0001"),  # Anna, scritta senza prefisso
            self.visit(12, first_name="Carla", last_name="Neri", phone="+393331112222"),
        ])
        self.assertEqual((result["created"], result["clients_created"]), (2, 1))
        carla = Client.objects.get(salon=self.salon, phone="+393331112222")
        self.assertEqual((carla.first_name, carla.origin, carla.since), ("Carla", "Import", None))
        self.assertEqual(Client.objects.filter(salon=self.salon).count(), 3)

    def test_without_a_phone_the_name_is_matched_in_either_order(self):
        result = import_visits(self.salon, [
            self.visit(10, first_name="R", last_name="Anna", phone=""),      # cognome prima
            self.visit(12, first_name="Zoe", last_name="Ignota", phone=""),  # nessuna scheda
        ])
        self.assertEqual((result["created"], result["skipped"]), (1, 1))
        self.assertEqual(Appointment.objects.get(salon=self.salon).client, self.anna)
        self.assertEqual(result["errors"][0]["row"], 1)
        self.assertIn("nessuna scheda", result["errors"][0]["reason"])
        self.assertFalse(Client.objects.filter(first_name="Zoe").exists())

    def test_without_a_phone_two_clients_with_the_same_name_are_not_guessed(self):
        Client.objects.create(salon=self.salon, first_name="Anna", last_name="R", phone="+393330000009")
        result = import_visits(self.salon, [self.visit(phone="")])
        self.assertEqual((result["created"], result["skipped"]), (0, 1))
        self.assertIn("2 schede", result["errors"][0]["reason"])

    def test_an_operator_who_cannot_do_the_service_refuses_only_that_visit(self):
        nails_only = self.operator("Sara", services=[self.man60])
        result = import_visits(self.salon, [
            # la scheda nuova di questa visita rifiutata non deve restare in rubrica
            self.visit(10, first_name="Carla", phone="+393331112222", items=[self.item(self.cut30, nails_only)]),
            self.visit(12),
        ])
        self.assertEqual((result["created"], result["skipped"], result["clients_created"]), (1, 1, 0))
        self.assertEqual(result["errors"], [
            {"row": 0, "reason": "Operatrice non idonea per il servizio selezionato"},
        ])
        self.assertFalse(Client.objects.filter(phone="+393331112222").exists())

    def test_a_visit_over_another_or_outside_the_shift_enters_marked_forced(self):
        self.book(self.bea, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        result = import_visits(self.salon, [self.visit(10), self.visit(20)])
        self.assertEqual((result["created"], [w["row"] for w in result["warnings"]]), (2, [0, 1]))
        self.assertEqual(
            list(Appointment.objects.filter(client=self.anna).order_by("start").values_list("forced", flat=True)),
            [True, True],
        )

    def test_two_services_of_the_same_client_side_by_side_are_not_forced(self):
        # pedicure con Giulia e manicure con Marta nello stesso momento: è una seduta sola
        result = import_visits(self.salon, [
            self.visit(10, items=[self.item(self.cut30, self.giulia, 60)]),
            self.visit(10, 30, items=[self.item(self.man60, self.giulia, 60)]),
        ])
        self.assertEqual((result["created"], result["warnings"]), (2, []))

    def test_past_visits_and_impossible_values_are_refused(self):
        yesterday = aware(self.day, 10) - dt.timedelta(days=11)
        result = import_visits(self.salon, [
            self.visit(start=yesterday),
            self.visit(11, items=[self.item(duration_min=0)]),
            self.visit(12, items=[self.item(price=Decimal("-1"))]),
        ])
        self.assertEqual((result["created"], result["skipped"]), (0, 3))
        self.assertEqual([e["row"] for e in result["errors"]], [0, 1, 2])
        self.assertFalse(Appointment.objects.filter(salon=self.salon).exists())

    def test_an_archived_client_is_reported_with_her_profile(self):
        Client.objects.filter(pk=self.anna.pk).update(is_active=False)
        result = import_visits(self.salon, [self.visit()])
        self.assertEqual(result["errors"][0]["client_id"], self.anna.id)

    def test_endpoint_needs_the_agenda_scope_and_logs_once(self):
        body = {"visits": [{
            "first_name": "Anna", "last_name": "R", "phone": self.anna.phone,
            "start": aware(self.day, 10).isoformat(),
            "items": [{"service_id": self.cut30.id, "operator_id": self.giulia.id, "duration_min": 45, "price": "36.00"}],
        }]}
        url = "/api/agenda/appointments/import"
        self.assertEqual(self.post(url, body, self.staff_auth(("clients",), email="rubrica@caccia22.it")).status_code, 403)
        response = self.post(url, body, self.staff_auth())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            {k: response.json()[k] for k in ("created", "duplicates", "skipped", "clients_created")},
            {"created": 1, "duplicates": 0, "skipped": 0, "clients_created": 0},
        )
        log = ActivityLog.objects.get(salon=self.salon, type="appointment.imported")
        self.assertEqual(log.payload["created"], 1)
        self.assertEqual(Appointment.objects.get(salon=self.salon).items.get().price, Decimal("36.00"))
