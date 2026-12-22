"""Treatwell su più sedi: un collegamento per sede (rilievo #3).

Il titolare ha il Centro e il Mare, ognuno con la sua venue su Treatwell Pro. Il
collegamento era uno per salone: le prenotazioni prese su Treatwell per il Mare
non entravano mai in agenda e le visite del Mare non occupavano lo slot là, con
doppie prenotazioni fra Treatwell e la web app. Ora ogni sede ha il suo
collegamento (chiave del plugin, venue, abbinamento, coda, scritture); il primo
resta quello di sempre, con le sue righe come prima.
"""

from django.db import IntegrityError, transaction

from apps.agenda.models import Appointment
from apps.core.models import ExternalRef, Location, Salon
from apps.integrations.voice import hash_key
from apps.staff.models import Operator
from apps.treatwell import catalog, inbound, mapping, outbound, pairing
from apps.treatwell.models import TreatwellAppointment, TreatwellConnection, TreatwellOp
from common.testing import aware, post_json, put_json

from .base import GIULIA_TW, KEY, MANICURE_TW, TreatwellTestBase, tw_appointment

# Al Mare Treatwell ha la sua venue, e lì Giulia e la manicure hanno id loro.
MARE_KEY = "ytw_chiave-del-mare"
GIULIA_MARE_TW = 300001
MANICURE_MARE_TW = 400001


class LocationsTestBase(TreatwellTestBase):
    """Il salone di sempre, collegato a Treatwell senza sede scelta, con tre sedi."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.centro = Location.objects.create(salon=cls.salon, name="Centro", is_default=True)
        cls.mare = Location.objects.create(salon=cls.salon, name="Mare")
        cls.monte = Location.objects.create(salon=cls.salon, name="Monte")

    def book_here(self, location, hour=10, client=None):
        """Una visita presa qui (assistente vocale) nella sede `location`, con Giulia."""
        with self.captureOnCommitCallbacks(execute=True):
            appt = self.book(client or self.anna, self.giulia, aware(self.day, hour), [(self.man60, 60, 0)])
            appt.created_via = Appointment.CreatedVia.YOURANG
            appt.location = location
            appt.save()
        return appt

    def queued(self, appt):
        return list(TreatwellOp.objects.filter(appointment=appt, status__in=TreatwellOp.OPEN_STATUSES).order_by("id"))


class TwoLocationsTestBase(LocationsTestBase):
    """Il primo collegamento sul Centro, il secondo sul Mare, tutti e due con le scritture accese."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        TreatwellConnection.objects.filter(pk=cls.conn.pk).update(location=cls.centro, venue_id=27405)
        cls.sea = TreatwellConnection.objects.create(
            salon=cls.salon,
            location=cls.mare,
            ref_source="treatwell:mare",
            bridge_key_hash=hash_key(MARE_KEY),
            writes_enabled=True,
            venue_id=55555,
            catalog={
                "staff": [{"id": GIULIA_MARE_TW, "name": "Giulia"}],
                "services": [{"id": MANICURE_MARE_TW, "name": "Manicure"}],
            },
        )
        mapping.link(cls.salon, mapping.STAFF, GIULIA_MARE_TW, cls.giulia, source=cls.sea.ref_source)
        mapping.link(cls.salon, mapping.SERVICE, MANICURE_MARE_TW, cls.man60, source=cls.sea.ref_source)

    def setUp(self):
        super().setUp()
        self.sea.refresh_from_db()

    def deliver(self, conn, sent, tw_ids):
        """Il plugin di `conn` esegue l'operazione e risponde con gli appuntamenti scritti."""
        appointments = [
            {**tw_appointment(tw_id, date=item["date"], time=item["time"], duration=item["duration_min"],
                              staff=item["staff_id"], service=item["service_id"]), "order": item["order"]}
            for tw_id, item in zip(tw_ids, sent.get("items") or [])
        ]
        with self.captureOnCommitCallbacks(execute=True):
            return outbound.apply_result(conn, {"op_id": sent["id"], "ok": True, "appointments": appointments})


