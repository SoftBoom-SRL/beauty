"""Pannello «Collegamento Treatwell» e collegamento del plugin con il codice."""

import datetime as dt

from django.test import SimpleTestCase
from django.utils import timezone

from apps.treatwell import mapping, pairing
from apps.treatwell.models import TreatwellConnection, TreatwellOp
from common.testing import post_json, put_json

from .base import GIULIA_TW, MANICURE_TW, TreatwellTestBase


class PairingTests(TreatwellTestBase):
    def setUp(self):
        super().setUp()
        self.owner = self.staff_auth(scopes=("integrations",), email="titolare@caccia22.it")

    def code(self):
        res = self.client.post("/api/treatwell/pairing", **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["code"]

    def pair(self, code):
        return post_json(self.client, "/api/treatwell/pair", {"code": code})

    def test_the_code_gives_the_plugin_its_key_once(self):
        code = self.code()
        res = self.pair(code)
        self.assertEqual(res.status_code, 200, res.content)
        key = res.json()["key"]
        self.assertTrue(key.startswith("ytw_"))
        self.assertEqual(res.json()["ws_url"], "ws://testserver/ws/treatwell")
        self.assertEqual(pairing.authenticate(key).salon, self.salon)
        self.assertEqual(self.pair(code).status_code, 400)

    def test_a_new_pairing_replaces_the_old_key(self):
        first = self.pair(self.code()).json()["key"]
        second = self.pair(self.code()).json()["key"]
        self.assertIsNone(pairing.authenticate(first))
        self.assertIsNotNone(pairing.authenticate(second))

    def test_an_expired_code_does_not_work(self):
        code = self.code()
        TreatwellConnection.objects.filter(salon=self.salon).update(pairing_expires_at=timezone.now() - dt.timedelta(seconds=1))
        self.assertEqual(self.pair(code).status_code, 400)

    def test_without_the_integrations_permission_no_code(self):
        desk = self.staff_auth(scopes=("agenda",))
        self.assertEqual(self.client.post("/api/treatwell/pairing", **desk).status_code, 403)

    def test_disconnect_revokes_the_key_and_turns_writes_off(self):
        key = self.pair(self.code()).json()["key"]
        res = self.client.delete("/api/treatwell/connection", **self.owner)
        self.assertEqual(res.json()["paired"], False)
        self.assertIsNone(pairing.authenticate(key))
        self.assertFalse(TreatwellConnection.objects.get(salon=self.salon).writes_enabled)


class PanelTests(TreatwellTestBase):
    def setUp(self):
        super().setUp()
        self.owner = self.staff_auth(scopes=("integrations",), email="titolare@caccia22.it")

    def test_status_shows_plugin_and_queue(self):
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(online=True, last_seen_at=timezone.now(), treatwell_logged_in=True)
        TreatwellOp.objects.create(salon=self.salon, kind="book", status="blocked", last_error="x")
        body = self.client.get("/api/treatwell/status", **self.owner).json()
        self.assertEqual((body["paired"], body["online"], body["treatwell_logged_in"]), (True, True, True))
        self.assertEqual(body["ops"], {"pending": 0, "blocked": 1, "failed": 0})

    def test_a_silent_plugin_is_shown_offline(self):
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(online=True, last_seen_at=timezone.now() - dt.timedelta(minutes=10))
        self.assertFalse(self.client.get("/api/treatwell/status", **self.owner).json()["online"])

    def test_writes_switch(self):
        res = put_json(self.client, "/api/treatwell/settings", {"writes_enabled": False}, **self.owner)
        self.assertFalse(res.json()["writes_enabled"])

    def test_mapping_lists_both_sides_and_saves_by_hand(self):
        body = self.client.get("/api/treatwell/mapping", **self.owner).json()
        self.assertEqual({r["treatwell_id"]: r["operator_id"] for r in body["staff"]}[GIULIA_TW], self.giulia.id)
        res = put_json(
            self.client, "/api/treatwell/mapping",
            {"staff": [{"treatwell_id": GIULIA_TW, "operator_id": self.marta.id}], "services": [{"treatwell_id": MANICURE_TW, "service_id": None}]},
            **self.owner,
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(mapping.local_for(self.salon, mapping.STAFF, GIULIA_TW), self.marta)
        self.assertIsNone(mapping.local_for(self.salon, mapping.SERVICE, MANICURE_TW))

    def test_requests_reach_the_plugin_queue(self):
        res = post_json(self.client, "/api/treatwell/request", {"what": "import"}, **self.owner)
        self.assertEqual(res.status_code, 200)
        self.assertEqual([ask["what"] for ask in TreatwellConnection.objects.get(pk=self.conn.pk).pending_requests], ["import"])
        self.assertEqual(post_json(self.client, "/api/treatwell/request", {"what": "rm -rf"}, **self.owner).status_code, 400)


class MultiSalonPairingTests(TreatwellTestBase):
    def test_two_salons_never_get_the_same_active_code(self):
        from unittest import mock

        from apps.core.models import Salon, SalonSettings

        other = Salon.objects.create(name="Altro", slug="altro-salone")
        SalonSettings.objects.create(salon=other)
        # Il primo numero estratto per il secondo salone è già in uso: ne serve un altro.
        with mock.patch("apps.treatwell.pairing.secrets.randbelow", side_effect=[123456, 123456, 654321]) as draw:
            first = pairing.new_code(self.salon, None)["code"]
            second = pairing.new_code(other, None)["code"]
        self.assertEqual((first, second), ("123456", "654321"))
        self.assertEqual(draw.call_count, 3)
        conn, _ = pairing.redeem(second)
        self.assertEqual(conn.salon, other)

    def test_the_treatwell_venue_is_pinned_at_first_connection(self):
        self.assertEqual(pairing.check_venue(self.conn, 27405), "")
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.venue_id, 27405)
        self.assertIn("altro salone", pairing.check_venue(self.conn, 99999))


class OpenApiNamesTests(SimpleTestCase):
    """Rilievo #43: OpenAPI tiene uno schema per nome di classe, e il `LocationIn` di
    Treatwell aveva il nome di quello delle sedi. In /api/docs `POST` e `PUT
    /api/core/locations` risultavano accettare il solo `location_id`. Il JSON non cambia."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from config.api import api

        cls.schema = api.get_openapi_schema()

    def body_fields(self, path, method):
        ref = self.schema["paths"][path][method]["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        return set(self.schema["components"]["schemas"][ref.rsplit("/", 1)[-1]]["properties"])

    def test_the_locations_and_the_treatwell_location_have_their_own_bodies(self):
        self.assertIn("name", self.body_fields("/api/core/locations", "post"))
        self.assertIn("name", self.body_fields("/api/core/locations/{location_id}", "put"))
        self.assertEqual(self.body_fields("/api/treatwell/location", "put"), {"location_id"})
