"""WebSocket del plugin Chrome: `/ws/treatwell` (processo ASGI, vedi config/asgi.py).

Il plugin è un esecutore: sa fare login a Treatwell, ascoltare il canale in
tempo reale ed eseguire una chiamata API dalla scheda di Treatwell. Cosa
chiamare e cosa farne lo decide il portale (`driver.py`), così una correzione
per un cambiamento di Treatwell è un deploy del portale, non un aggiornamento
dei plugin nei saloni. Qui c'è solo il protocollo; il lavoro è in `worker.py`.

plugin → portale
  {"type": "hello", "key": "ytw_…", "version": "3.0.0",
   "treatwell": {"logged_in": bool, "venue_id": int, "user": "email"}}
  {"type": "status", "treatwell": {…}}               login fatto, perso, ritrovato; canale ritornato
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

Le modifiche di Treatwell arrivano dal canale in tempo reale; a ogni `status` con
il login, e comunque ogni quarto d'ora, si chiede che cosa è cambiato dall'ultima
lettura (una chiamata). La coda delle operazioni si legge quando cambia (NOTIFY) e,
per sicurezza, una volta al minuto dal database del portale.
"""

import asyncio
import itertools
import logging
import time

from channels.generic.websocket import AsyncJsonWebsocketConsumer

from . import listener
from .plugin_config import PLUGIN_CONFIG
from .store import Revoked, Store, open_store
from .worker import Worker

logger = logging.getLogger("youty.treatwell")

# Secondi. Il plugin, prima di presentarsi, può dover rifare il login a Treatwell.
HELLO_TIMEOUT = 30
SEEN_EVERY = 60
CALL_TIMEOUT = 45
# Quanto si aspetta, a connessione caduta, che l'operazione in corso salvi che cosa ha
# già scritto là. Meno dei 10 secondi che un deploy lascia al processo per chiudersi.
LAST_WORDS = 8

DISCONNECTED = {"error": "Plugin scollegato", "code": "DISCONNECTED"}
# I numeri delle chiamate non si ripetono mai, nemmeno dopo un riavvio: un plugin
# che si ricollega può spedire anche la risposta di una chiamata di prima, e con
# i numeri da capo passava per la risposta di una chiamata nuova.
CALL_IDS = itertools.count(int(time.time() * 1000))


