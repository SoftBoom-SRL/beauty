"""Operatrice scelta o assegnata: il segno «Richiesta» / «Assegnata» su ogni servizio.

True se la cliente (web app) ha indicato l'operatrice, False se ha scelto
«prima disponibile» o l'ha trovata la ricerca (assistente vocale); None per le
visite di prima e per quelle prese dalla dashboard (nessun segno): la
reception clicca la colonna dell'operatrice libera anche per una prenotazione
al telefono, e dedurne «Richiesta» metteva il cuore su quasi ogni visita nuova.
Spostare, staccare, cambiare operatrice dal pannello e «torna indietro» non lo
cambiano.
"""

from ..models import Appointment, AppointmentService
from ..services.resolution import requested_flags
from .base import RealShiftsTestBase, aware


class RequestedFlagsTests(RealShiftsTestBase):
    def test_flags_follow_the_request(self):
        items = [
            {"service_id": 1, "operator_id": 7},
            {"service_id": 2, "operator_id": None},
            {"service_id": 3, "operator_id": None},  # aggiuntivo del secondo
            {"service_id": 4, "operator_id": 7, "operator_requested": False},
            {"service_id": 5, "operator_id": 7, "operator_requested": None},
        ]
        self.assertEqual(
            requested_flags(items, [False, False, True, False, False]),
            [True, False, False, False, None],
        )

    def test_without_inference_only_explicit_marks_count(self):
        """La dashboard (`infer=False`): `operator_id` non è un segno; l'aggiuntivo segue il suo servizio."""
        items = [
            {"service_id": 1, "operator_id": 7},
            {"service_id": 2, "operator_id": None},
            {"service_id": 3, "operator_id": 7, "operator_requested": True},
            {"service_id": 4, "operator_id": None},  # aggiuntivo del terzo
        ]
        self.assertEqual(requested_flags(items, [False, False, False, True], infer=False), [None, None, True, True])

    def test_an_addon_without_operator_takes_the_mark_of_its_service(self):
        items = [{"service_id": 1, "operator_id": 7}, {"service_id": 2, "operator_id": None}]
        self.assertEqual(requested_flags(items, [False, True]), [True, True])


