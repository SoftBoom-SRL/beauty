"""Client HTTP verso Yourang: flusso OAuth (PKCE) + chiamate all'external API.

Yourang è già in piedi (Authorization Server OIDC + external API /api/external/v1).
Qui: PKCE/authorize URL, scambio/refresh token, e i wrapper delle rotte che ci
servono per il sync (contatti, cataloghi, eventi, registrazione webhook).
"""

import base64
import datetime as dt
import hashlib
import secrets
from urllib.parse import quote, urlencode

import httpx
import jwt
from django.conf import settings
from django.db import transaction

from . import crypto
from .models import YourangConnection

TIMEOUT = 20.0
REFRESH_MARGIN = dt.timedelta(seconds=60)

# Scope OAuth richiesti (hardcoded come in food/real_estate auth.ts).
# `contacts:write` autorizza anche le scritture sul catalogo (qualsiasi scope
# :write rende il token READ_WRITE lato Yourang; non esiste `catalogues:write`).
# OAUTH_ e non SCOPES: SCOPES nel progetto sono i permessi dello staff
# (common.permissions), un'altra cosa. `agents:*` serve all'assistente vocale
# (voice.install): strumenti esterni sull'org e prenotazione interna spenta. Le
# connessioni nate prima non li hanno: il cassetto chiede di ricollegare.
OAUTH_SCOPES = (
    "openid profile email offline_access contacts:read contacts:write events:read"
    " agents:read agents:write"
)
# I modelli WhatsApp delle automazioni (lettura dei modelli, invio): chiesti
# solo con YOURANG_WHATSAPP_SCOPES acceso, vedi settings.
WHATSAPP_SCOPES = "whatsapp:read whatsapp:write"


def oauth_scopes() -> str:
    if settings.YOURANG_WHATSAPP_SCOPES:
        return f"{OAUTH_SCOPES} {WHATSAPP_SCOPES}"
    return OAUTH_SCOPES


def _issuer() -> str:
    return settings.YOURANG_ISSUER_URL.rstrip("/")


def _api_base() -> str:
    return f"{_issuer()}/api/external/v1"


def redirect_uri() -> str:
    return f"{settings.FRONTEND_ORIGIN.rstrip('/')}/oauth-popup/done"


# OIDC discovery: gli endpoint authorize/token vanno letti dal documento, NON
# assunti (l'authorization_endpoint di Yourang sta sul frontend, non sull'issuer).
_discovery_cache: dict[str, dict] = {}


def _discovery() -> dict:
    issuer = _issuer()
    if issuer not in _discovery_cache:
        resp = httpx.get(f"{issuer}/.well-known/openid-configuration", timeout=TIMEOUT)
        resp.raise_for_status()
        _discovery_cache[issuer] = resp.json()
    return _discovery_cache[issuer]


# ---- PKCE + authorize URL --------------------------------------------------


def make_pkce() -> tuple[str, str]:
    """Ritorna (code_verifier, code_challenge) — challenge = base64url(sha256(verifier))."""
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


def build_authorize_url(state: str, code_challenge: str, nonce: str) -> str:
    params = {
        "response_type": "code",
        "client_id": settings.YOURANG_CLIENT_ID,
        "redirect_uri": redirect_uri(),
        "scope": oauth_scopes(),
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{_discovery()['authorization_endpoint']}?{urlencode(params)}"


# ---- Token endpoint --------------------------------------------------------


def _token_request(data: dict) -> dict:
    data = {
        **data,
        "client_id": settings.YOURANG_CLIENT_ID,
        "client_secret": settings.YOURANG_CLIENT_SECRET,
    }
    resp = httpx.post(_discovery()["token_endpoint"], data=data, timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def exchange_code(code: str, code_verifier: str) -> dict:
    return _token_request(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri(),
            "code_verifier": code_verifier,
        }
    )


def _refresh(refresh_token: str) -> dict:
    return _token_request(
        {"grant_type": "refresh_token", "refresh_token": refresh_token}
    )


def claims_from_token(token: str | None) -> dict:
    """Decodifica i claim di un JWT SENZA verificarne la firma (token appena
    ottenuto dal token endpoint via TLS = canale fidato). Usato per `org`
    dall'access token e per sub/email/name dall'id_token OIDC."""
    if not token:
        return {}
    try:
        return jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError:
        return {}


def org_id_from_access_token(access_token: str) -> str:
    """Legge il claim `org` senza verificare la firma (token appena ottenuto via TLS)."""
    return str(claims_from_token(access_token).get("org") or "")


def store_tokens(conn: YourangConnection, token_resp: dict) -> None:
    """Persiste (cifrati) i token di una risposta del token endpoint."""
    conn.access_token_enc = crypto.encrypt(token_resp["access_token"])
    if token_resp.get("refresh_token"):  # rotation: aggiorna solo se presente
        conn.refresh_token_enc = crypto.encrypt(token_resp["refresh_token"])
    expires_in = int(token_resp.get("expires_in", 3600))
    conn.expires_at = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=expires_in)
    if token_resp.get("scope"):
        conn.scope = token_resp["scope"]


