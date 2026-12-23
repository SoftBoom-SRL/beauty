"""Il lato database del lavoro col plugin (`worker.py`, `consumers.py`): un passo, un metodo.

Il WebSocket vive ore in un processo asincrono; il database si tocca in un
thread, un passo alla volta. Ogni passo rilegge il collegamento con la chiave con
cui il plugin si è presentato: se nel frattempo è stato scollegato dalla
dashboard, o collegato da un altro computer, si ferma lì (`Revoked`). La chiave si
controllava solo al saluto, e «Scollega il plugin» non fermava il lavoro già in
corso (06-11 della revisione del 22/12/2026).
"""

import datetime as dt
import logging

from channels.db import database_sync_to_async
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.agenda.models import Appointment
from apps.core.services import log_activity
from common import ratelimit

from . import catalog, inbound, mapping, outbound, pairing
from .models import TreatwellAppointment, TreatwellConnection
from .remote import ACTIVE_STATES, remote_state

logger = logging.getLogger("youty.treatwell")

# Quante volte si prova una richiesta della dashboard prima di arrendersi.
REQUEST_ATTEMPTS = 5
REQUEST_PAUSE = dt.timedelta(minutes=1)
REQUEST_FAILED = "Richiesta al gestionale esterno non riuscita"
_REQUEST_NAMES = {"import": "import", "catalog": "elenco aggiornato", "resync": "riallineamento", "reread": "rilettura dell'agenda"}
# Oltre questi, a mancare è la rilettura e non gli appuntamenti.
MAX_MISSING = 100


class Revoked(Exception):
    """La chiave di questo plugin non vale più: scollegato, o collegato da un altro computer."""


@database_sync_to_async
def open_store(key) -> tuple["Store | None", dict]:
    """Il collegamento di una chiave, col benvenuto da dare al plugin; (None, {}) se la chiave non vale."""
    conn = pairing.authenticate(key)
    if conn is None:
        return None, {}
    return Store(conn.id, conn.salon_id, conn.bridge_key_hash), {"id": conn.salon_id, "name": pairing.display_name(conn)}