class OperatorRequestedBookingTests(RealShiftsTestBase):
    def setUp(self):
        self.auth = self.staff_auth(("agenda",))

    def create(self, operator_id, hour=10, client=None):
        res = self.post(
            "/api/agenda/appointments",
            {
                "client_id": (client or self.anna).id,
                "items": [{"service_id": self.cut30.id, "operator_id": operator_id}],
                "start": aware(self.day, hour).isoformat(),
            },
            self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def book_from_app(self, items, hour=10):
        res = self.post(
            "/api/agenda/client/appointments", {"items": items, "start": aware(self.day, hour).isoformat()},
            self.client_auth(),
        )
        self.assertEqual(res.status_code, 200, res.content)
        return self.client.get(f"/api/agenda/appointments/{res.json()['id']}", **self.auth).json()

    def test_the_dashboard_leaves_no_mark(self):
        """La colonna cliccata dalla reception non è una richiesta della cliente."""
        self.assertIsNone(self.create(self.marta.id)["items"][0]["operator_requested"])
        self.assertIsNone(self.create(None, hour=12)["items"][0]["operator_requested"])

    def test_app_booking_with_and_without_the_stylist(self):
        auth = self.client_auth()
        chosen = self.post(
            "/api/agenda/client/appointments",
            {"items": [{"service_id": self.cut30.id, "operator_id": self.marta.id}], "start": aware(self.day, 10).isoformat()},
            auth,
        )
        self.assertEqual(chosen.status_code, 200, chosen.content)
        anyone = self.post(
            "/api/agenda/client/appointments",
            {"items": [{"service_id": self.cut30.id}], "start": aware(self.day, 12).isoformat()},
            auth,
        )
        self.assertEqual(anyone.status_code, 200, anyone.content)
        flags = dict(
            AppointmentService.objects.filter(appointment__client=self.anna).values_list(
                "appointment__start", "operator_requested"
            )
        )
        self.assertEqual(flags, {aware(self.day, 10): True, aware(self.day, 12): False})

    def test_visits_from_before_have_no_mark(self):
        visit = self.book(self.anna, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        data = self.client.get(f"/api/agenda/appointments/{visit.id}", **self.auth).json()
        self.assertIsNone(data["items"][0]["operator_requested"])

    def test_moving_keeps_the_mark(self):
        data = self.book_from_app([{"service_id": self.cut30.id}])
        res = self.post(
            f"/api/agenda/appointments/{data['id']}/move",
            {"start": aware(self.day, 15).isoformat(), "operator_id": self.marta.id},
            self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["items"][0]["operator_requested"], False)

    def test_changing_the_operator_from_the_panel_keeps_the_mark_and_undo_restores_it(self):
        data = self.book_from_app([{"service_id": self.cut30.id, "operator_id": self.giulia.id}])
        item = data["items"][0]
        res = self.put(
            f"/api/agenda/appointments/{data['id']}",
            {"items": [
                {"id": item["id"], "service_id": self.cut30.id, "operator_id": self.marta.id},
                {"service_id": self.man60.id, "operator_id": None},
            ]},
            self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        # il servizio aggiunto dal pannello non ha segno: l'ha messo la reception
        self.assertEqual([it["operator_requested"] for it in res.json()["items"]], [True, None])
        undo = self.post("/api/agenda/undo", {}, self.auth)
        self.assertEqual(undo.status_code, 200, undo.content)
        rows = list(Appointment.objects.get(id=data["id"]).items.values_list("operator_requested", flat=True))
        self.assertEqual(rows, [True])

    def test_split_carries_the_mark(self):
        data = self.book_from_app([
            {"service_id": self.cut30.id, "operator_id": self.giulia.id},
            {"service_id": self.man60.id, "operator_id": None},
        ])
        moved = data["items"][1]
        res = self.post(
            f"/api/agenda/appointments/{data['id']}/split",
            {"item_id": moved["id"], "start": aware(self.day, 15).isoformat()},
            self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual([it["operator_requested"] for it in res.json()["created"]["items"]], [False])
        self.assertEqual([it["operator_requested"] for it in res.json()["original"]["items"]], [True])


class ExtendingAddonMarkTests(RealShiftsTestBase):
    """Un aggiuntivo che allunga («Capelli lunghi +15'», `addon_adds_time`) senza
    operatrice indicata va a chi fa il servizio a cui si appoggia, come la nail
    art: ne prende anche il segno. Senza, la piega prenotata con Giulia era
    «Richiesta» e i suoi quindici minuti in più, fatti da Giulia, «Assegnata»
    come una «prima disponibile» (l'app manda gli aggiuntivi senza operatrice)."""

    @classmethod
    def setUpTestData(cls):
        from decimal import Decimal

        from apps.catalog.models import Service

        super().setUpTestData()
        cls.long_hair = Service.objects.create(
            salon=cls.salon, category=cls.cat, name_it="Capelli lunghi", duration_min=15,
            price=Decimal("8.00"), is_addon=True, addon_adds_time=True,
        )
        cls.giulia.services.add(cls.long_hair)
        cls.marta.services.add(cls.long_hair)

    def setUp(self):
        self.auth = self.staff_auth(("agenda",))

    def create(self, items):
        res = self.post(
            "/api/agenda/appointments",
            {"client_id": self.anna.id, "items": items, "start": aware(self.day, 10).isoformat()},
            self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def book_from_app(self, items):
        res = self.post(
            "/api/agenda/client/appointments", {"items": items, "start": aware(self.day, 10).isoformat()},
            self.client_auth(),
        )
        self.assertEqual(res.status_code, 200, res.content)
        return self.client.get(f"/api/agenda/appointments/{res.json()['id']}", **self.auth).json()

    def test_from_the_dashboard_neither_has_a_mark(self):
        data = self.create([
            {"service_id": self.man60.id, "operator_id": self.giulia.id},
            {"service_id": self.long_hair.id, "operator_id": None},
        ])
        self.assertEqual([it["operator_id"] for it in data["items"]], [self.giulia.id, self.giulia.id])
        self.assertEqual([it["operator_requested"] for it in data["items"]], [None, None])

    def test_from_the_app_too(self):
        res = self.post(
            "/api/agenda/client/appointments",
            {
                "items": [
                    {"service_id": self.man60.id, "operator_id": self.marta.id},
                    {"service_id": self.long_hair.id, "operator_id": None},
                ],
                "start": aware(self.day, 10).isoformat(),
            },
            self.client_auth(),
        )
        self.assertEqual(res.status_code, 200, res.content)
        rows = list(
            Appointment.objects.get(id=res.json()["id"]).items.order_by("order").values_list("operator_requested", flat=True)
        )
        self.assertEqual(rows, [True, True])

    def test_first_available_stays_assigned(self):
        data = self.book_from_app([
            {"service_id": self.man60.id, "operator_id": None},
            {"service_id": self.long_hair.id, "operator_id": None},
        ])
        self.assertEqual([it["operator_requested"] for it in data["items"]], [False, False])

    def test_added_from_the_panel_it_takes_the_mark_of_its_service(self):
        data = self.book_from_app([{"service_id": self.man60.id, "operator_id": self.giulia.id}])
        main = data["items"][0]
        res = self.put(
            f"/api/agenda/appointments/{data['id']}",
            {"items": [
                {"id": main["id"], "service_id": self.man60.id, "operator_id": self.giulia.id},
                {"service_id": self.long_hair.id, "operator_id": None, "duration_min": 0, "soak_min": 0},
            ]},
            self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual([it["operator_requested"] for it in res.json()["items"]], [True, True])
