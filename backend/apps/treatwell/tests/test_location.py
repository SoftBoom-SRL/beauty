"""La sede collegata a Treatwell: dove arrivano le prenotazioni prese là, e
quali visite prese qui si prenotano là.

Prima tutto finiva nella sede principale, e verso Treatwell andavano le visite
di ogni sede: con due sedi, la seconda riempiva l'agenda di Treatwell della
prima. Senza scelta (la colonna vuota di chi era già collegato) resta tutto
com'era.
"""

from apps.agenda.models import Appointment
from apps.core.models import Location, Salon
from apps.treatwell import catalog, inbound, mapping, outbound
from apps.treatwell.models import TreatwellConnection, TreatwellOp
from common.testing import aware, put_json

from .base import GIULIA_TW, MANICURE_TW, TreatwellTestBase, tw_appointment
from .test_catalog import CATALOG


class TreatwellLocationTestBase(TreatwellTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.centro = Location.objects.create(salon=cls.salon, name="Centro", is_default=True)
        cls.mare = Location.objects.create(salon=cls.salon, name="Mare")

    def connect_to(self, location):
        self.conn.location = location
        self.conn.save(update_fields=["location"])

    def book_here(self, location, hour=10):
        """Una visita presa qui (assistente vocale) nella sede `location`, con Giulia."""
        with self.captureOnCommitCallbacks(execute=True):
            appt = self.book(self.anna, self.giulia, aware(self.day, hour), [(self.man60, 60, 0)])
            appt.created_via = Appointment.CreatedVia.YOURANG
            appt.location = location
            appt.save()
        return appt

    def queued(self, appt):
        return TreatwellOp.objects.filter(appointment=appt, status__in=TreatwellOp.OPEN_STATUSES).first()


class WithoutChoiceTests(TreatwellLocationTestBase):
    """Il salone già collegato non sceglie niente: tutto come prima."""

    def test_treatwell_bookings_land_in_the_main_location(self):
        inbound.apply_changes(self.conn, [tw_appointment(9001, date=self.day)], [])
        self.assertEqual(Appointment.objects.get(treatwell_links__treatwell_id=9001).location, self.centro)

    def test_visits_of_every_location_go_to_treatwell(self):
        for location, hour in ((self.centro, 10), (self.mare, 12), (None, 14)):
            op = self.queued(self.book_here(location, hour))
            self.assertEqual(op.kind, TreatwellOp.Kind.BOOK, location)

    def test_treatwell_bookings_keep_the_salon_price(self):
        inbound.apply_changes(self.conn, [tw_appointment(9001, date=self.day)], [])
        item = Appointment.objects.get(treatwell_links__treatwell_id=9001).items.get()
        self.assertEqual(item.price, self.man60.price)

    def test_imported_operators_have_no_location(self):
        conn = TreatwellConnection.objects.create(salon=Salon.objects.create(name="Nuovo", slug="nuovo-tw"))
        catalog.import_catalog(conn, CATALOG)
        self.assertEqual(
            set(mapping.local_for(conn.salon, mapping.STAFF, s["id"]).location_id for s in CATALOG["staff"]), {None}
        )


class ChosenLocationTests(TreatwellLocationTestBase):
    def test_treatwell_bookings_take_the_price_of_the_connected_location(self):
        """La manicure costa di più al Mare: la visita presa su Treatwell nasceva col prezzo
        del salone e al checkout la cassa proponeva quello, incassando meno."""
        from decimal import Decimal

        from apps.catalog.models import ServiceLocationOverride

        ServiceLocationOverride.objects.create(service=self.man60, location=self.mare, price=Decimal("45.00"))
        self.connect_to(self.mare)
        inbound.apply_changes(self.conn, [tw_appointment(9001, date=self.day)], [])
        item = Appointment.objects.get(treatwell_links__treatwell_id=9001).items.get()
        self.assertEqual(item.price, Decimal("45.00"))
        self.assertNotEqual(self.man60.price, Decimal("45.00"))

    def test_treatwell_bookings_land_in_the_connected_location(self):
        self.connect_to(self.mare)
        inbound.apply_changes(self.conn, [tw_appointment(9001, date=self.day)], [])
        self.assertEqual(Appointment.objects.get(treatwell_links__treatwell_id=9001).location, self.mare)

    def test_only_visits_of_the_connected_location_are_booked_there(self):
        self.connect_to(self.mare)
        self.assertEqual(self.queued(self.book_here(self.mare, 10)).kind, TreatwellOp.Kind.BOOK)
        # Né in coda né «ferme»: là non c'entrano.
        self.assertFalse(TreatwellOp.objects.filter(appointment=self.book_here(self.centro, 12)).exists())
        self.assertFalse(TreatwellOp.objects.filter(appointment=self.book_here(None, 14)).exists())

    def test_with_the_main_location_visits_without_location_count_too(self):
        self.connect_to(self.centro)
        self.assertEqual(self.queued(self.book_here(None, 10)).kind, TreatwellOp.Kind.BOOK)
        self.assertEqual(self.queued(self.book_here(self.centro, 12)).kind, TreatwellOp.Kind.BOOK)
        self.assertFalse(TreatwellOp.objects.filter(appointment=self.book_here(self.mare, 14)).exists())

    def test_a_visit_already_on_treatwell_stays_aligned_after_the_choice(self):
        # Scritta su Treatwell quando la sede non era scelta (andavano tutte).
        appt = self.book_here(self.mare, 10)
        [sent] = outbound.claim(self.salon.id)
        item = sent["items"][0]
        written = {**tw_appointment(7001, date=item["date"], time=item["time"], duration=item["duration_min"],
                                    staff=GIULIA_TW, service=MANICURE_TW), "order": 0}
        with self.captureOnCommitCallbacks(execute=True):
            outbound.apply_result(self.conn, {"op_id": sent["id"], "ok": True, "appointments": [written]})
        self.connect_to(self.centro)
        # Disdetta qui: là l'orario non deve restare occupato.
        with self.captureOnCommitCallbacks(execute=True):
            appt.status = Appointment.Status.CANCELLED
            appt.save()
        op = self.queued(appt)
        self.assertEqual((op.kind, op.payload["treatwell_ids"]), (TreatwellOp.Kind.CANCEL, [7001]))

    def test_imported_operators_work_in_the_connected_location(self):
        conn = TreatwellConnection.objects.create(salon=Salon.objects.create(name="Nuovo", slug="nuovo-tw"))
        sede = Location.objects.create(salon=conn.salon, name="Sede Treatwell")
        conn.location = sede
        conn.save(update_fields=["location"])
        catalog.import_catalog(conn, CATALOG)
        self.assertEqual(
            set(mapping.local_for(conn.salon, mapping.STAFF, s["id"]).location_id for s in CATALOG["staff"]), {sede.id}
        )

    def test_a_deleted_location_goes_back_to_the_main_one(self):
        self.connect_to(self.mare)
        self.mare.delete()
        self.conn.refresh_from_db()
        self.assertIsNone(self.conn.location_id)
        inbound.apply_changes(self.conn, [tw_appointment(9001, date=self.day)], [])
        self.assertEqual(Appointment.objects.get(treatwell_links__treatwell_id=9001).location, self.centro)


class LocationApiTests(TreatwellLocationTestBase):
    def setUp(self):
        super().setUp()
        self.owner = self.staff_auth(scopes=("integrations",), email="titolare@caccia22.it")

    def put(self, location_id, auth=None):
        return put_json(self.client, "/api/treatwell/location", {"location_id": location_id}, **(auth or self.owner))

    def test_the_status_says_the_location_and_the_owner_changes_it(self):
        self.assertIsNone(self.client.get("/api/treatwell/status", **self.owner).json()["location_id"])
        res = self.put(self.mare.id)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location_id"], self.mare.id)
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.location, self.mare)
        self.assertIsNone(self.put(None).json()["location_id"])
        self.conn.refresh_from_db()
        self.assertIsNone(self.conn.location_id)

    def test_a_location_of_another_salon_is_404(self):
        other = Location.objects.create(salon=Salon.objects.create(name="Altro", slug="altro-tw"), name="Fuori")
        self.assertEqual(self.put(other.id).status_code, 404)
        self.conn.refresh_from_db()
        self.assertIsNone(self.conn.location_id)

    def test_only_who_manages_integrations_chooses(self):
        desk = self.staff_auth(scopes=("agenda",), email="banco@caccia22.it")
        self.assertEqual(self.put(self.mare.id, desk).status_code, 403)

    def test_a_member_limited_to_some_locations_moves_it_only_among_hers(self):
        """La responsabile limitata al Centro portava Treatwell su Mare, che non vede: le
        prenotazioni Treatwell finivano in un'agenda non sua e il Centro non partiva più."""
        from apps.accounts.models import Membership

        manager = self.staff_auth(scopes=("integrations",), email="capo@caccia22.it")
        Membership.objects.get(user__email="capo@caccia22.it").locations.set([self.centro])
        self.assertEqual(self.put(self.mare.id, manager).status_code, 403)   # nessuna scelta (tutte) → Mare
        self.connect_to(self.centro)
        self.assertEqual(self.put(self.mare.id, manager).status_code, 403)   # dalla sua a una che non vede
        self.assertEqual(self.put(None, manager).status_code, 403)           # di nuovo «tutte»
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.location, self.centro)
        self.assertEqual(self.put(self.centro.id, manager).status_code, 200)  # la sua: niente da cambiare
        # chi vede tutte le sedi la sceglie come prima
        self.assertEqual(self.put(self.mare.id).status_code, 200)

    def test_without_the_plugin_there_is_nothing_to_choose(self):
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(bridge_key_hash=None)
        self.assertEqual(self.put(self.mare.id).status_code, 409)


class DeletingTheConnectedLocationTests(TreatwellLocationTestBase):
    """Eliminata la sede collegata, il collegamento tornava «per tutte le sedi» e le visite
    di ogni altra sede partivano verso la venue Treatwell: ora si sceglie prima un'altra sede."""

    def test_the_connected_location_is_not_deleted(self):
        from apps.accounts.models import Membership, User
        from common.testing import bearer

        owner = User.objects.create_user(email="titolare@tw.it", password="x" * 10)
        Membership.objects.create(user=owner, salon=self.salon, is_owner=True)
        auth = bearer(owner, self.salon)
        self.connect_to(self.mare)
        res = self.client.delete(f"/api/core/locations/{self.mare.id}", **auth)
        self.assertEqual(res.status_code, 400)
        self.assertIn("Treatwell", res.json()["detail"])
        self.assertTrue(Location.objects.filter(pk=self.mare.pk).exists())
        self.connect_to(self.centro)
        self.assertEqual(self.client.delete(f"/api/core/locations/{self.mare.id}", **auth).status_code, 200)