class Store:
    def __init__(self, conn_id: int, salon_id: int, key_hash: str):
        self.conn_id, self.salon_id, self.key_hash = conn_id, salon_id, key_hash

    def _mine(self):
        return TreatwellConnection.objects.filter(pk=self.conn_id, bridge_key_hash=self.key_hash)

    def _conn(self) -> TreatwellConnection:
        # `reference` e `catalog` sono grandi, e quasi nessun passo li guarda.
        conn = self._mine().select_related("salon").defer("reference", "catalog").first()
        if conn is None:
            raise Revoked
        return conn

    def _update(self, **fields) -> None:
        if not self._mine().update(**fields):
            raise Revoked

    # ---- il collegamento ---------------------------------------------------------

    @database_sync_to_async
    def load(self) -> TreatwellConnection:
        conn = self._mine().select_related("salon").first()
        if conn is None:
            raise Revoked
        return conn

    @database_sync_to_async
    def save(self, **fields) -> None:
        self._update(**fields)

    @database_sync_to_async
    def presence(self, *, online: bool, treatwell: dict | None = None, version=None) -> None:
        fields = {"online": online, "last_seen_at": timezone.now()}
        if treatwell is not None:
            fields["treatwell_logged_in"] = bool(treatwell.get("logged_in"))
            if treatwell.get("user"):
                fields["treatwell_user"] = str(treatwell["user"])[:120]
        if version:
            fields["plugin_version"] = str(version)[:20]
        self._update(**fields)

    @database_sync_to_async
    def check_venue(self, venue_id) -> str:
        problem = pairing.check_venue(self._conn(), venue_id)
        if problem:
            self._update(last_error=problem[:500])
        return problem

    @database_sync_to_async
    def trouble(self, error: str, *, login_lost: bool) -> None:
        """Il lavoro si è fermato: lo dice il pannello, finché non riprende."""
        self._update(**({"treatwell_logged_in": False} if login_lost else {"last_error": error[:500]}))

    @database_sync_to_async
    def all_well(self) -> None:
        """Il lavoro gira: l'errore di prima non vale più. Restano gli avvisi che aspettano qualcuno."""
        conn = self._conn()
        if conn.last_error and not conn.last_error.startswith((inbound.UNMAPPED_PREFIX, REQUEST_FAILED)):
            conn.last_error = ""
        conn.treatwell_logged_in = True
        conn.save(update_fields=["last_error", "treatwell_logged_in", "updated_at"])
        if not conn.last_error:
            inbound.note_unmapped_staff(conn)

    # ---- da Treatwell ------------------------------------------------------------

    @database_sync_to_async
    def apply(self, rows: list[dict], cards: list[dict]) -> dict:
        return inbound.apply_changes(self._conn(), rows, cards)

    @database_sync_to_async
    def not_applied(self, rows: list[dict]) -> None:
        """Questi non entrano in agenda nemmeno riprovando: il salone lo legge nel registro.

        Una volta al giorno per appuntamento: ogni rilettura intera li ritrova.
        """
        conn = self._conn()
        for row in rows:
            if not ratelimit.hit(f"treatwell-not-applied:{conn.id}:{row['id']}", 1, 24 * 3600):
                continue
            start = remote_state(row)["remote_start"]
            when = f" del {timezone.localtime(start):%d/%m/%Y alle %H:%M}" if start else ""
            log_activity(
                conn.salon,
                "treatwell.not_applied",
                f"Una prenotazione del gestionale esterno{when} non è entrata in agenda, o non è aggiornata: controllala a mano",
                location=conn.location_id,
                payload={"source": "treatwell", "treatwell_id": row["id"]},
            )

    @database_sync_to_async
    def unknown_customers(self, ids) -> list[int]:
        """Le clienti di Treatwell che qui non sono abbinate a nessuna scheda."""
        conn = self._conn()
        return sorted(set(ids) - mapping.local_ids(conn.salon, mapping.CUSTOMER, ids, source=conn.ref_source).keys())

    @database_sync_to_async
    def missing(self, seen, first: dt.date, last: dt.date) -> list[dict]:
        """Gli appuntamenti che qui risultano vivi fra quei giorni, e che una rilettura intera non ha riportato."""
        conn = self._conn()
        links = (
            TreatwellAppointment.objects.filter(
                salon=conn.salon, remote_state__in=ACTIVE_STATES, appointment__status=Appointment.Status.CONFIRMED,
                remote_start__date__gte=first, remote_start__date__lte=last, **conn.owned(),
            )
            .exclude(treatwell_id__in=seen)
            .select_related("appointment__client")
            .order_by("remote_start", "id")
        )
        if links.count() > MAX_MISSING:
            logger.warning("Treatwell: la rilettura del salone %s salta %s appuntamenti", conn.salon_id, links.count())
        return [
            {
                "id": link.treatwell_id,
                "customer_id": mapping.treatwell_id_for(link.appointment.client, mapping.CUSTOMER, source=conn.ref_source),
            }
            for link in links[:MAX_MISSING]
        ]

    @database_sync_to_async
    def save_catalog(self, data: dict) -> dict:
        return catalog.save_catalog(self._conn(), data, only_new=True)

    @database_sync_to_async
    def match_catalog(self, data: dict) -> dict:
        return catalog.save_catalog(self._conn(), data)

    @database_sync_to_async
    def import_catalog(self, data: dict) -> dict:
        return catalog.import_catalog(self._conn(), data)

    @database_sync_to_async
    def import_customers(self, cards: list[dict]) -> dict:
        return catalog.import_customers(self._conn(), cards)

    # ---- verso Treatwell -----------------------------------------------------------

    @database_sync_to_async
    def claim(self) -> dict | None:
        """La prossima operazione di questo collegamento: quelle di un'altra sede le esegue il plugin della sua venue.

        Una alla volta: prese in carico tutte insieme, una caduta della connessione
        le perdeva tutte, anche quelle mai cominciate (06-10 della revisione del
        22/12/2026).
        """
        conn = self._conn()
        return next(iter(outbound.claim(conn.salon_id, 1, conn=conn)), None)

    @database_sync_to_async
    def apply_result(self, msg: dict) -> None:
        # Anche con la chiave appena revocata: quello che è successo là è successo.
        conn = TreatwellConnection.objects.select_related("salon").filter(pk=self.conn_id).first()
        if conn is None:
            return
        appointment_id = outbound.apply_result(conn, msg)
        if appointment_id:
            # Mentre si scriveva su Treatwell la visita può essere cambiata ancora. Se
            # chiede la stessa cosa che non è riuscita, resta «non riuscita»: qui si
            # ritenterebbe all'infinito.
            outbound.reconcile(appointment_id, conn.salon_id, retry_failed=False)

    @database_sync_to_async
    def touched_since(self, since: dt.datetime) -> list[int]:
        """Le visite cambiate qui da allora: l'avviso di qualcuna può essersi perso."""
        return outbound.touched_since(self._conn(), since)

    @database_sync_to_async
    def not_there_yet(self) -> list[int]:
        """Le visite che su Treatwell mancano, e quelle la cui scrittura non è riuscita."""
        conn = self._conn()
        if not conn.writes_enabled:
            return []
        missing = outbound.unwritten(conn)
        return missing + [i for i in outbound.failed_visits(conn) if i not in missing]

    @database_sync_to_async
    def align(self, appointment_ids: list[int], *, retry_failed: bool) -> None:
        conn = self._conn()
        for appointment_id in appointment_ids if conn.writes_enabled else []:
            try:
                outbound.reconcile_one(conn, appointment_id, retry_failed=retry_failed)
            except Exception:  # noqa: BLE001 — una visita non ferma le altre
                logger.exception("Treatwell: visita %s non riconciliata", appointment_id)

    # ---- le richieste della dashboard ------------------------------------------------

    def _edit_requests(self, change) -> dict | None:
        """`change(richieste)` → (richieste nuove, l'errore da mostrare o None), sul collegamento bloccato."""
        with transaction.atomic():
            conn = self._mine().select_for_update().only("id", "pending_requests", "last_error").first()
            if conn is None:
                raise Revoked
            asks, error, out = change(list(conn.pending_requests or []))
            if error is not None:
                conn.last_error = error[:500]
            elif conn.last_error.startswith(REQUEST_FAILED):
                conn.last_error = ""
            conn.pending_requests = asks
            conn.save(update_fields=["pending_requests", "last_error", "updated_at"])
        return out

    @database_sync_to_async
    def take_request(self) -> dict | None:
        """La prossima richiesta della dashboard (import, riallineamento), se ce n'è una da servire adesso.

        Resta in elenco finché non è servita: si toglieva prima di cominciare, e un
        import interrotto a metà risultava fatto (06-23 della revisione del
        22/12/2026). Il tentativo si conta subito: se il processo cade qui, non
        riparte da capo all'infinito.
        """
        waiting = self._mine().values_list("pending_requests", flat=True).first()
        if waiting is None:
            raise Revoked
        now = timezone.now()

        def due(ask):
            return not ask.get("retry_at") or parse_datetime(ask["retry_at"]) <= now

        if not any(due(ask) for ask in waiting):
            return None

        def begin(asks):
            ask = next((ask for ask in asks if due(ask)), None)
            if ask is None:
                return asks, None, None
            if ask.get("attempts", 0) >= REQUEST_ATTEMPTS:
                return _without(asks, ask), _not_served(ask, "si è interrotta ogni volta", again=False), None
            ask["attempts"] = ask.get("attempts", 0) + 1
            ask["retry_at"] = (now + REQUEST_PAUSE * ask["attempts"]).isoformat()
            return asks, None, ask

        return self._edit_requests(begin)

    @database_sync_to_async
    def request_done(self, ask: dict) -> None:
        self._edit_requests(lambda asks: (_without(asks, ask), None, None))

    @database_sync_to_async
    def request_not_done(self, ask: dict, error: str, *, waiting: bool) -> None:
        """Si riprova da sé, ma non per sempre. `waiting`: mancava il plugin o il suo login, e non conta."""

        def change(asks):
            mine = next((other for other in asks if _same(other, ask)), None)
            if mine is None:
                return asks, None, None   # nel frattempo l'hanno chiesta di nuovo
            if waiting:
                mine["attempts"], mine["retry_at"] = max(mine.get("attempts", 1) - 1, 0), None
                return asks, None, None
            again = mine.get("attempts", 0) < REQUEST_ATTEMPTS
            return (asks if again else _without(asks, ask)), _not_served(ask, error, again=again), None

        self._edit_requests(change)


def _same(a: dict, b: dict) -> bool:
    return (a.get("what"), a.get("at")) == (b.get("what"), b.get("at"))


def _without(asks: list[dict], ask: dict) -> list[dict]:
    return [other for other in asks if not _same(other, ask)]


def _not_served(ask: dict, error: str, *, again: bool) -> str:
    what = _REQUEST_NAMES.get(ask.get("what"), ask.get("what"))
    return f"{REQUEST_FAILED} ({what}): {error}. " + ("Si riprova da sola." if again else "Riprova dal pannello.")
