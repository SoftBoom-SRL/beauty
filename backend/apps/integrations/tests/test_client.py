"""Il client dell'external API di Yourang (client.py) con httpx finto, senza _request mockato."""

from datetime import timedelta
from unittest.mock import Mock, patch

import httpx
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.core.models import Salon
from apps.integrations import crypto, sync
from apps.integrations.client import TokenError, YourangClient
from apps.integrations.models import YourangConnection
from common.testing import postgres_row_locks

from .base import TEST_KEY

REFRESH = "apps.integrations.client._refresh"


@override_settings(YOURANG_ISSUER_URL="https://api.example", ENCRYPTION_KEY=TEST_KEY)
class ClientRequestTests(TestCase):
    """_request è mockato in tutti gli altri test: qui gira per davvero (con
    httpx finto) perché URL e header di autorizzazione non sono mai stati
    verificati da nessuno."""

    def setUp(self):
        from apps.core.models import Salon
        from apps.integrations.models import YourangConnection

        self.salon = Salon.objects.create(name="Salone HTTP", slug="salone-http")
        self.conn = YourangConnection.objects.create(
            salon=self.salon,
            yourang_org_id="org-http",
            access_token_enc=crypto.encrypt("tok-abc"),
            refresh_token_enc=crypto.encrypt("ref-abc"),
            expires_at=timezone.now() + timedelta(hours=1),
        )

    def _response(self, data):
        resp = Mock()
        resp.json.return_value = {"ok": True, "data": data}
        return resp

    def test_url_and_headers(self):
        from apps.integrations.client import YourangClient

        with patch("apps.integrations.client.httpx.request",
                   return_value=self._response([{"id": "c-1"}])) as req:
            out = YourangClient(self.conn).list_contacts(limit=50, offset=100)

        method, url = req.call_args.args
        self.assertEqual(method, "GET")
        self.assertEqual(
            url, "https://api.example/api/external/v1/contacts?limit=50&offset=100"
        )
        headers = req.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Bearer tok-abc")
        # Il flusso diretto parla per UN salone col token di quel salone: nessun
        # selettore di organizzazione da mandare (era un header del proxy).
        self.assertNotIn("X-Yourang-Org", headers)
        self.assertEqual(out, [{"id": "c-1"}])

    def test_remote_ids_are_percent_encoded(self):
        """httpx normalizza i dot-segment: un id ostile cambierebbe rotta alla
        chiamata (.../events/1/../../contacts diventa .../contacts)."""
        from apps.integrations.client import YourangClient

        with patch("apps.integrations.client.httpx.request",
                   return_value=self._response({})) as req:
            YourangClient(self.conn).get_event("1/../../contacts")
        self.assertEqual(
            req.call_args.args[1],
            "https://api.example/api/external/v1/events/1%2F..%2F..%2Fcontacts",
        )

        with patch("apps.integrations.client.httpx.request",
                   return_value=self._response({})) as req:
            YourangClient(self.conn).upsert_catalogue_item("a/../b", {"name": "x"})
        self.assertEqual(
            req.call_args.args[1],
            "https://api.example/api/external/v1/catalogues/items/a%2F..%2Fb",
        )

    def test_connection_without_tokens_never_calls_the_api(self):
        """Senza refresh token non c'è modo di autenticarsi: deve alzare prima
        di uscire in rete, non mandare una richiesta senza credenziali."""
        from apps.core.models import Salon
        from apps.integrations.client import YourangClient
        from apps.integrations.models import YourangConnection

        orphan = YourangConnection.objects.create(
            salon=Salon.objects.create(name="Orfano", slug="orfano"), yourang_org_id=""
        )
        with patch("apps.integrations.client.httpx.request") as req:
            with self.assertRaises(RuntimeError):
                YourangClient(orphan).list_contacts()
        req.assert_not_called()


def _token(access, refresh, expires_in=3600) -> dict:
    return {"access_token": access, "refresh_token": refresh, "expires_in": expires_in}


def _refused(status, body) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://api.example/oauth/token")
    return httpx.HTTPStatusError(str(status), request=request, response=httpx.Response(status, request=request, json=body))