# ---- Client autenticato ----------------------------------------------------


class TokenError(RuntimeError):
    """Manca un token valido e non si è potuto rinnovare: la richiesta non è mai partita.

    `reconnect`: non basta riprovare, il titolare deve ricollegare Yourang.
    """

    def __init__(self, message: str, *, reconnect: bool = False):
        super().__init__(message)
        self.reconnect = reconnect


_TOKEN_FIELDS = ["access_token_enc", "refresh_token_enc", "expires_at", "scope"]


def _expired(conn: YourangConnection) -> bool:
    return (
        conn.expires_at is None
        or dt.datetime.now(dt.timezone.utc) >= conn.expires_at - REFRESH_MARGIN
    )


def _renewed(refresh_token: str) -> dict:
    """La risposta del servizio dei token, o un `TokenError` che dice se riprovare serve."""
    try:
        return _refresh(refresh_token)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        # 400 e 401 sono la risposta OAuth a un refresh token che non vale più.
        if status in (400, 401):
            raise TokenError("Accesso a Yourang scaduto: ricollega Yourang", reconnect=True) from exc
        raise TokenError(f"Accesso a Yourang non rinnovato (HTTP {status})") from exc
    except httpx.HTTPError as exc:
        raise TokenError(f"Accesso a Yourang non rinnovato: {exc or exc.__class__.__name__}") from exc


