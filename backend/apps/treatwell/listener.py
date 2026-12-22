"""Nel processo dei WebSocket: chi è collegato, e l'ascolto degli avvisi dal database.

`bridge.notify` (lato gunicorn) fa NOTIFY sul canale `treatwell_bridge` con l'id
del salone; qui una connessione PostgreSQL dedicata fa LISTEN e sveglia i
plugin di quel salone collegati a questo processo. Con più processi ASGI ognuno
ascolta per conto suo: NOTIFY arriva a tutti.
"""

import asyncio
import logging

from django.conf import settings

from . import bridge

logger = logging.getLogger("youty.treatwell")

# Le connessioni aperte di ogni salone, in ordine di arrivo.
_consumers: dict[int, list] = {}
_task: asyncio.Task | None = None
_loop: asyncio.AbstractEventLoop | None = None


def _twins(consumer) -> list:
    """Le altre connessioni dello stesso plugin."""
    return [c for c in _consumers.get(consumer.salon_id, ()) if c is not consumer and c.conn_id == consumer.conn_id]


def register(consumer) -> None:
    """Una connessione nuova. Lavora lei: quelle di prima dello stesso plugin si mettono in disparte.

    La rete salta e il plugin si ricollega prima che il server si accorga che la
    connessione vecchia è morta: le due si dividevano la coda, e ciò che toccava a
    quella vecchia non arrivava a nessuno.
    """
    for twin in _twins(consumer):
        twin.hold(True)
    _consumers.setdefault(consumer.salon_id, []).append(consumer)
    _ensure_listening()


def unregister(consumer) -> bool:
    """Una connessione chiusa. Vero se il suo plugin ne ha un'altra, e quindi è ancora in linea."""
    group = _consumers.get(consumer.salon_id, [])
    if consumer in group:
        group.remove(consumer)
    if not group:
        _consumers.pop(consumer.salon_id, None)
    twins = _twins(consumer)
    if twins:
        twins[-1].hold(False)
    return bool(twins)


def wake(salon_id: int) -> None:
    for consumer in list(_consumers.get(salon_id, ())):
        consumer.wake()


def _local(salon_id) -> None:
    # Stesso processo (sviluppo con SQLite, test): avviso diretto, dal thread
    # di chi ha scritto, quindi passando dal loop dei WebSocket.
    if _loop is not None and not _loop.is_closed():
        _loop.call_soon_threadsafe(wake, int(salon_id))


bridge.add_local_listener(_local)


def _conninfo() -> str | None:
    db = settings.DATABASES["default"]
    if "postgresql" not in db.get("ENGINE", ""):
        return None
    from psycopg.conninfo import make_conninfo  # lazy

    params = {
        "dbname": db.get("NAME"),
        "user": db.get("USER"),
        "password": db.get("PASSWORD"),
        "host": db.get("HOST"),
        "port": db.get("PORT"),
    }
    return make_conninfo(**{k: v for k, v in params.items() if v})


async def _listen_forever(conninfo: str) -> None:
    import psycopg  # lazy

    delay = 1
    while True:
        try:
            async with await psycopg.AsyncConnection.connect(conninfo, autocommit=True) as aconn:
                await aconn.execute(f"LISTEN {bridge.CHANNEL}")
                delay = 1
                async for note in aconn.notifies():
                    try:
                        wake(int(note.payload))
                    except ValueError:
                        continue
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — si riprova: senza avvisi resta il controllo al minuto
            logger.exception("Treatwell: ascolto degli avvisi interrotto, riprovo fra %s s", delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


def _ensure_listening() -> None:
    global _task, _loop
    loop = asyncio.get_running_loop()
    _loop = loop
    if _task is not None and not _task.done():
        return
    conninfo = _conninfo()
    if conninfo is None:
        return
    _task = loop.create_task(_listen_forever(conninfo))
