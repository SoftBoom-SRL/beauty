"""Una richiesta mandata due volte si registra una volta sola: un incasso, una prenotazione.

Il wifi del salone cade dopo che il server ha registrato la vendita e prima che
arrivi la risposta. A video c'era «Errore di rete» con il carrello ancora pieno:
la reception ripremeva, e le vendite erano due, con due scarichi di magazzino
(03-17 e 10-03 della revisione del 22/12/2026). Per l'Exclusive Card il secondo
invio era un rinnovo: altri 25 € e un anno in più (11-07). Per la cliente che
prenotava dall'app erano due visite (12-02, `agenda/services/app_booking.py`).

Chi manda la richiesta le dà una chiave (`request_key`) e la ripete finché non sa
com'è andata (nelle due app `sendOnce` di `@youty/shared`). La seconda volta si
ritorna quello che la prima ha registrato.
"""

import datetime as dt
import hashlib
from typing import NamedTuple

from django.db import IntegrityError, transaction
from django.utils import timezone
from ninja.errors import HttpError

from .models import SubmittedRequest

# Per quanto si riconosce una ripetizione: le app smettono di ripetere una chiave
# dopo dieci minuti, qui si tiene largo.
KEEP_DAYS = 7


class Refusals(NamedTuple):
    """I testi del 409, con l'ora del primo invio in `{at}`: `other` se la chiave
    arriva con un'altra richiesta, `undone` se quello che aveva registrato non c'è più."""

    other: str
    undone: str


PAYMENT = Refusals(
    other="L'incasso mandato alle {at} era già stato registrato: controllalo in cassa prima di farne un altro",
    undone="L'incasso mandato alle {at} era stato registrato e poi annullato: se serve, rifallo",
)


def record_once(salon, kind: str, data, write, *, find, refusals=PAYMENT, may_change=()):
    """`write()` una volta sola per la chiave di `data` (uno schema con `request_key`).

    `kind`: che cosa si registra, con l'id dell'oggetto se c'è («top_up:12»).
    `write` registra e ritorna l'oggetto; `find(id)` lo ritrova per la
    ripetizione (None se intanto è stato annullato). `may_change`: i campi che
    possono cambiare da un invio all'altro senza farne un'altra richiesta. Senza
    chiave si registra e basta.
    """
    if not data.request_key:
        return write()
    body = data.model_dump_json(exclude={"request_key", *may_change})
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
            return _already_recorded(salon, data.request_key, fingerprint, find, refusals)
        result = write()
        sent.result_id = result.pk
        sent.save(update_fields=["result_id"])
    return result


def _already_recorded(salon, key: str, fingerprint: str, find, refusals: Refusals):
    sent = SubmittedRequest.objects.get(salon=salon, key=key)
    at = timezone.localtime(sent.created_at).strftime("%H:%M")
    if sent.fingerprint != fingerprint:
        # Dopo l'errore di rete ha cambiato il conto: il primo però era passato.
        raise HttpError(409, refusals.other.format(at=at))
    result = find(sent.result_id)
    if result is None:
        raise HttpError(409, refusals.undone.format(at=at))
    return result


def purge_expired(now=None) -> int:
    """Elimina le chiavi vecchie. La chiama il job `flush_outbox`."""
    limit = (now or timezone.now()) - dt.timedelta(days=KEEP_DAYS)
    deleted, _ = SubmittedRequest.objects.filter(created_at__lt=limit).delete()
    return deleted