@override_settings(YOURANG_ISSUER_URL="https://api.example", ENCRYPTION_KEY=TEST_KEY)
class TokenRenewalTests(TestCase):
    """05-05 della revisione del 22/12/2026: un rinnovo alla volta, dal refresh token di adesso.

    Sync oraria e automazioni partono allo stesso minuto con la loro copia
    della connessione. Se Yourang cambia il refresh token a ogni rinnovo, chi
    presenta quello già usato riceve «invalid_grant».
    """

    def setUp(self):
        self.salon = Salon.objects.create(name="Salone token", slug="salone-token")
        self.conn = YourangConnection.objects.create(
            salon=self.salon,
            yourang_org_id="org-token",
            access_token_enc=crypto.encrypt("tok-1"),
            refresh_token_enc=crypto.encrypt("ref-1"),
            expires_at=timezone.now() - timedelta(minutes=1),
        )

    def copy(self):
        return YourangConnection.objects.get(pk=self.conn.pk)

    def bearer_of(self, conn) -> str:
        """Il token che parte davvero con una richiesta fatta da questa copia."""
        with patch("apps.integrations.client.httpx.request") as req:
            req.return_value.json.return_value = {"data": []}
            YourangClient(conn).list_contacts()
        return req.call_args.kwargs["headers"]["Authorization"]

    def test_the_second_process_uses_the_token_the_first_has_renewed(self):
        cron, automations = self.copy(), self.copy()
        with patch(REFRESH, return_value=_token("tok-2", "ref-2")) as refresh, postgres_row_locks():
            self.assertEqual(self.bearer_of(cron), "Bearer tok-2")
            self.assertEqual(self.bearer_of(automations), "Bearer tok-2")
        refresh.assert_called_once_with("ref-1")
        self.assertEqual(crypto.decrypt(self.copy().refresh_token_enc), "ref-2")

    def test_an_old_copy_renews_from_the_refresh_token_of_now(self):
        stale = self.copy()
        with patch(REFRESH, return_value=_token("tok-2", "ref-2", expires_in=0)):
            self.bearer_of(self.copy())  # rinnovato, e di nuovo scaduto
        with patch(REFRESH, return_value=_token("tok-3", "ref-3")) as refresh:
            self.assertEqual(self.bearer_of(stale), "Bearer tok-3")
        refresh.assert_called_once_with("ref-2")

    def test_the_reason_says_whether_trying_again_is_enough(self):
        for error, reconnect in (
            (_refused(400, {"error": "invalid_grant"}), True),
            (_refused(503, {"error": "temporarily_unavailable"}), False),
            (httpx.ConnectTimeout("troppo lento"), False),
        ):
            with self.subTest(error=str(error)), patch(REFRESH, side_effect=error):
                with patch("apps.integrations.client.httpx.request") as req:
                    with self.assertRaises(TokenError) as caught:
                        YourangClient(self.copy()).list_contacts()
                self.assertEqual(caught.exception.reconnect, reconnect)
                req.assert_not_called()
        self.assertEqual(crypto.decrypt(self.copy().refresh_token_enc), "ref-1")

    def test_a_copy_of_the_old_link_does_not_touch_the_new_one(self):
        """Ricollegato a un'altra org durante una sync lunga: i token nuovi non sono i suoi."""
        stale = self.copy()
        YourangConnection.objects.filter(pk=self.conn.pk).update(yourang_org_id="org-nuova")
        with patch(REFRESH) as refresh, self.assertRaises(TokenError):
            YourangClient(stale).list_contacts()
        refresh.assert_not_called()
        self.assertEqual(crypto.decrypt(self.copy().refresh_token_enc), "ref-1")

    def test_a_failed_first_sync_does_not_undo_the_renewal(self):
        """Il catalogo si crea dentro una transazione: il suo errore non deve portare via il token nuovo."""
        with (
            patch(REFRESH, return_value=_token("tok-2", "ref-2")),
            patch.object(YourangClient, "create_catalogue", side_effect=RuntimeError("boom")) as create,
            self.assertRaises(RuntimeError),
        ):
            sync.sync_services(self.copy())
        create.assert_called_once()
        self.assertEqual(crypto.decrypt(self.copy().refresh_token_enc), "ref-2")
