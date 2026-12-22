"""WebSocket del plugin Chrome: `/ws/treatwell` (processo ASGI, vedi config/asgi.py).

Il plugin è un esecutore: sa fare login a Treatwell, ascoltare il canale in
tempo reale ed eseguire una chiamata API dalla scheda di Treatwell. Cosa
chiamare e cosa farne lo decide il portale (`driver.py`), così una correzione
per un cambiamento di Treatwell è un deploy del portale, non un aggiornamento
dei plugin nei saloni.

plugin → portale
  {"type": "hello", "key": "ytw_…", "version": "3.0.0",
   "treatwell": {"logged_in": bool, "venue_id": int, "user": "email"}}
  {"type": "status", "treatwell": {…}}               login fatto, perso, ritrovato
  {"type": "realtime", "payload": "<json di Treatwell>"}   dal canale in tempo reale
  {"type": "call_result", "id": int, "status": int, "data": …} | {"id", "error", "code"}
  {"type": "ping"}

portale → plugin
  {"type": "welcome", "salon": {"id", "name"}, "config": {…}}   vedi plugin_config.py
  {"type": "call", "id": int, "method", "path", "query", "body"}
  {"type": "error", "code": "bad_key|wrong_venue", "message"}
  {"type": "pong"}

Multi-salone: il salone è quello della chiave del plugin; la venue di Treatwell si
fissa al primo collegamento e un login di un'altra venue viene rifiutato.
Più sedi: ogni sede collegata ha il suo collegamento, la sua chiave e il suo
plugin (un computer per sede). Il protocollo è lo stesso: la chiave dice il
collegamento, e ognuno esegue solo le operazioni della sua venue. Con più sedi
collegate il nome nel benvenuto è «salone · sede».
Nessuna richiesta a intervalli verso Treatwell: le modifiche arrivano dal canale
in tempo reale; la coda delle operazioni si legge quando cambia (NOTIFY) e, per
sicurezza, una volta al minuto dal database del portale.
"""

import asyncio
import datetime as dt
import itertools
import json
import logging

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import catalog, inbound, listener, outbound, pairing
from .driver import Driver, TreatwellError, apply_reference_changes, normalize_appointment, normalize_customer
from .models import TreatwellConnection
from .plugin_config import PLUGIN_CONFIG

logger = logging.getLogger("youty.treatwell")

HELLO_TIMEOUT = 10
SAFETY_CHECK = 60
SEEN_EVERY = 60
CALL_TIMEOUT = 45
REFERENCE_MAX_AGE = dt.timedelta(hours=6)
CURSOR_MAX_AGE = dt.timedelta(hours=3)
RESYNC_DAYS = 91
BATCH = 200


@database_sync_to_async
def _authenticate(key):
    conn = pairing.authenticate(key)
    return (conn, pairing.display_name(conn)) if conn else (None, "")


@database_sync_to_async
def _set_presence(conn_id, *, online, treatwell=None, version=None):
    fields = {"online": online, "last_seen_at": timezone.now()}
    if treatwell is not None:
        fields["treatwell_logged_in"] = bool(treatwell.get("logged_in"))
        if treatwell.get("user"):
            fields["treatwell_user"] = str(treatwell["user"])[:120]
    if version:
        fields["plugin_version"] = str(version)[:20]
    TreatwellConnection.objects.filter(pk=conn_id).update(**fields)


@database_sync_to_async
def _check_venue(conn_id, venue_id) -> str:
    conn = TreatwellConnection.objects.get(pk=conn_id)
    problem = pairing.check_venue(conn, venue_id)
    if problem:
        TreatwellConnection.objects.filter(pk=conn_id).update(last_error=problem[:500])
    return problem


@database_sync_to_async
def _conn(conn_id):
    return TreatwellConnection.objects.select_related("salon").get(pk=conn_id)


@database_sync_to_async
def _save(conn_id, **fields):
    TreatwellConnection.objects.filter(pk=conn_id).update(**fields)


@database_sync_to_async
def _claim(conn_id):
    # Solo le operazioni di questo collegamento: quelle di un'altra sede le
    # esegue il plugin della sua venue. Una alla volta: prese in carico tutte
    # insieme, una caduta della connessione le perdeva tutte, anche quelle mai
    # cominciate (06-10 della revisione del 22/12/2026).
    conn = TreatwellConnection.objects.get(pk=conn_id)
    return outbound.claim(conn.salon_id, 1, conn=conn)


@database_sync_to_async
def _apply_changes(conn_id, appointments, customers):
    conn = TreatwellConnection.objects.select_related("salon").get(pk=conn_id)
    return inbound.apply_changes(conn, appointments, customers)


@database_sync_to_async
def _apply_result(conn_id, msg):
    conn = TreatwellConnection.objects.select_related("salon").get(pk=conn_id)
    appointment_id = outbound.apply_result(conn, msg)
    if appointment_id:
        # Mentre si scriveva su Treatwell la visita può essere cambiata ancora. Se
        # chiede la stessa cosa che non è riuscita, resta «non riuscita»: qui si
        # ritenterebbe all'infinito.
        outbound.reconcile(appointment_id, conn.salon_id, retry_failed=False)


