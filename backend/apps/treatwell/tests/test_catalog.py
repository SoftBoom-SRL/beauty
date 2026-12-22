"""Import da Treatwell per un salone nuovo, e abbinamento per nome di uno esistente."""

from django.test import TestCase
from django.utils import timezone

from apps.catalog.models import Service
from apps.clients.models import Client
from apps.core.models import Salon, SalonSettings
from apps.staff.models import Operator
from apps.treatwell import catalog, customers, inbound, mapping, services
from apps.treatwell.models import TreatwellConnection, TreatwellOp

from .base import GIULIA_TW, PluginTestBase, tw_appointment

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

    def test_a_customer_blacklisted_there_is_born_blacklisted(self):
        """06-17: il campo si chiedeva a Treatwell e si perdeva, e una cliente bloccata prenotava dall'app."""
        known = Client.objects.create(salon=self.salon, first_name="Anna", last_name="Rossi", phone="+393330000001")
        flagged = "2026-11-02T10:00:00+01:00"
        catalog.import_customers(
            self.conn,
            [
                {"id": 1, "full_name": "Carla Neri", "phone": "+39 345 111 2233", "blacklisted_at": flagged},
                {"id": 2, "full_name": "Lia Neri", "phone": "+39 345 111 2234", "blacklisted_at": None},
                # Questa il salone ce l'aveva già: chi bloccare lo decide lui.
                {"id": 3, "full_name": "Anna Rossi", "phone": "333 0000001", "blacklisted_at": flagged},
            ],
        )
        carla = Client.objects.get(phone="+393451112233")
        self.assertEqual((carla.blacklisted_at.isoformat(), carla.blacklist_reason), ("2026-11-02T09:00:00+00:00", customers.BLACKLIST_REASON))
        known.refresh_from_db()
        self.assertEqual((known.blacklisted_at, Client.objects.get(phone="+393451112234").blacklisted_at), (None, None))
        self.assertEqual(mapping.local_for(self.salon, mapping.CUSTOMER, 3), known)

        # Sbloccata dal salone, un secondo import non la blocca di nuovo.
        Client.objects.filter(pk=carla.pk).update(blacklisted_at=None)
        catalog.import_customers(self.conn, [{"id": 1, "full_name": "Carla Neri", "phone": "+39 345 111 2233", "blacklisted_at": flagged}])
        carla.refresh_from_db()
        self.assertIsNone(carla.blacklisted_at)

    def test_mother_and_daughter_with_the_same_number_stay_two(self):
        """06-18: tutte e due le clienti di Treatwell si abbinavano alla madre."""
        rubric = [
            {"id": 1, "full_name": "Carla Neri", "phone": "+39 345 111 2233"},
            {"id": 2, "full_name": "Sofia Neri", "phone": "+39 345 111 2233", "blacklisted_at": "2026-11-02T10:00:00+01:00"},
        ]
        for _ in range(2):
            catalog.import_customers(self.conn, rubric)
        carla, sofia = (mapping.local_for(self.salon, mapping.CUSTOMER, i) for i in (1, 2))
        self.assertEqual((carla.first_name, sofia.first_name, sofia.contact_client), ("Carla", "Sofia", carla))
        self.assertIsNone(carla.blacklisted_at)
        self.assertIsNotNone(sofia.blacklisted_at)
        self.assertEqual(Client.objects.filter(salon=self.salon).count(), 2)

    def test_an_existing_salon_is_matched_by_name_without_creating(self):
        op = Operator.objects.create(salon=self.salon, first_name="Valentina", last_name="")
        found = catalog.save_catalog(self.conn, CATALOG)
        self.assertEqual(found["staff"], 1)
        self.assertEqual(mapping.local_for(self.salon, mapping.STAFF, 162516), op)
        self.assertEqual(Operator.objects.filter(salon=self.salon).count(), 1)


