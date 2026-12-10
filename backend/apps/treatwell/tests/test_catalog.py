"""Import da Treatwell per un salone nuovo, e abbinamento per nome di uno esistente."""

from django.test import TestCase

from apps.catalog.models import Service
from apps.clients.models import Client
from apps.core.models import Salon, SalonSettings
from apps.staff.models import Operator
from apps.treatwell import catalog, mapping
from apps.treatwell.models import TreatwellConnection

TT = [
    {"day": 0, "start_time": None, "end_time": None, "start_break": None, "end_break": None},
    {"day": 1, "start_time": "09:30", "end_time": "18:00", "start_break": "13:00", "end_break": "13:15"},
    {"day": 6, "start_time": "09:30", "end_time": "18:00", "start_break": None, "end_break": None},
]
CATALOG = {
    "staff": [
        {"id": 162516, "name": "Valentina", "first_name": "Valentina", "last_name": "", "time_table": TT},
        {"id": 93289, "name": "Alessia", "first_name": "Alessia", "last_name": "", "time_table": TT},
    ],
    "services": [
        {"id": 681134, "name": "Applicazione Smalto", "category": "Mani", "price": 10,
         "staff": [{"staff_id": 162516, "duration_min": 15}, {"staff_id": 93289, "duration_min": 15}]},
        {"id": 700001, "name": "Refill gel", "category": "Mani", "price": 40,
         "staff": [{"staff_id": 162516, "duration_min": 60}, {"staff_id": 93289, "duration_min": 75}]},
    ],
}


class ImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.salon = Salon.objects.create(name="Nailys", slug="nailys-test")
        SalonSettings.objects.create(salon=cls.salon)
        cls.conn = TreatwellConnection.objects.create(salon=cls.salon, bridge_key_hash="x" * 64)

    def test_a_new_salon_gets_staff_shifts_and_services(self):
        counts = catalog.import_catalog(self.conn, CATALOG)
        self.assertEqual(counts, {"operators": 2, "categories": 1, "services": 2})
        vale = mapping.local_for(self.salon, mapping.STAFF, 162516)
        self.assertEqual(vale.first_name, "Valentina")
        # Treatwell conta da domenica, il portale da lunedì: il giorno 1 è il lunedì (0).
        shifts = {(s.weekday, s.start_min, s.end_min, s.break_start_min) for s in vale.shifts.all()}
        self.assertEqual(shifts, {(0, 570, 1080, 780), (5, 570, 1080, None)})
        refill = mapping.local_for(self.salon, mapping.SERVICE, 700001)
        self.assertEqual(refill.operators.count(), 2)
        self.assertIn(refill.duration_min, (60, 75))

    def test_importing_twice_does_not_duplicate(self):
        catalog.import_catalog(self.conn, CATALOG)
        catalog.import_catalog(self.conn, CATALOG)
        self.assertEqual(Operator.objects.filter(salon=self.salon).count(), 2)
        self.assertEqual(Service.objects.filter(salon=self.salon).count(), 2)

    def test_customers_are_imported_and_linked_by_phone(self):
        result = catalog.import_customers(
            self.conn,
            [
                {"id": 1, "first_name": "Carla", "last_name": "Neri", "phone": "+39 345 111 2233"},
                {"id": 2, "full_name": "Senza Numero", "phone": ""},
            ],
        )
        self.assertEqual(result["created"], 2)
        self.assertEqual(mapping.local_for(self.salon, mapping.CUSTOMER, 1), Client.objects.get(phone="+393451112233"))

    def test_an_existing_salon_is_matched_by_name_without_creating(self):
        op = Operator.objects.create(salon=self.salon, first_name="Valentina", last_name="")
        found = catalog.save_catalog(self.conn, CATALOG)
        self.assertEqual(found["staff"], 1)
        self.assertEqual(mapping.local_for(self.salon, mapping.STAFF, 162516), op)
        self.assertEqual(Operator.objects.filter(salon=self.salon).count(), 1)


class GenericTextsMigrationTests(TestCase):
    """I testi già scritti con «Treatwell» diventano generici, solo nei saloni collegati."""

    def test_connected_salons_are_renamed_others_are_not(self):
        import importlib

        from django.apps import apps as django_apps

        from apps.agenda.models import Appointment, AppointmentService
        from apps.catalog.models import ServiceCategory
        from apps.core.models import ActivityLog

        migration = importlib.import_module("apps.treatwell.migrations.0003_testi_generici")
        linked = Salon.objects.create(name="Collegato", slug="collegato-gen")
        other = Salon.objects.create(name="Altro", slug="altro-gen")
        TreatwellConnection.objects.create(salon=linked)
        made = {}
        for salon in (linked, other):
            client = Client.objects.create(salon=salon, first_name="A", phone=f"+3933300000{salon.id:02d}", origin="Treatwell")
            op = Operator.objects.create(salon=salon, first_name="Op", last_name="")
            cat = ServiceCategory.objects.create(salon=salon, name_it="Mani")
            svc = Service.objects.create(salon=salon, category=cat, name_it="S", duration_min=30, price=10)
            appt = Appointment.objects.create(salon=salon, client=client, operator=op, start="2026-12-24T09:30:00+01:00", created_via="treatwell", note="Da Treatwell")
            AppointmentService.objects.create(appointment=appt, service=svc, operator=op, duration_min=30, price=10)
            log = ActivityLog.objects.create(salon=salon, type="appointment.created", summary="Prenotazione da Treatwell per A")
            made[salon.slug] = (client, appt, log)

        migration.rename(django_apps, None)

        client, appt, log = (x.__class__.objects.get(pk=x.pk) for x in made["collegato-gen"])
        self.assertEqual((client.origin, appt.note, log.summary), ("Gestionale esterno", "Dal gestionale esterno", "Prenotazione dal gestionale esterno per A"))
        client, appt, log = (x.__class__.objects.get(pk=x.pk) for x in made["altro-gen"])
        self.assertEqual((client.origin, appt.note, log.summary), ("Treatwell", "Da Treatwell", "Prenotazione da Treatwell per A"))
