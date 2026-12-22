"""Un incasso mandato due volte si registra una volta sola.

Il wifi del salone cade dopo che il server ha registrato la vendita e prima che
arrivi la risposta. A video c'era «Errore di rete» con il carrello ancora pieno:
la reception ripremeva, e le vendite erano due, con due scarichi di magazzino
(03-17 e 10-03 della revisione del 22/12/2026). Per l'Exclusive Card il secondo
invio era un rinnovo: altri 25 € e un anno in più (11-07).

La postazione dà una chiave a ogni invio (`request_key`) e la ripete finché non
sa com'è andata (nella dashboard `api/sendOnce.js`). La seconda volta si ritorna
quello che la prima ha registrato.
"""

import datetime as dt
import hashlib

from django.db import IntegrityError, transaction
from django.utils import timezone
from ninja.errors import HttpError

from .models import SubmittedRequest

# Per quanto si riconosce una ripetizione: la dashboard smette di ripetere una
# chiave dopo dieci minuti, qui si tiene largo.
KEEP_DAYS = 7


def record_once(salon, kind: str, data, write, *, find):
    """`write()` una volta sola per la chiave di `data` (uno schema con `request_key`).

    `kind`: che cosa si incassa, con l'id dell'oggetto se c'è («top_up:12»).
    `write` registra e ritorna l'oggetto; `find(id)` lo ritrova per la
    ripetizione (None se intanto è stato annullato). Senza chiave si registra e basta.
    """
    if not data.request_key:
        return write()
    body = data.model_dump_json(exclude={"request_key"})
    fingerprint = hashlib.sha256(f"{kind}|{body}".encode()).hexdigest()
    with transaction.atomic():
        # La chiave si scrive per prima: due invii insieme si mettono in fila
        # qui, sul vincolo unico, e il secondo trova il lavoro del primo finito.
        try:
            with transaction.atomic():
                sent = SubmittedRequest.objects.create(
                    salon=salon, key=data.request_key, kind=kind, fingerprint=fingerprint
                )
        except IntegrityError:
            return _already_recorded(salon, data.request_key, fingerprint, find)
        result = write()
        sent.result_id = result.pk
        sent.save(update_fields=["result_id"])
    return result


def _already_recorded(salon, key: str, fingerprint: str, find):
    sent = SubmittedRequest.objects.get(salon=salon, key=key)
    at = timezone.localtime(sent.created_at).strftime("%H:%M")
    if sent.fingerprint != fingerprint:
        # Dopo l'errore di rete ha cambiato il conto: il primo però era passato.
        raise HttpError(
            409, f"L'incasso mandato alle {at} era già stato registrato: controllalo in cassa prima di farne un altro"
        )
    result = find(sent.result_id)
    if result is None:
        raise HttpError(409, f"L'incasso mandato alle {at} era stato registrato e poi annullato: se serve, rifallo")
    return result


def purge_expired(now=None) -> int:
    """Elimina le chiavi vecchie. La chiama il job `flush_outbox`."""
    limit = (now or timezone.now()) - dt.timedelta(days=KEEP_DAYS)
    deleted, _ = SubmittedRequest.objects.filter(created_at__lt=limit).delete()
    return deleted