class MatchingTests(TestCase):
    """06-25: con due Giulia di là e una di qua, le prenotazioni di tutte e due finivano nella sua colonna."""

    @classmethod
    def setUpTestData(cls):
        cls.salon = Salon.objects.create(name="Nailys", slug="nailys-test")

    def match(self, there: list[tuple], here: list[tuple], *, seen=None) -> dict:
        """{nome di là: nome di qua} per gli abbinamenti fatti. I nomi sono coppie (nome, cognome)."""
        for first, last in here:
            Operator.objects.create(salon=self.salon, first_name=first, last_name=last)
        rows = [{"id": i, "name": f"{first} {last}".strip(), "first_name": first} for i, (first, last) in enumerate(there, 1)]
        mapping.auto_match(self.salon, {"staff": rows, "services": []}, seen=seen)
        names = {op.id: op.full_name for op in Operator.objects.filter(salon=self.salon)}
        return {rows[tw_id - 1]["name"]: names[op_id] for tw_id, op_id in mapping.current(self.salon, mapping.STAFF).items()}

    def test_two_giulia_there_and_another_one_here(self):
        self.assertEqual(self.match([("Giulia", "Bianchi"), ("Giulia", "Verdi")], [("Giulia", "Rossi")]), {})

    def test_another_surname_is_another_person(self):
        self.assertEqual(self.match([("Giulia", "Bianchi"), ("Marta", "Rossini")], [("Giulia", "Rossi"), ("Marta", "Rossi")]), {})

    def test_the_full_name_comes_first(self):
        found = self.match([("Giulia", ""), ("Giulia", "Rossi")], [("Giulia", "Rossi"), ("Marta", "Blu")])
        self.assertEqual(found, {"Giulia Rossi": "Giulia Rossi"})

    def test_the_first_name_is_enough_when_one_side_has_no_surname(self):
        found = self.match([("Valentina", ""), ("Alessia", "Neri")], [("Valentina", "Blu"), ("Alessia", "")])
        self.assertEqual(found, {"Valentina": "Valentina Blu", "Alessia Neri": "Alessia"})

    def test_the_initial_of_the_surname(self):
        found = self.match([("Giulia", "R."), ("Sara", "Verdi")], [("Giulia", "Rossi"), ("Sara", "V"), ("Sara", "Neri")])
        self.assertEqual(found, {"Giulia R.": "Giulia Rossi", "Sara Verdi": "Sara V"})

    def test_two_possible_colleagues_are_left_to_the_salon(self):
        self.assertEqual(self.match([("Giulia", "")], [("Giulia", "Rossi"), ("Giulia", "Verdi")]), {})
        self.assertEqual(self.match([("Marta", ""), ("Marta", "B.")], [("Marta", "Blu")]), {})

    def test_accents_capitals_and_double_names(self):
        found = self.match([("MARIA GRAZIA", "Neri"), ("Zoé", "")], [("Maria Grazia", ""), ("Maria", ""), ("zoe", "Blu")])
        self.assertEqual(found, {"MARIA GRAZIA Neri": "Maria Grazia", "Zoé": "zoe Blu"})

    def test_a_colleague_already_matched_is_not_given_to_another(self):
        rossi = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="Rossi")
        mapping.link(self.salon, mapping.STAFF, 77, rossi)
        rows = [{"id": 1, "name": "Giulia", "first_name": "Giulia"}]
        self.assertEqual(mapping.auto_match(self.salon, {"staff": rows})["staff"], 0)


