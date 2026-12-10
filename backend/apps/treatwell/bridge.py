"""Avvisare il plugin collegato che c'è qualcosa da fare per il suo salone.

Le richieste HTTP (l'assistente vocale che prenota, la dashboard) girano in
gunicorn; i WebSocket del plugin in un processo ASGI a parte. Su PostgreSQL
l'avviso passa con NOTIFY sul canale `treatwell_bridge` (il processo dei
WebSocket fa LISTEN, vedi `listener.py`): niente Redis né code esterne. In
sviluppo con SQLite l'avviso arriva solo nello stesso processo; il consumer
ricontrolla comunque la coda a intervalli, come rete di sicurezza.
"""

import logging

from django.db import connection, transaction

CHANNEL = "treatwell_bridge"

logger = logging.getLogger("youty.treatwell")

# Chi ascolta nello stesso processo (consumer dei WebSocket, test).
_local_listeners: list = []


def add_local_listener(callback) -> None:
    _local_listeners.append(callback)


def remove_local_listener(callback) -> None:
    if callback in _local_listeners:
        _local_listeners.remove(callback)


def _send(salon_id: int) -> None:
    if connection.vendor == "postgresql":
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_notify(%s, %s)", [CHANNEL, str(salon_id)])
        except Exception:  # noqa: BLE001 — l'avviso è un'accelerazione, la coda resta
            logger.exception("Treatwell: NOTIFY non riuscito per il salone %s", salon_id)
    for callback in list(_local_listeners):
        try:
            callback(salon_id)
        except Exception:  # noqa: BLE001
            logger.exception("Treatwell: avviso locale non riuscito")


def notify(salon_id: int) -> None:
    """Avvisa dopo il commit: prima, il plugin leggerebbe una coda non ancora scritta."""
    transaction.on_commit(lambda: _send(salon_id))