class ConstraintTests(LocationsTestBase):
    def create(self, **fields):
        with transaction.atomic():
            return TreatwellConnection.objects.create(salon=self.salon, **fields)

    def test_two_locations_two_connections(self):
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(location=self.centro)
        self.create(location=self.mare, ref_source="treatwell:mare")
        self.assertEqual(TreatwellConnection.objects.filter(salon=self.salon).count(), 2)

    def test_one_location_one_connection(self):
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(location=self.centro)
        with self.assertRaises(IntegrityError):
            self.create(location=self.centro, ref_source="treatwell:bis")

    def test_at_most_one_connection_for_all_locations(self):
        with self.assertRaises(IntegrityError):
            self.create(location=None, ref_source="treatwell:bis")

    def test_one_first_connection_per_salon(self):
        with self.assertRaises(IntegrityError):
            self.create(location=self.mare)  # ref_source di default: «treatwell», come il primo


class OneConnectionAsBeforeTests(LocationsTestBase):
    """Il salone che non collega altre sedi: le righe e le risposte di prima."""

    def setUp(self):
        super().setUp()
        self.owner = self.staff_auth(scopes=("integrations",), email="titolare@caccia22.it")

    def test_its_rows_are_written_as_before(self):
        inbound.apply_changes(self.conn, [tw_appointment(9001, date=self.day)], [])
        self.assertIsNone(TreatwellAppointment.objects.get(treatwell_id=9001).connection_id)
        appt = self.book_here(self.mare, 12)
        [op] = self.queued(appt)
        self.assertIsNone(op.connection_id)
        self.assertEqual(op.payload["items"][0]["staff_id"], GIULIA_TW)
        self.assertEqual(
            set(ExternalRef.objects.filter(salon=self.salon).values_list("source", flat=True)), {"treatwell"}
        )

    def test_the_status_keeps_its_fields_and_lists_the_only_connection(self):
        body = self.client.get("/api/treatwell/status", **self.owner).json()
        self.assertEqual((body["paired"], body["writes_enabled"], body["location_id"]), (True, True, None))
        self.assertEqual((body["connection_id"], body["primary"]), (self.conn.id, True))
        self.assertEqual([c["id"] for c in body["connections"]], [self.conn.id])

    def test_the_panel_without_connection_id_works_on_it(self):
        res = put_json(self.client, "/api/treatwell/settings", {"writes_enabled": False}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.conn.refresh_from_db()
        self.assertFalse(self.conn.writes_enabled)

    def test_the_plugin_sees_the_salon_name_even_with_a_location(self):
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(location=self.mare)
        self.conn.refresh_from_db()
        self.assertEqual(pairing.display_name(self.conn), self.salon.name)


class TwoLocationsTests(TwoLocationsTestBase):
    def test_a_booking_taken_on_the_sea_venue_lands_at_the_sea(self):
        report = inbound.apply_changes(
            self.sea, [tw_appointment(9101, date=self.day, staff=GIULIA_MARE_TW, service=MANICURE_MARE_TW)], []
        )
        self.assertEqual(report["created"], 1)
        link = TreatwellAppointment.objects.select_related("appointment").get(treatwell_id=9101)
        self.assertEqual((link.appointment.location, link.appointment.operator), (self.mare, self.giulia))
        self.assertEqual(link.appointment.items.get().service, self.man60)
        self.assertEqual(link.connection, self.sea)
        # Lo slot è occupato anche per l'app e per l'assistente: nessuna doppia prenotazione.
        self.assertFalse(self.queued(link.appointment))

    def test_the_ids_of_one_venue_mean_nothing_to_the_other(self):
        report = inbound.apply_changes(self.sea, [tw_appointment(9102, date=self.day, staff=GIULIA_TW)], [])
        self.assertEqual((report["created"], report["unmapped_staff"]), (0, [GIULIA_TW]))
        self.sea.refresh_from_db()
        self.conn.refresh_from_db()
        self.assertIn("non abbinate", self.sea.last_error)
        self.assertEqual(self.conn.last_error, "")

    def test_each_visit_goes_to_the_venue_of_its_location(self):
        [sea_op] = self.queued(self.book_here(self.mare, 10))
        self.assertEqual(sea_op.connection, self.sea)
        self.assertEqual(
            (sea_op.payload["items"][0]["staff_id"], sea_op.payload["items"][0]["service_id"]),
            (GIULIA_MARE_TW, MANICURE_MARE_TW),
        )
        [centre_op] = self.queued(self.book_here(self.centro, 12))
        self.assertIsNone(centre_op.connection_id)
        self.assertEqual(centre_op.payload["items"][0]["staff_id"], GIULIA_TW)
        # Senza sede è della principale, il Centro.
        [no_location_op] = self.queued(self.book_here(None, 14))
        self.assertIsNone(no_location_op.connection_id)
        # Monte non è collegata: lì niente.
        self.assertFalse(self.queued(self.book_here(self.monte, 16)))

    def test_each_plugin_claims_only_its_operations(self):
        sea_appt = self.book_here(self.mare, 10)
        centre_appt = self.book_here(self.centro, 12)
        self.assertEqual([o["appointment_id"] for o in outbound.claim(self.salon.id, conn=self.sea)], [sea_appt.id])
        self.assertEqual([o["appointment_id"] for o in outbound.claim(self.salon.id, conn=self.conn)], [centre_appt.id])

    def test_a_plugin_cannot_close_the_operations_of_another_venue(self):
        self.book_here(self.centro, 12)
        [sent] = outbound.claim(self.salon.id, conn=self.conn)
        self.assertIsNone(self.deliver(self.sea, sent, [7001]))
        self.assertEqual(TreatwellOp.objects.get(pk=sent["id"]).status, TreatwellOp.Status.SENT)
        self.assertFalse(TreatwellAppointment.objects.filter(treatwell_id=7001).exists())

    def test_the_written_visit_is_linked_to_its_venue_and_its_echo_is_not_a_second_visit(self):
        appt = self.book_here(self.mare, 10)
        [sent] = outbound.claim(self.salon.id, conn=self.sea)
        # L'eco dal canale in tempo reale della venue del Mare prima dell'esito.
        inbound.apply_changes(
            self.sea,
            [tw_appointment(7001, date=self.day, time="10:00", staff=GIULIA_MARE_TW, service=MANICURE_MARE_TW,
                            phone="+39 333 0000001", name="Anna R")],
            [],
        )
        self.assertEqual(Appointment.objects.filter(salon=self.salon).count(), 1)
        self.deliver(self.sea, sent, [7001])
        link = TreatwellAppointment.objects.get(treatwell_id=7001)
        self.assertEqual((link.appointment, link.connection), (appt, self.sea))
        self.assertFalse(self.queued(appt))

    def test_the_customer_id_of_one_venue_is_not_used_on_the_other(self):
        mapping.link(self.salon, mapping.CUSTOMER, 5001, self.anna)  # cliente della venue del Centro
        [sea_op] = self.queued(self.book_here(self.mare, 10))
        [centre_op] = self.queued(self.book_here(self.centro, 12))
        self.assertIsNone(sea_op.payload["customer"]["treatwell_id"])
        self.assertEqual(centre_op.payload["customer"]["treatwell_id"], 5001)

    def test_writes_are_switched_per_location(self):
        TreatwellConnection.objects.filter(pk=self.sea.pk).update(writes_enabled=False)
        self.assertFalse(self.queued(self.book_here(self.mare, 10)))
        self.assertTrue(self.queued(self.book_here(self.centro, 12)))

    def test_a_deleted_visit_is_cancelled_on_its_venue(self):
        appt = self.book_here(self.mare, 10)
        [sent] = outbound.claim(self.salon.id, conn=self.sea)
        self.deliver(self.sea, sent, [7001])
        with self.captureOnCommitCallbacks(execute=True):
            appt.delete()
        op = TreatwellOp.objects.get(kind=TreatwellOp.Kind.CANCEL)
        self.assertEqual((op.connection, op.payload), (self.sea, {"treatwell_ids": [7001]}))

    def test_cancelled_on_the_sea_venue_cancels_only_there(self):
        inbound.apply_changes(
            self.sea, [tw_appointment(9101, date=self.day, staff=GIULIA_MARE_TW, service=MANICURE_MARE_TW)], []
        )
        report = inbound.apply_changes(
            self.sea,
            [tw_appointment(9101, date=self.day, staff=GIULIA_MARE_TW, service=MANICURE_MARE_TW, state="canceled")],
            [],
        )
        self.assertEqual(report["cancelled"], 1)
        appt = Appointment.objects.get(treatwell_links__treatwell_id=9101)
        self.assertEqual(appt.status, Appointment.Status.CANCELLED)
        self.assertFalse(TreatwellOp.objects.filter(status__in=TreatwellOp.OPEN_STATUSES).exists())

    def test_the_import_of_the_second_location_reuses_the_list_of_the_salon(self):
        """Il listino è del salone: «Taglio» della venue del Mare è il Taglio che c'è già,
        e Marta (senza sede, lavora ovunque) è la stessa Marta."""
        services_before = self.salon_services()
        operators_before = Operator.objects.filter(salon=self.salon).count()
        counts = catalog.import_catalog(self.sea, {
            "staff": [{"id": 300002, "name": "Marta", "first_name": "Marta"}],
            "services": [{"id": 400002, "name": "Taglio", "category": "Capelli",
                          "staff": [{"staff_id": 300002, "duration_min": 30}]}],
        })
        self.assertEqual((counts["operators"], counts["services"]), (0, 0))
        self.assertEqual(self.salon_services(), services_before)
        self.assertEqual(Operator.objects.filter(salon=self.salon).count(), operators_before)
        src = self.sea.ref_source
        self.assertEqual(mapping.local_for(self.salon, mapping.STAFF, 300002, source=src), self.marta)
        self.assertEqual(mapping.local_for(self.salon, mapping.SERVICE, 400002, source=src), self.cut30)
        # L'abbinamento del Centro non cambia.
        self.assertIsNone(mapping.local_for(self.salon, mapping.STAFF, 300002))

    def test_an_operator_of_the_other_location_is_not_taken_by_name(self):
        sara_centro = self.operator("Sara", location=self.centro)
        catalog.import_catalog(self.sea, {"staff": [{"id": 300003, "name": "Sara", "first_name": "Sara"}], "services": []})
        sara_mare = mapping.local_for(self.salon, mapping.STAFF, 300003, source=self.sea.ref_source)
        self.assertNotEqual(sara_mare, sara_centro)
        self.assertEqual(sara_mare.location, self.mare)

    def salon_services(self):
        from apps.catalog.models import Service

        return Service.objects.filter(salon=self.salon).count()


class ConnectionsApiTests(LocationsTestBase):
    def setUp(self):
        super().setUp()
        self.owner = self.staff_auth(scopes=("integrations",), email="titolare@caccia22.it")

    def add(self, location, auth=None):
        return post_json(self.client, "/api/treatwell/connections", {"location_id": location.id}, **(auth or self.owner))

    def link_centre(self):
        res = put_json(self.client, "/api/treatwell/location", {"location_id": self.centro.id}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)

    def test_a_second_location_is_linked_only_after_choosing_the_location_of_the_first(self):
        res = self.add(self.mare)
        self.assertEqual(res.status_code, 400)
        self.assertIn("scegli prima la sua sede", res.json()["detail"])
        self.assertEqual(TreatwellConnection.objects.filter(salon=self.salon).count(), 1)
        self.link_centre()
        res = self.add(self.mare)
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        sea = TreatwellConnection.objects.get(pk=body["connection_id"])
        self.assertEqual((body["paired"], body["primary"], body["location_id"]), (False, False, self.mare.id))
        self.assertFalse(sea.writes_enabled)
        self.assertTrue(sea.ref_source.startswith("treatwell:"))
        self.assertEqual({c["id"] for c in body["connections"]}, {self.conn.id, sea.id})

    def test_a_location_already_linked_is_refused(self):
        self.link_centre()
        self.assertEqual(self.add(self.centro).status_code, 409)

    def test_with_one_location_there_is_nothing_to_add(self):
        Location.objects.filter(pk__in=[self.mare.pk, self.monte.pk]).delete()
        self.link_centre()
        self.assertEqual(self.add(self.centro).status_code, 400)

    def test_a_location_of_another_salon_is_404(self):
        self.link_centre()
        other = Location.objects.create(salon=Salon.objects.create(name="Altro", slug="altro-tw2"), name="Fuori")
        self.assertEqual(self.add(other).status_code, 404)

    def test_each_location_pairs_its_own_computer(self):
        self.link_centre()
        sea_id = self.add(self.mare).json()["connection_id"]
        res = self.client.post(f"/api/treatwell/pairing?connection_id={sea_id}", **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        res = post_json(self.client, "/api/treatwell/pair", {"code": res.json()["code"]})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["salon_name"], f"{self.salon.name} · Mare")
        self.assertEqual(pairing.authenticate(res.json()["key"]).pk, sea_id)
        # Il computer del Centro resta collegato com'era.
        self.assertEqual(pairing.authenticate(KEY).pk, self.conn.pk)
        status = self.client.get(f"/api/treatwell/status?connection_id={sea_id}", **self.owner).json()
        self.assertEqual((status["paired"], status["writes_enabled"]), (True, False))

    def test_without_connection_id_the_panel_works_on_the_first(self):
        self.link_centre()
        sea_id = self.add(self.mare).json()["connection_id"]
        self.assertEqual(self.client.get("/api/treatwell/status", **self.owner).json()["connection_id"], self.conn.id)
        put_json(self.client, "/api/treatwell/settings", {"writes_enabled": False}, **self.owner)
        self.conn.refresh_from_db()
        self.assertFalse(self.conn.writes_enabled)
        self.assertEqual(TreatwellConnection.objects.get(pk=sea_id).location, self.mare)

    def test_a_connection_of_another_salon_is_404(self):
        other = TreatwellConnection.objects.create(salon=Salon.objects.create(name="Altro", slug="altro-tw3"))
        self.assertEqual(self.client.get(f"/api/treatwell/status?connection_id={other.id}", **self.owner).status_code, 404)
        res = put_json(self.client, f"/api/treatwell/settings?connection_id={other.id}", {"writes_enabled": True}, **self.owner)
        self.assertEqual(res.status_code, 404)

    def test_every_connection_keeps_its_own_location(self):
        self.link_centre()
        sea_id = self.add(self.mare).json()["connection_id"]
        TreatwellConnection.objects.filter(pk=sea_id).update(bridge_key_hash=hash_key(MARE_KEY))
        url = f"/api/treatwell/location?connection_id={sea_id}"
        self.assertEqual(put_json(self.client, url, {"location_id": None}, **self.owner).status_code, 400)
        self.assertEqual(put_json(self.client, url, {"location_id": self.centro.id}, **self.owner).status_code, 409)
        # Nemmeno il primo torna a «tutte le sedi».
        self.assertEqual(put_json(self.client, "/api/treatwell/location", {"location_id": None}, **self.owner).status_code, 400)
        res = put_json(self.client, url, {"location_id": self.monte.id}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location_id"], self.monte.id)

    def test_a_member_of_one_location_sees_only_its_connection(self):
        from apps.accounts.models import Membership

        self.link_centre()
        sea_id = self.add(self.mare).json()["connection_id"]
        centre_op = TreatwellOp.objects.create(salon=self.salon, kind="book", status="failed")
        manager = self.staff_auth(scopes=("integrations",), email="mare@caccia22.it")
        Membership.objects.get(user__email="mare@caccia22.it").locations.set([self.mare])
        body = self.client.get("/api/treatwell/status", **manager).json()
        self.assertEqual(body["connection_id"], sea_id)
        self.assertEqual([c["id"] for c in body["connections"]], [sea_id])
        self.assertEqual(self.client.get(f"/api/treatwell/status?connection_id={self.conn.id}", **manager).status_code, 404)
        res = put_json(self.client, f"/api/treatwell/settings?connection_id={self.conn.id}", {"writes_enabled": False}, **manager)
        self.assertEqual(res.status_code, 404)
        self.assertEqual(self.client.post(f"/api/treatwell/ops/{centre_op.id}/retry", **manager).status_code, 404)
        self.assertEqual(self.client.delete(f"/api/treatwell/connections/{self.conn.id}", **manager).status_code, 404)
        self.assertEqual(self.add(self.monte, manager).status_code, 403)
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.writes_enabled)

    def test_the_second_connection_is_removed_with_its_mapping_and_its_queue(self):
        self.link_centre()
        sea_id = self.add(self.mare).json()["connection_id"]
        sea = TreatwellConnection.objects.get(pk=sea_id)
        mapping.link(self.salon, mapping.STAFF, GIULIA_MARE_TW, self.giulia, source=sea.ref_source)
        TreatwellOp.objects.create(salon=self.salon, connection=sea, kind="book")
        self.assertEqual(self.client.delete(f"/api/treatwell/connections/{self.conn.id}", **self.owner).status_code, 400)
        res = self.client.delete(f"/api/treatwell/connections/{sea_id}", **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(TreatwellConnection.objects.filter(pk=sea_id).exists())
        self.assertFalse(ExternalRef.objects.filter(source=sea.ref_source).exists())
        self.assertFalse(TreatwellOp.objects.filter(connection_id=sea_id).exists())
        # Quello del Centro resta com'era.
        self.assertEqual(mapping.local_for(self.salon, mapping.STAFF, GIULIA_TW), self.giulia)
        self.assertEqual(mapping.local_for(self.salon, mapping.SERVICE, MANICURE_TW), self.man60)

    def test_a_location_linked_by_the_second_connection_is_not_deleted(self):
        from apps.accounts.models import Membership, User
        from common.testing import bearer

        owner = User.objects.create_user(email="titolare@tw.it", password="x" * 10)
        Membership.objects.create(user=owner, salon=self.salon, is_owner=True)
        auth = bearer(owner, self.salon)
        self.link_centre()
        sea_id = self.add(self.mare).json()["connection_id"]
        res = self.client.delete(f"/api/core/locations/{self.mare.id}", **auth)
        self.assertEqual(res.status_code, 400)
        self.assertIn("Treatwell", res.json()["detail"])
        self.client.delete(f"/api/treatwell/connections/{sea_id}", **self.owner)
        self.assertEqual(self.client.delete(f"/api/core/locations/{self.mare.id}", **auth).status_code, 200)

    def test_the_refusal_to_delete_a_linked_location_says_what_to_do(self):
        """Il motivo del rifiuto porta a una strada che esiste, per il primo collegamento e per gli altri.

        Diceva sempre «scegli prima un'altra sede per Treatwell (Impostazioni →
        Treatwell)»: con il Centro e il Mare collegati, per eliminare il Mare
        un'altra sede libera non c'era (409) e la voce in Impostazioni si chiama
        «Collegamento agenda esterna». Il collegamento del Mare si toglie.
        """
        from apps.core.services import location_delete_blocker

        self.link_centre()
        self.add(self.mare)
        sea = location_delete_blocker(self.mare)
        self.assertIn("Treatwell", sea)
        self.assertIn("toglilo prima", sea)
        self.assertIn("Collegamento agenda esterna → Sedi collegate", sea)
        centre = location_delete_blocker(self.centro)
        self.assertIn("scegli prima un'altra sede per il collegamento", centre)
        self.assertIn("Impostazioni → Collegamento agenda esterna", centre)
        # Anche dall'admin, con le sedi eliminate insieme.
        self.assertIn("toglilo prima", location_delete_blocker(self.mare, deleting=[self.mare.id, self.monte.id]))

    def test_the_venue_of_one_location_is_not_linked_to_another(self):
        self.link_centre()
        sea = TreatwellConnection.objects.get(pk=self.add(self.mare).json()["connection_id"])
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(venue_id=27405)
        problem = pairing.check_venue(sea, 27405)
        self.assertIn("un'altra sede del portale (Centro)", problem)


class NoVisibleConnectionTests(TwoLocationsTestBase):
    def test_a_member_of_a_location_without_connection_sees_none(self):
        """Chi lavora solo a Monte (non collegata) non vede lo stato del Centro, nemmeno senza `connection_id`."""
        from apps.accounts.models import Membership

        manager = self.staff_auth(scopes=("integrations",), email="monte@caccia22.it")
        Membership.objects.get(user__email="monte@caccia22.it").locations.set([self.monte])
        body = self.client.get("/api/treatwell/status", **manager).json()
        self.assertEqual((body["paired"], body["connection_id"], body["connections"]), (False, None, []))
        self.assertEqual(self.client.post("/api/treatwell/pairing", **manager).status_code, 403)
        self.assertEqual(self.client.get("/api/treatwell/ops", **manager).json(), [])


class LimitedMemberWritesTests(LocationsTestBase):
    """Profili sede sulle scritture dei collegamenti: la regola unica `within_my_locations`.

    Solo la scelta della sede (PUT /location) guardava le sedi di chi chiama. La
    responsabile del Mare, col collegamento di sempre su «tutte le sedi», ne
    spegneva le scritture, lo scollegava, ne generava un codice per collegare il
    suo computer, ne cambiava l'abbinamento o ne chiedeva l'import: la
    sincronizzazione del Centro cambiava con lei. Ora un collegamento si tocca
    solo se la sua sede è fra quelle di chi chiama; quello per tutte le sedi
    solo da chi le vede tutte. Le letture restano come sono.
    """

    def setUp(self):
        from apps.accounts.models import Membership

        super().setUp()
        self.manager = self.staff_auth(scopes=("integrations",), email="mare@caccia22.it")
        Membership.objects.get(user__email="mare@caccia22.it").locations.set([self.mare])
        self.failed_op = TreatwellOp.objects.create(salon=self.salon, kind="book", status="failed")

    def writes(self, auth, connection_id=None):
        """Ogni scrittura del pannello sul collegamento (senza `connection_id`: quello di default)."""
        q = f"?connection_id={connection_id}" if connection_id else ""
        return {
            # Prima di spegnere le scritture: da spente non si ritenta niente (409).
            "retry": self.client.post(f"/api/treatwell/ops/{self.failed_op.id}/retry", **auth),
            "settings": put_json(self.client, f"/api/treatwell/settings{q}", {"writes_enabled": False}, **auth),
            "mapping": put_json(
                self.client, f"/api/treatwell/mapping{q}",
                {"staff": [{"treatwell_id": GIULIA_TW, "operator_id": self.marta.id}], "services": []}, **auth,
            ),
            "request": post_json(self.client, f"/api/treatwell/request{q}", {"what": "import"}, **auth),
            "pairing": self.client.post(f"/api/treatwell/pairing{q}", **auth),
            "disconnect": self.client.delete(f"/api/treatwell/connection{q}", **auth),
        }

    def test_the_connection_for_all_locations_is_touched_only_by_who_sees_them_all(self):
        for what, res in self.writes(self.manager).items():
            self.assertEqual(res.status_code, 403, what)
            self.assertIn("sedi a cui non hai accesso", res.json()["detail"], what)
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.paired)
        self.assertTrue(self.conn.writes_enabled)
        self.assertEqual(self.conn.pairing_code_hash, "")
        self.assertEqual(self.conn.pending_requests or [], [])
        self.assertEqual(mapping.local_for(self.salon, mapping.STAFF, GIULIA_TW), self.giulia)
        self.assertEqual(TreatwellOp.objects.get(pk=self.failed_op.pk).status, "failed")
        # le letture restano come sono
        self.assertEqual(self.client.get("/api/treatwell/status", **self.manager).json()["connection_id"], self.conn.id)
        self.assertEqual(self.client.get("/api/treatwell/mapping", **self.manager).status_code, 200)
        self.assertEqual(self.client.get("/api/treatwell/ops", **self.manager).status_code, 200)

    def test_without_any_connection_a_limited_member_does_not_create_the_one_for_all_locations(self):
        TreatwellConnection.objects.filter(salon=self.salon).delete()
        res = self.client.post("/api/treatwell/pairing", **self.manager)
        self.assertEqual(res.status_code, 403)
        self.assertFalse(TreatwellConnection.objects.filter(salon=self.salon).exists())

    def test_the_connection_of_her_location_she_manages(self):
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(location=self.mare)
        for what, res in self.writes(self.manager).items():
            self.assertEqual(res.status_code, 200, (what, res.content))
        self.conn.refresh_from_db()
        self.assertFalse(self.conn.paired)
        self.assertEqual(self.conn.pending_requests, [])  # scollegato: l'import chiesto non parte al prossimo collegamento
        self.assertEqual(mapping.local_for(self.salon, mapping.STAFF, GIULIA_TW), self.marta)

    def test_the_connection_of_another_location_stays_out_of_reach(self):
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(location=self.centro)
        for what, res in self.writes(self.manager, self.conn.id).items():
            self.assertEqual(res.status_code, 404, what)
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.paired)
        self.assertTrue(self.conn.writes_enabled)

    def test_a_second_connection_for_another_location_she_does_not_remove(self):
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(location=self.mare)
        centre = TreatwellConnection.objects.create(salon=self.salon, location=self.centro, ref_source="treatwell:centro")
        self.assertEqual(self.client.delete(f"/api/treatwell/connections/{centre.id}", **self.manager).status_code, 404)
        self.assertTrue(TreatwellConnection.objects.filter(pk=centre.pk).exists())
        self.assertEqual(post_json(self.client, "/api/treatwell/connections", {"location_id": self.monte.id},
                                   **self.manager).status_code, 403)

    def test_without_location_profiles_it_is_as_before(self):
        """Chi non ha sedi assegnate (tutti i saloni di oggi) tocca anche il collegamento per tutte le sedi."""
        member = self.staff_auth(scopes=("integrations",), email="tutte@caccia22.it")
        for what, res in self.writes(member).items():
            self.assertEqual(res.status_code, 200, (what, res.content))
        self.conn.refresh_from_db()
        self.assertFalse(self.conn.paired)
        self.assertIsNone(self.conn.location_id)
        self.assertEqual(self.conn.pending_requests, [])
        self.assertEqual(mapping.local_for(self.salon, mapping.STAFF, GIULIA_TW), self.marta)
        res = put_json(self.client, "/api/treatwell/location", {"location_id": self.mare.id}, **member)
        self.assertEqual(res.status_code, 409)  # scollegato qui sopra: niente da scegliere, come prima