class RefreshTests(PluginTestBase):
    """L'elenco di Treatwell si aggiorna da solo quando là cambiano le operatrici o i servizi."""

    def setUp(self):
        super().setUp()
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(cursor=timezone.now().isoformat(), catalog=self.driver.catalog())
        self.conn.refresh_from_db()

    def listed(self, *new):
        """L'elenco di adesso, con in più queste operatrici."""
        data = self.driver.catalog()
        return {**data, "staff": data["staff"] + [{"id": i, "name": name, "first_name": name} for i, name in new]}

    def asks(self):
        self.conn.refresh_from_db()
        return [ask["what"] for ask in self.conn.pending_requests]

    def test_a_match_removed_by_hand_does_not_come_back_by_itself(self):
        mapping.unlink(self.salon, mapping.STAFF, GIULIA_TW)
        catalog.save_catalog(self.conn, self.listed(), only_new=True)
        self.assertIsNone(mapping.local_for(self.salon, mapping.STAFF, GIULIA_TW))
        # «Aggiorna l'elenco» dal pannello invece riprova tutto.
        catalog.save_catalog(self.conn, self.listed())
        self.assertEqual(mapping.local_for(self.salon, mapping.STAFF, GIULIA_TW), self.giulia)

    def test_a_new_match_asks_to_read_the_agenda_again(self):
        """06-14: le prenotazioni della collega erano state saltate quando non era abbinata."""
        catalog.save_catalog(self.conn, self.listed((900, "Nora")), only_new=True)
        self.assertEqual(self.asks(), [])
        nora = self.operator("Sara")
        catalog.save_catalog(self.conn, self.listed((900, "Nora"), (901, "Sara")), only_new=True)
        self.assertEqual(mapping.local_for(self.salon, mapping.STAFF, 901), nora)
        self.assertEqual(self.asks(), ["reread"])

    def test_before_the_first_reading_there_is_nothing_to_read_again(self):
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(cursor="")
        self.conn.refresh_from_db()
        self.operator("Sara")
        catalog.save_catalog(self.conn, self.listed((901, "Sara")), only_new=True)
        self.assertEqual(self.asks(), [])

    def test_visits_waiting_for_a_match_start_again(self):
        """06-31: ripartivano solo dall'abbinamento a mano, non da quello fatto dall'import."""
        for refresh in (catalog.save_catalog, catalog.import_catalog):
            with self.subTest(refresh.__name__):
                mapping.unlink(self.salon, mapping.STAFF, GIULIA_TW)
                visit = self.book_here(10 if refresh is catalog.save_catalog else 12)
                self.assertEqual(self.ops(appointment=visit), [("book", "blocked")])
                refresh(self.conn, self.listed())
                self.assertEqual(self.ops(appointment=visit), [("book", "pending")])

    def test_who_is_no_longer_there_needs_no_match(self):
        """Il suo avviso restava per sempre: nell'elenco da abbinare non c'era più."""
        inbound.apply_changes(self.conn, [tw_appointment(9001, date=self.day, staff=55555)], [])
        self.conn.refresh_from_db()
        self.assertIn("#55555", self.conn.last_error)
        catalog.save_catalog(self.conn, self.listed(), only_new=True)
        self.conn.refresh_from_db()
        self.assertEqual((self.conn.unmapped_staff, self.conn.last_error), ([], ""))

    def test_the_warning_uses_the_new_name(self):
        inbound.apply_changes(self.conn, [tw_appointment(9001, date=self.day, staff=900)], [])
        catalog.save_catalog(self.conn, self.listed((900, "Nora")), only_new=True)
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.last_error.endswith("Nora"))

    def test_the_import_is_done_only_at_the_end(self):
        """06-23: operatrici e servizi risultavano «importati» prima di aver letto la rubrica."""
        catalog.import_catalog(self.conn, self.listed())
        self.conn.refresh_from_db()
        self.assertIsNone(self.conn.imported_at)

    def test_a_match_chosen_by_hand_retries_and_reads_again(self):
        mapping.unlink(self.salon, mapping.STAFF, GIULIA_TW)
        visit = self.book_here(10)
        services.save_mapping(self.conn, [{"treatwell_id": GIULIA_TW, "operator_id": self.giulia.id}], [], None)
        self.assertEqual(self.ops(appointment=visit), [("book", "pending")])
        self.assertEqual(self.asks(), ["reread"])
        self.assertEqual(TreatwellOp.objects.filter(status="blocked").count(), 0)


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