@database_sync_to_async
def _save_catalog(conn_id, data, do_import):
    conn = TreatwellConnection.objects.select_related("salon").get(pk=conn_id)
    return catalog.import_catalog(conn, data) if do_import else catalog.save_catalog(conn, data)


@database_sync_to_async
def _import_customers(conn_id, customers):
    conn = TreatwellConnection.objects.select_related("salon").get(pk=conn_id)
    return catalog.import_customers(conn, customers)


@database_sync_to_async
def _take_requests(conn_id):
    """Richieste della dashboard rimaste in attesa (import, elenco, riallineamento)."""
    conn = TreatwellConnection.objects.get(pk=conn_id)
    asks = list(conn.pending_requests or [])
    if asks:
        TreatwellConnection.objects.filter(pk=conn_id).update(pending_requests=[])
    return asks


class BridgeConsumer(AsyncJsonWebsocketConsumer):
    conn_id = None
    salon_id = None

    async def connect(self):
        await self.accept()
        self._tasks = [asyncio.ensure_future(self._hello_deadline())]
        self._wake = asyncio.Event()
        self._calls: dict[int, asyncio.Future] = {}
        self._ids = itertools.count(1)
        self._last_seen = 0.0
        self._ready = False          # login Treatwell fatto e venue giusta
        self._starting = None
        self._driver: Driver | None = None
        # Operazioni e modifiche in tempo reale una alla volta: l'eco di una
        # prenotazione appena scritta si applica dopo l'esito, non prima.
        self._lock = asyncio.Lock()

    async def disconnect(self, code):
        for task in getattr(self, "_tasks", []):
            task.cancel()
        for fut in getattr(self, "_calls", {}).values():
            if not fut.done():
                fut.set_result({"error": "Plugin scollegato", "code": "DISCONNECTED"})
        if self.salon_id is not None:
            listener.unregister(self.salon_id, self)
            await _set_presence(self.conn_id, online=False)

    async def _hello_deadline(self):
        await asyncio.sleep(HELLO_TIMEOUT)
        if self.conn_id is None:
            await self.close(code=4001)

    def wake(self):
        """Chiamata dal listener quando la coda del salone cambia."""
        self._wake.set()

    def _spawn(self, coro):
        task = asyncio.ensure_future(coro)
        self._tasks.append(task)
        task.add_done_callback(lambda t: self._tasks.remove(t) if t in self._tasks else None)
        return task

    # ---- chiamate eseguite dal plugin ------------------------------------------

    async def call(self, method, path, query=None, body=None):
        call_id = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._calls[call_id] = fut
        await self.send_json({"type": "call", "id": call_id, "method": method, "path": path, "query": query, "body": body})
        try:
            return await asyncio.wait_for(fut, timeout=CALL_TIMEOUT)
        except asyncio.TimeoutError:
            return {"error": "Il plugin non ha risposto in tempo", "code": "TIMEOUT"}
        finally:
            self._calls.pop(call_id, None)

    # ---- messaggi dal plugin -----------------------------------------------------

    async def receive_json(self, content, **kwargs):
        kind = content.get("type")
        if self.conn_id is None:
            await self._hello(content)
            return
        try:
            if kind == "call_result":
                fut = self._calls.get(content.get("id"))
                if fut is not None and not fut.done():
                    fut.set_result(content)
            elif kind == "ping":
                await self.send_json({"type": "pong"})
                await self._touch()
            elif kind == "status":
                await self._on_status(content.get("treatwell") or {})
            elif kind == "realtime":
                # Mai aspettare qui dentro: le risposte alle chiamate arrivano da questo stesso ciclo.
                self._spawn(self._on_realtime(content.get("payload")))
        except Exception:  # noqa: BLE001 — un messaggio sbagliato non chiude il collegamento
            logger.exception("Treatwell: messaggio %s del plugin non gestito", kind)

    async def _hello(self, content):
        if content.get("type") != "hello":
            await self.close(code=4001)
            return
        conn, name = await _authenticate(content.get("key"))
        if conn is None:
            await self.send_json({"type": "error", "code": "bad_key", "message": "Plugin non collegato a questo portale: rifai il collegamento dalla dashboard"})
            await self.close(code=4003)
            return
        self.conn_id, self.salon_id = conn.id, conn.salon_id
        listener.register(self.salon_id, self)
        tw = content.get("treatwell") or {}
        await _set_presence(self.conn_id, online=True, treatwell=tw, version=content.get("version"))
        await self.send_json({"type": "welcome", "salon": {"id": conn.salon_id, "name": name}, "config": PLUGIN_CONFIG})
        self._tasks.append(asyncio.ensure_future(self._pump()))
        await self._on_status(tw)

    async def _on_status(self, tw: dict):
        await _set_presence(self.conn_id, online=True, treatwell=tw)
        if not tw.get("logged_in") or not tw.get("venue_id"):
            self._ready = False
            return
        problem = await _check_venue(self.conn_id, tw["venue_id"])
        if problem:
            self._ready = False
            await self.send_json({"type": "error", "code": "wrong_venue", "message": problem})
            return
        if not self._ready and self._starting is None:
            self._starting = self._spawn(self._start(int(tw["venue_id"])))

    async def _touch(self):
        now = asyncio.get_running_loop().time()
        if now - self._last_seen >= SEEN_EVERY:
            self._last_seen = now
            await _set_presence(self.conn_id, online=True)

    # ---- avvio, recupero, tempo reale ------------------------------------------

    async def _start(self, venue_id: int):
        try:
            conn = await _conn(self.conn_id)
            ref = conn.reference or {}
            loaded = parse_datetime(ref.get("loaded_at") or "")
            self._driver = Driver(self.call, venue_id, ref)
            if not loaded or timezone.now() - loaded > REFERENCE_MAX_AGE:
                await self._driver.load_reference()
                await _save(self.conn_id, reference=self._driver.ref)
            if not conn.catalog:
                await _save_catalog(self.conn_id, self._driver.catalog(), False)
            if conn.last_error and not conn.last_error.startswith(inbound.UNMAPPED_PREFIX):
                # L'avvio è riuscito: l'errore di un tentativo precedente non vale più.
                await _save(self.conn_id, last_error="")
            self._ready = True
            await self._catch_up(full=False)
            self.wake()
        except TreatwellError as exc:
            logger.warning("Treatwell: avvio del salone %s non riuscito: %s", self.salon_id, exc)
            await _save(self.conn_id, last_error=str(exc)[:500])
        finally:
            self._starting = None

    async def _apply_raw(self, appointments, customers):
        ref = self._driver.ref if self._driver else {}
        normalized = [normalize_appointment(a, ref) for a in appointments or []]
        custs = [normalize_customer(c) for c in customers or []]
        for i in range(0, max(len(normalized), 1), BATCH):
            chunk = normalized[i:i + BATCH]
            if chunk or (i == 0 and custs):
                await _apply_changes(self.conn_id, chunk, custs if i == 0 else [])

    async def _catch_up(self, *, full: bool):
        conn = await _conn(self.conn_id)
        started = timezone.now()
        cursor = parse_datetime(conn.cursor or "")
        async with self._lock:
            if not full and cursor and started - cursor < CURSOR_MAX_AGE:
                try:
                    data = await self._driver.changes_since(conn.cursor)
                except TreatwellError as exc:
                    if exc.status != 401:
                        raise
                    data = None  # «taking way too long»: si rilegge l'agenda
                if data is not None:
                    if apply_reference_changes(self._driver.ref, data):
                        await _save(self.conn_id, reference=self._driver.ref)
                    await self._apply_raw(data.get("appointments"), data.get("customers"))
                    await _save(self.conn_id, cursor=(started - dt.timedelta(minutes=1)).isoformat())
                    return
            today = timezone.localdate()
            appts = await self._driver.window(today - dt.timedelta(days=1), RESYNC_DAYS)
            await self._apply_raw(appts, [])
            await _save(self.conn_id, cursor=(started - dt.timedelta(minutes=1)).isoformat())

    async def _on_realtime(self, payload):
        if not self._ready or not payload:
            return
        try:
            body = json.loads(payload) if isinstance(payload, str) else payload
        except ValueError:
            return
        data = (body or {}).get("data") or body or {}
        async with self._lock:
            if apply_reference_changes(self._driver.ref, data):
                await _save(self.conn_id, reference=self._driver.ref)
            if data.get("appointments") or data.get("customers"):
                await self._apply_raw(data.get("appointments"), data.get("customers"))
                await _save(self.conn_id, cursor=(timezone.now() - dt.timedelta(minutes=1)).isoformat())

    # ---- coda delle operazioni e richieste della dashboard ----------------------

    async def _pump(self):
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=SAFETY_CHECK)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            if not self._ready:
                continue
            try:
                for ask in await _take_requests(self.conn_id):
                    await self._request(ask.get("what"))
                await self._run_ops()
            except TreatwellConnection.DoesNotExist:
                # Il collegamento della sede è stato tolto dalla dashboard: il
                # plugin dimentica la chiave, come per una chiave revocata.
                await self.send_json({"type": "error", "code": "bad_key", "message": "Collegamento tolto dalla dashboard"})
                await self.close(code=4003)
                return
            except Exception:  # noqa: BLE001 — si riprova al prossimo giro
                logger.exception("Treatwell: giro della coda non riuscito (salone %s)", self.salon_id)

    async def _run_ops(self):
        while True:
            ops = await _claim(self.conn_id)
            if not ops:
                return
            for op in ops:
                async with self._lock:
                    result = await self._driver.execute(op)
                    await _apply_result(self.conn_id, result)

    async def _request(self, what):
        if what in ("import", "catalog"):
            await self._driver.load_reference()
            await _save(self.conn_id, reference=self._driver.ref)
            await _save_catalog(self.conn_id, self._driver.catalog(), what == "import")
            if what == "import":
                customers = [normalize_customer(c) for c in await self._driver.all_customers()]
                for i in range(0, len(customers), 500):
                    await _import_customers(self.conn_id, customers[i:i + 500])
                await self._catch_up(full=True)
        elif what == "resync":
            await self._catch_up(full=True)