class BridgeConsumer(AsyncJsonWebsocketConsumer):
    conn_id = None
    salon_id = None
    store: Store | None = None
    worker: Worker | None = None

    async def connect(self):
        self._calls: dict[int, asyncio.Future] = {}
        self._unplugged = False   # nessuno esegue più le chiamate di questa connessione
        self._last_seen = 0.0
        self._working: asyncio.Future | None = None
        await self.accept()
        self._deadline = asyncio.ensure_future(self._hello_deadline())

    async def disconnect(self, code):
        """La connessione è caduta: si salva ciò che si sa, poi si lascia andare tutto.

        L'operazione in corso non si taglia: da qui le sue chiamate rispondono
        «scollegato», quindi finisce subito, e il suo esito dice che cosa è già
        successo là. Tagliata, la visita risultava da scrivere daccapo, o persa
        (06-10 della revisione del 22/12/2026).
        """
        self._deadline.cancel()
        if self.worker is None:
            return
        self._unplug()
        self.worker.stop()
        still_online = listener.unregister(self)
        try:
            if not still_online:
                await self.store.presence(online=False)
        except Revoked:
            pass   # il pannello dice già dello stato del computer nuovo
        await asyncio.wait({self._working}, timeout=LAST_WORDS)
        self._working.cancel()

    async def _hello_deadline(self):
        await asyncio.sleep(HELLO_TIMEOUT)
        await self.close(code=4001)

    # ---- dal listener ------------------------------------------------------------

    def wake(self):
        """La coda del salone è cambiata."""
        self.worker.wake()

    def hold(self, on: bool):
        """C'è una connessione più nuova dello stesso plugin (o non c'è più): lavora lei."""
        self._unplugged = on
        if on:
            self._unplug()
        self.worker.hold(on)

    # ---- chiamate eseguite dal plugin ------------------------------------------

    async def call(self, method, path, query=None, body=None):
        if self._unplugged:
            return DISCONNECTED
        call_id = next(CALL_IDS)
        fut = self._calls[call_id] = asyncio.get_running_loop().create_future()
        try:
            await self.send_json({"type": "call", "id": call_id, "method": method, "path": path, "query": query, "body": body})
            return await asyncio.wait_for(fut, timeout=CALL_TIMEOUT)
        except asyncio.TimeoutError:
            return {"error": "Il plugin non ha risposto in tempo", "code": "TIMEOUT"}
        except Exception:  # noqa: BLE001 — il WebSocket si è chiuso mentre si mandava
            logger.warning("Treatwell: chiamata non inviata al plugin del salone %s", self.salon_id, exc_info=True)
            return DISCONNECTED
        finally:
            self._calls.pop(call_id, None)

    def _unplug(self):
        """Nessuno risponderà più: chi aspetta una risposta non aspetta."""
        self._unplugged = True
        for fut in self._calls.values():
            if not fut.done():
                fut.set_result(DISCONNECTED)

    # ---- messaggi dal plugin -----------------------------------------------------

    async def receive_json(self, content, **kwargs):
        if not isinstance(content, dict):
            return
        kind = content.get("type")
        try:
            if self.worker is None:
                await self._hello(content)
            elif kind == "call_result":
                fut = self._calls.get(content.get("id"))
                if fut is not None and not fut.done():
                    fut.set_result(content)
            elif kind == "ping":
                await self.send_json({"type": "pong"})
                await self._touch()
            elif kind == "status":
                tw = content.get("treatwell") or {}
                await self.store.presence(online=True, treatwell=tw)
                await self._login(tw)
            elif kind == "realtime":
                self.worker.tell(content.get("payload"))
        except Revoked:
            await self.close(code=4003)
        except Exception:  # noqa: BLE001 — un messaggio sbagliato non chiude il collegamento
            logger.exception("Treatwell: messaggio %s del plugin non gestito", kind)

    async def _hello(self, content):
        if content.get("type") != "hello":
            await self.close(code=4001)
            return
        store, salon = await open_store(content.get("key"))
        if store is None:
            await self.send_json({"type": "error", "code": "bad_key", "message": "Plugin non collegato a questo portale: rifai il collegamento dalla dashboard"})
            await self.close(code=4003)
            return
        self._deadline.cancel()
        tw = content.get("treatwell") or {}
        await store.presence(online=True, treatwell=tw, version=content.get("version"))
        self.store, self.conn_id, self.salon_id = store, store.conn_id, store.salon_id
        self.worker = Worker(self.call, store)
        listener.register(self)
        self._working = asyncio.ensure_future(self._work())
        await self.send_json({"type": "welcome", "salon": salon, "config": PLUGIN_CONFIG})
        await self._login(tw)

    async def _work(self):
        try:
            await self.worker.run()
        except Revoked:
            # Senza dire «chiave sbagliata», che al plugin fa dimenticare la chiave: se è
            # lo stesso computer appena ricollegato, dimenticherebbe quella nuova. Si
            # ripresenta da solo, e la risposta giusta la trova al saluto.
            await self.close(code=4003)

    async def _login(self, tw: dict):
        """Il plugin è dentro Treatwell? E nel salone giusto?"""
        if not tw.get("logged_in") or not tw.get("venue_id"):
            self.worker.logout()
            return
        problem = await self.store.check_venue(tw["venue_id"])
        if problem:
            self.worker.logout()
            await self.send_json({"type": "error", "code": "wrong_venue", "message": problem})
            return
        self.worker.login(int(tw["venue_id"]))

    async def _touch(self):
        now = asyncio.get_running_loop().time()
        if now - self._last_seen >= SEEN_EVERY:
            self._last_seen = now
            await self.store.presence(online=True)