class YourangClient:
    def __init__(self, conn: YourangConnection):
        self.conn = conn
        self._http: httpx.Client | None = None

    # `with YourangClient(conn) as client:` apre UN client httpx per tutto il
    # giro e ne riusa le connessioni. Prima ogni chiamata ne apriva una nuova
    # (httpx.request crea e chiude un client ogni volta): un giro di sync con
    # qualche migliaio di schede erano migliaia di handshake TLS verso Yourang.
    # Fuori da un `with` si resta alla chiamata singola, che per un evento o un
    # contatto basta.
    def __enter__(self):
        self._http = httpx.Client(timeout=TIMEOUT)
        return self

    def __exit__(self, *exc_info):
        http, self._http = self._http, None
        if http is not None:
            http.close()

    def _access_token(self) -> str:
        if _expired(self.conn):
            self._renew_token()
        return crypto.decrypt(self.conn.access_token_enc)

    def ensure_token(self) -> None:
        """Rinnova il token adesso, se serve.

        Da chiamare prima di aprire una transazione che contiene una chiamata a
        Yourang: rinnovato lì dentro, un errore di quella chiamata annullava
        anche il refresh token nuovo, e quello di prima non valeva più.
        """
        self._access_token()

    def _renew_token(self) -> None:
        """Rinnova il token, un processo alla volta e dal valore di adesso.

        La sync oraria e il giro delle automazioni partono allo stesso minuto e
        trovavano tutti e due il token scaduto. Yourang può cambiare il refresh
        token a ogni rinnovo: chi arrivava secondo presentava quello appena
        consumato e riceveva «invalid_grant», e i promemoria di quel giro erano
        persi, o il salone risultava scollegato fino alla sync dopo (05-05
        della revisione del 22/12/2026). Il lock sulla riga mette in fila i
        rinnovi, e la riga riletta dice se l'ha già fatto un altro: la copia in
        mano alla sync può essere di minuti prima.
        """
        conn = self.conn
        with transaction.atomic():
            row = YourangConnection.objects.select_for_update().filter(pk=conn.pk).first()
            if row is None or row.yourang_org_id != conn.yourang_org_id:
                # Scollegato, o ricollegato a un'altra org: i token nuovi non
                # sono di chi sta chiamando, e i suoi non vanno scritti lì sopra.
                raise TokenError("Yourang è stato scollegato nel frattempo", reconnect=True)
            if _expired(row):
                refresh_token = crypto.decrypt(row.refresh_token_enc)
                if not refresh_token:
                    raise TokenError("Nessun refresh token: riconnessione necessaria", reconnect=True)
                store_tokens(row, _renewed(refresh_token))
                row.save(update_fields=_TOKEN_FIELDS)
        for name in _TOKEN_FIELDS:
            setattr(conn, name, getattr(row, name))

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        headers = {**kwargs.pop("headers", {}), "Authorization": f"Bearer {self._access_token()}"}
        send =self._http.request if self._http is not None else httpx.request
        resp = send(
            method, f"{_api_base()}{path}", headers=headers, timeout=TIMEOUT, **kwargs
        )
        resp.raise_for_status()
        return resp

    @staticmethod
    def _data(resp: httpx.Response):
        return resp.json().get("data")

    # -- WhatsApp (automazioni) --
    def list_whatsapp_templates(self) -> list[dict]:
        """I modelli APPROVATI dell'organizzazione, con i valori che ogni invio chiede."""
        rows, offset = [], 0
        while True:
            resp = self._request(
                "GET", "/whatsapp/templates",
                params={"status": "APPROVED", "limit": 100, "offset": offset},
            )
            page = self._data(resp) or []
            rows.extend(page)
            total = (resp.json().get("meta") or {}).get("total_items", 0)
            offset += len(page)
            if not page or offset >= total:
                return rows

    def send_whatsapp_template(
        self, to_phone: str, name: str, language: str, parameters: list[str], idempotency_key: str
    ) -> dict:
        """Invia un modello. La chiave di idempotenza rende innocuo un nuovo tentativo:
        Yourang restituisce il messaggio già inviato invece di mandarne un secondo."""
        resp = self._request(
            "POST", "/whatsapp/messages/template",
            json={
                "to_phone": to_phone,
                "template_name": name,
                "template_language": language,
                "template_parameters": parameters,
            },
            headers={"Idempotency-Key": idempotency_key},
        )
        return self._data(resp)

    # -- contatti --
    def list_contacts(self, limit: int = 100, offset: int = 0) -> list[dict]:
        resp = self._request("GET", f"/contacts?limit={limit}&offset={offset}")
        return self._data(resp) or []

    def get_contact(self, contact_id: str) -> dict:
        # L'id arriva dal webhook, non è nostro: percent-encodato come gli altri.
        resp = self._request("GET", f"/contacts/{quote(str(contact_id), safe='')}")
        return self._data(resp) or {}

    def create_or_get_contact(self, phone: str, payload: dict) -> dict:
        """Crea il contatto; se il telefono esiste già lo recupera e basta.

        L'external API NON ha un upsert by-phone (solo GET/PATCH/DELETE; il PUT
        vive su /contacts/{id}), e il telefono è univoco per org → la create
        risponde 400 quando c'è già. Il '+' va percent-encodato nel path o
        verrebbe letto come spazio.
        """
        try:
            resp = self._request(
                "POST", "/contacts", json={**payload, "phone_number": phone}
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 400:
                raise
            resp = self._request("GET", f"/contacts/by-phone/{quote(phone, safe='')}")
        return self._data(resp) or {}

    # -- cataloghi --
    def create_catalogue(self, name: str) -> dict:
        resp = self._request("POST", "/catalogues", json={"name": name})
        return self._data(resp) or {}

    def upsert_catalogue_item(self, item_id: str | None, payload: dict) -> dict:
        if item_id:
            # L'id remoto va percent-encodato: httpx normalizza i dot-segment,
            # quindi un id come "1/../../contacts" cambierebbe rotta alla
            # chiamata (.../catalogues/items/… diventa .../contacts).
            resp = self._request(
                "PUT", f"/catalogues/items/{quote(str(item_id), safe='')}", json=payload
            )
        else:
            resp = self._request("POST", "/catalogues/items", json=payload)
        return self._data(resp) or {}

    # -- eventi --
    def get_event(self, event_id: str) -> dict:
        # Stesso motivo dell'upsert: l'id arriva dal webhook, non è nostro.
        resp = self._request("GET", f"/events/{quote(str(event_id), safe='')}")
        return self._data(resp) or {}

    # -- assistente vocale: strumenti esterni e agenti --
    def upsert_external_tool(self, tool: dict) -> dict:
        """Crea o aggiorna, per nome, uno strumento esterno dell'org (tutti gli agenti)."""
        name = quote(tool["tool_name"], safe="")
        resp = self._request("PUT", f"/external-tools/{name}", json=tool)
        return self._data(resp) or {}

    def delete_external_tool(self, tool_name: str) -> None:
        try:
            self._request("DELETE", f"/external-tools/{quote(tool_name, safe='')}")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:  # già tolto da Yourang: va bene così
                raise

    def list_inbound_agents(self) -> list[dict]:
        # ponytail: una pagina da 100, un salone non ha più agenti al telefono
        resp = self._request("GET", "/agents/?agent_type=inbound&limit=100")
        return self._data(resp) or []

    def disable_builtin_booking(self, agent_id: str) -> None:
        """Spegne `make_reservation`, lo strumento di prenotazione interno di Yourang.

        Acceso insieme agli strumenti del salone, la stessa prenotazione arrivava
        due volte: una dall'agenda, una come evento Yourang importato dal webhook.
        """
        try:
            self._request(
                "PATCH",
                f"/agents/{quote(str(agent_id), safe='')}/tools/make-reservation",
                json={"is_enabled": False},
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:  # agente senza quello strumento
                raise

    # -- webhook --
    def register_webhook(self, target_url: str, event_types: list[str]) -> str:
        resp = self._request(
            "PUT",
            "/webhook-subscription",
            json={"target_url": target_url, "event_types": event_types},
        )
        data = self._data(resp) or {}
        return data.get("signing_secret", "")
