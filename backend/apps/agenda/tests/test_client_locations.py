"""Web app cliente con più sedi: la cliente sceglie la sede, e operatrici,
orari e prenotazione sono quelli di quella sede.

Prima l'app prenotava sempre nella sede principale: con due sedi la cliente
della seconda non trovava le sue operatrici né i suoi orari. Senza `location_id`
(un salone con una sede sola, o l'app aperta prima dell'aggiornamento) tutto
resta com'era: la sede principale. Le sedi oltre alla principale si prenotano
dall'app solo se il titolare le rende prenotabili online (`bookable_online`).
"""

import json

from apps.agenda.models import Appointment
from apps.core.models import Location, Salon
from common.testing import aware, post_json

from .base import RealShiftsTestBase


class ClientLocationsTestBase(RealShiftsTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # Giulia lavora in centro (la principale), Marta al mare.
        cls.centro = Location.objects.create(salon=cls.salon, name="Centro", address="Via Roma 1", is_default=True)
        cls.mare = Location.objects.create(
            salon=cls.salon, name="Mare", address="Lungomare 5", phone="+390541000", bookable_online=True,
        )
        cls.giulia.location = cls.centro
        cls.giulia.save(update_fields=["location"])
        cls.marta.location = cls.mare
        cls.marta.save(update_fields=["location"])

    def public_slots(self, **extra):
        params = {
            "salon": self.salon.slug,
            "date": self.day.isoformat(),
            "items": json.dumps([{"service_id": self.cut30.id}]),
            **extra,
        }
        res = self.client.get("/api/agenda/public/availability", params)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def client_slots(self, **extra):
        params = {"date": self.day.isoformat(), "items": json.dumps([{"service_id": self.cut30.id}]), **extra}
        return self.client.get("/api/agenda/client/availability", params, **self.client_auth())

    def book_from_app(self, hour=10, **extra):
        body = {"items": [{"service_id": self.cut30.id}], "start": aware(self.day, hour).isoformat(), **extra}
        return post_json(self.client, "/api/agenda/client/appointments", body, **self.client_auth())

    @staticmethod
    def operators_of(slots, start):
        return {a["operator_id"] for s in slots if s["start"] == start.isoformat() for a in s["assignment"]}


class PublicLocationsTests(ClientLocationsTestBase):
    def test_the_locations_are_listed_with_the_main_one_first(self):
        res = self.client.get("/api/agenda/public/locations", {"salon": self.salon.slug})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(
            res.json(),
            [
                {"id": self.centro.id, "name": "Centro", "address": "Via Roma 1", "phone": "", "is_default": True,
                 "opening_hours_week": None},
                {"id": self.mare.id, "name": "Mare", "address": "Lungomare 5", "phone": "+390541000",
                 "is_default": False, "opening_hours_week": None},
            ],
        )

    def test_a_location_with_its_own_hours_shows_them_the_others_follow_the_salon(self):
        """La Home della web app mostrava gli orari del salone anche per Mare,
        che ha orari suoi (aperto la domenica): la cliente con la visita a Mare
        leggeva «Dom chiuso». Gli orari della sede ci sono; null = quelli del
        salone, che restano nel branding pubblico."""
        week = {str(d): [["09:00", "19:00"]] for d in range(6)} | {"6": []}
        mare_week = week | {"6": [["10:00", "14:00"]]}
        self.settings_row.opening_hours_week = week
        self.settings_row.location_opening_hours = {str(self.mare.id): mare_week}
        self.settings_row.save()
        res = self.client.get("/api/agenda/public/locations", {"salon": self.salon.slug})
        self.assertEqual(res.status_code, 200, res.content)
        hours = {row["name"]: row["opening_hours_week"] for row in res.json()}
        self.assertEqual(hours, {"Centro": None, "Mare": mare_week})
        # una sede non prenotabile online non compare, con o senza orari suoi
        lago = Location.objects.create(salon=self.salon, name="Lago")
        self.settings_row.location_opening_hours = {str(self.mare.id): mare_week, str(lago.id): week}
        self.settings_row.save()
        names = [row["name"] for row in self.client.get("/api/agenda/public/locations", {"salon": self.salon.slug}).json()]
        self.assertEqual(names, ["Centro", "Mare"])

    def test_the_branding_says_if_there_is_a_choice(self):
        # L'app lo legge all'avvio: se poi l'elenco delle sedi non arriva, non
        # prenota nella principale senza dirlo (12-04 della revisione del 22/12/2026).
        def choice():
            res = self.client.get("/api/core/public/branding", {"salon": self.salon.slug})
            self.assertEqual(res.status_code, 200, res.content)
            self.assertEqual(res.json()["address"], "Via Roma 1")
            return res.json()["multi_location"]

        self.assertIs(choice(), True)
        Location.objects.filter(pk=self.mare.pk).update(bookable_online=False)
        self.assertIs(choice(), False)

    def test_an_unknown_salon_is_404(self):
        self.assertEqual(self.client.get("/api/agenda/public/locations", {"salon": "nessuno"}).status_code, 404)

    def test_the_list_is_limited_per_ip_like_the_other_public_endpoints(self):
        """Rilievo #22: senza tetto per IP chiunque poteva interrogare a raffica
        le sedi di ogni salone, mentre listino, operatrici e orari ce l'hanno."""
        from unittest import mock

        with mock.patch("apps.agenda.api.client_app.PUBLIC_LOCATIONS_MAX_PER_WINDOW", 2):
            codes = [
                self.client.get("/api/agenda/public/locations", {"salon": self.salon.slug}).status_code
                for _ in range(3)
            ]
        self.assertEqual(codes, [200, 200, 429])


class ChosenLocationTests(ClientLocationsTestBase):
    def test_times_and_operators_are_those_of_the_chosen_location(self):
        ten = aware(self.day, 10)
        # Senza sede: la principale, con Giulia sola (come prima).
        self.assertEqual(self.operators_of(self.public_slots(), ten), {self.giulia.id})
        # Al mare: Marta.
        self.assertEqual(self.operators_of(self.public_slots(location_id=self.mare.id), ten), {self.marta.id})
        res = self.client_slots(location_id=self.mare.id)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.operators_of(res.json(), ten), {self.marta.id})

    def test_a_busy_operator_in_one_location_does_not_empty_the_other(self):
        self.book(self.bea, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        ten = aware(self.day, 10).isoformat()
        self.assertNotIn(ten, [s["start"] for s in self.public_slots()])
        self.assertIn(ten, [s["start"] for s in self.public_slots(location_id=self.mare.id)])

    def test_the_booking_lands_in_the_chosen_location(self):
        res = self.book_from_app(location_id=self.mare.id)
        self.assertEqual(res.status_code, 200, res.content)
        appointment = Appointment.objects.get(pk=res.json()["id"])
        self.assertEqual((appointment.location, appointment.operator), (self.mare, self.marta))

    def test_the_public_operators_are_those_of_the_chosen_location(self):
        sara = self.operator("Sara")  # senza sede: lavora ovunque
        url = "/api/staff/public/operators"
        main = {o["id"] for o in self.client.get(url, {"salon": self.salon.slug}).json()}
        sea = {o["id"] for o in self.client.get(url, {"salon": self.salon.slug, "location_id": self.mare.id}).json()}
        self.assertEqual(main, {self.giulia.id, sara.id})
        self.assertEqual(sea, {self.marta.id, sara.id})

    def test_a_location_of_another_salon_is_404_everywhere(self):
        other = Salon.objects.create(name="Altro", slug="altro-salone")
        foreign = Location.objects.create(salon=other, name="Fuori", is_default=True)
        params = {"salon": self.salon.slug, "date": self.day.isoformat(),
                  "items": json.dumps([{"service_id": self.cut30.id}]), "location_id": foreign.id}
        self.assertEqual(self.client.get("/api/agenda/public/availability", params).status_code, 404)
        self.assertEqual(self.client_slots(location_id=foreign.id).status_code, 404)
        self.assertEqual(
            self.client.get("/api/staff/public/operators", {"salon": self.salon.slug, "location_id": foreign.id}).status_code,
            404,
        )
        self.assertEqual(self.book_from_app(location_id=foreign.id).status_code, 404)
        self.assertFalse(Appointment.objects.exists())

    def test_moving_stays_in_the_location_of_the_visit(self):
        res = self.book_from_app(location_id=self.mare.id)
        visit = res.json()["id"]
        # La sede chiesta non conta: lo spostamento cerca dove la visita è fissata.
        res = self.client_slots(exclude_appointment_id=visit, location_id=self.centro.id)
        self.assertEqual(res.status_code, 200, res.content)
        operators = {a["operator_id"] for s in res.json() for a in s["assignment"]}
        self.assertEqual(operators, {self.marta.id})

    def test_a_visit_without_location_moves_to_the_times_the_app_offers(self):
        """01-09 della revisione del 22/12/2026: l'app offriva le 18:30 del Centro (9–21) e poi rispondeva 409."""
        self.settings_row.opening_hours_week = {str(d): [["09:00", "18:00"]] for d in range(7)}
        self.settings_row.location_opening_hours = {
            str(self.centro.id): {str(d): [["09:00", "21:00"]] for d in range(7)},
        }
        self.settings_row.save()
        visit = self.book(self.anna, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        self.assertIsNone(visit.location_id)
        slots = self.client_slots(exclude_appointment_id=visit.id).json()
        evening = aware(self.day, 18, 30).isoformat()
        self.assertIn(evening, {s["start"] for s in slots})
        res = post_json(
            self.client, f"/api/agenda/client/appointments/{visit.id}/move", {"start": evening}, **self.client_auth()
        )
        self.assertEqual(res.status_code, 200, res.content)
        visit.refresh_from_db()
        self.assertEqual((visit.start, visit.location_id), (aware(self.day, 18, 30), None))


class WithoutChoiceTests(ClientLocationsTestBase):
    """Senza `location_id` l'app lavora sulla sede principale, esattamente come prima."""

    def test_without_location_the_main_one_is_used_as_before(self):
        from apps.agenda.services.availability import get_free_slots, smart_slots

        before = smart_slots(self.salon, get_free_slots(
            self.salon, self.day, [{"service_id": self.cut30.id}], self.centro,
        ))
        self.assertEqual(self.public_slots(), json.loads(json.dumps(before, default=str)))
        self.assertEqual(self.public_slots(location_id=self.centro.id), self.public_slots())
        res = self.book_from_app()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Appointment.objects.get(pk=res.json()["id"]).location, self.centro)

    def test_a_salon_with_one_location_sees_no_difference(self):
        self.mare.delete()
        res = self.client.get("/api/agenda/public/locations", {"salon": self.salon.slug})
        self.assertEqual([loc["id"] for loc in res.json()], [self.centro.id])
        self.assertEqual(self.public_slots(location_id=self.centro.id), self.public_slots())


class NotChosenByTheOwnerTests(ClientLocationsTestBase):
    """Un salone che aveva già più sedi: senza la scelta del titolare l'app resta sulla principale.

    Prima dell'impostazione `bookable_online` ogni sede compariva da sola nel passo
    «Scegli la sede», e la visita nasceva in una sede che la reception non guardava.
    """

    def setUp(self):
        super().setUp()
        Location.objects.filter(pk=self.mare.pk).update(bookable_online=False)

    def test_only_the_main_location_is_offered(self):
        res = self.client.get("/api/agenda/public/locations", {"salon": self.salon.slug})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual([loc["id"] for loc in res.json()], [self.centro.id])

    def test_a_location_not_open_to_the_app_is_refused_everywhere(self):
        params = {"salon": self.salon.slug, "date": self.day.isoformat(),
                  "items": json.dumps([{"service_id": self.cut30.id}]), "location_id": self.mare.id}
        self.assertEqual(self.client.get("/api/agenda/public/availability", params).status_code, 400)
        self.assertEqual(self.client_slots(location_id=self.mare.id).status_code, 400)
        res = self.book_from_app(location_id=self.mare.id)
        self.assertEqual(res.status_code, 400)
        self.assertIn("non si prenota online", res.json()["detail"])
        self.assertFalse(Appointment.objects.exists())
        # Senza sede, la principale come sempre.
        res = self.book_from_app()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Appointment.objects.get(pk=res.json()["id"]).location, self.centro)

    def test_the_owner_opens_a_location_and_the_old_dashboard_does_not_close_it(self):
        from apps.accounts.models import Membership, User
        from common.testing import bearer, put_json

        owner = User.objects.create_user(email="titolare@sedi.it", password="x" * 10)
        Membership.objects.create(user=owner, salon=self.salon, is_owner=True)
        auth = bearer(owner, self.salon)
        url = f"/api/core/locations/{self.mare.id}"
        res = put_json(self.client, url, {"name": "Mare", "address": "Lungomare 5", "bookable_online": True}, **auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["bookable_online"])
        # La dashboard di prima (aperta durante il deploy) non manda il campo: resta acceso.
        res = put_json(self.client, url, {"name": "Mare al porto", "address": "Lungomare 5"}, **auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.mare.refresh_from_db()
        self.assertEqual((self.mare.name, self.mare.bookable_online), ("Mare al porto", True))
        ids = [loc["id"] for loc in self.client.get("/api/agenda/public/locations", {"salon": self.salon.slug}).json()]
        self.assertEqual(ids, [self.centro.id, self.mare.id])


class ClientAppointmentsSayWhereTests(ClientLocationsTestBase):
    """Rilievo #34 (con #2): dopo la prenotazione la web app dice in quale sede è la visita.

    La sede compariva solo nel riepilogo e nella schermata finale della
    prenotazione: Home, Prenotazioni, Sposta e Annulla non la sapevano, e
    «Indicazioni» e l'evento del calendario puntavano al nome del salone.
    Una visita senza sede (presa in salone o importata) è della principale.
    """

    def place(self, location):
        return {"id": location.id, "name": location.name, "address": location.address, "phone": location.phone}

    def test_list_booking_move_and_cancel_carry_the_location(self):
        res = self.book_from_app(location_id=self.mare.id)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location"], self.place(self.mare))
        desk = self.book(self.anna, self.giulia, aware(self.day, 15), [(self.cut30, 30, 0)])  # senza sede
        listed = self.client.get("/api/agenda/client/appointments", **self.client_auth()).json()
        self.assertEqual(
            {a["id"]: a["location"]["name"] for a in listed["upcoming"]},
            {res.json()["id"]: "Mare", desk.id: "Centro"},
        )
        moved = post_json(
            self.client, f"/api/agenda/client/appointments/{desk.id}/move",
            {"start": aware(self.day, 16).isoformat()}, **self.client_auth(),
        )
        self.assertEqual(moved.status_code, 200, moved.content)
        self.assertEqual(moved.json()["location"], self.place(self.centro))
        cancelled = post_json(
            self.client, f"/api/agenda/client/appointments/{res.json()['id']}/cancel", {}, **self.client_auth(),
        )
        self.assertEqual(cancelled.json()["location"]["name"], "Mare")

    def test_with_one_location_open_online_the_answers_are_those_of_before(self):
        Location.objects.filter(pk=self.mare.pk).update(bookable_online=False)
        res = self.book_from_app()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIsNone(res.json()["location"])
        listed = self.client.get("/api/agenda/client/appointments", **self.client_auth()).json()
        self.assertEqual([a["location"] for a in listed["upcoming"]], [None])
