"""Aiuti condivisi dai test di tutte le app.

Solo le funzioni piccole che più app riscrivevano identiche. Niente fabbriche
di dati «intelligenti»: nei dati di prova i dettagli cambiano il comportamento
sotto test (un ruolo chiamato «Manager» viene adottato come ruolo di sistema
da `ensure_default_roles`, un telefono uguale fa scattare il vincolo di
unicità), quindi restano scritti nei test che li usano, o nel `base.py` dei
test di quell'app.

Il package non si chiama `testing.py` né `test_*.py`: il runner di Django
tratta come modulo di test ogni file che corrisponde a `test*.py`, e qui dentro
non ci sono test da eseguire.
"""

import datetime as dt
import json
import re
from contextlib import contextmanager

from django.utils import timezone

from common.auth import StaffContext, create_client_tokens, create_staff_tokens


def aware(day: dt.date, hour: int, minute: int = 0) -> dt.datetime:
    """Data e ora nel fuso del progetto (TIME_ZONE), come le scrive un salone."""
    return timezone.make_aware(dt.datetime.combine(day, dt.time(hour, minute)))


def post_json(client, url, data, **extra):
    """POST con corpo JSON dal client di test di Django."""
    return client.post(url, data=json.dumps(data), content_type="application/json", **extra)


def put_json(client, url, data, **extra):
    """PUT con corpo JSON dal client di test di Django."""
    return client.put(url, data=json.dumps(data), content_type="application/json", **extra)


def bearer(user, salon) -> dict:
    """Header di un membro staff autenticato.

    Conia i token con `create_staff_tokens`, quindi registra anche la sessione
    (una riga di StaffRefreshToken), esattamente come il login.
    """
    return {"HTTP_AUTHORIZATION": f"Bearer {create_staff_tokens(user, salon)['access']}"}


def client_bearer(client) -> dict:
    """Header di una cliente autenticata nella web app."""
    return {"HTTP_AUTHORIZATION": f"Bearer {create_client_tokens(client)['access']}"}


def staff_context(salon, scopes=(), *, is_owner: bool = False, user=None, membership=None) -> StaffContext:
    """Il contesto che l'autenticazione staff mette in `request.auth`.

    Serve ai test che chiamano una vista o un servizio direttamente, senza
    passare dall'HTTP.
    """
    return StaffContext(user=user, salon=salon, membership=membership, scopes=set(scopes), is_owner=is_owner)


_OUTER_JOIN = re.compile(r'LEFT OUTER JOIN ("[^"]+")(?: (?!ON\b)(\w+))?')
_FOR_UPDATE = re.compile(r"\s+FOR(?: NO KEY)? UPDATE(?: OF (?P<of>.+?))?(?: NOWAIT)?(?: SKIP LOCKED)?\s*$")


@contextmanager
def postgres_row_locks():
    """I lock `select_for_update` come li tratta PostgreSQL, sui test che girano su SQLite.

    SQLite ignora FOR UPDATE, quindi una query che PostgreSQL rifiuta passa la
    suite e va in errore solo in produzione: è successo con
    `select_for_update().select_related("client")` su una FK che può essere
    vuota (LEFT OUTER JOIN), che PostgreSQL respinge con «FOR UPDATE cannot be
    applied to the nullable side of an outer join». Qui Django scrive il FOR
    UPDATE come per PostgreSQL; la regola del join esterno si controlla sul
    testo della query, poi il FOR UPDATE si toglie e la query gira su SQLite.
    Con `of=("self",)` (si blocca solo la riga della tabella principale) la
    query è valida.

    Un lock chiesto fuori da una transazione è un errore anche qui. In un
    `TestCase` la transazione c'è sempre (quella del test) e Django non se ne
    accorge nemmeno su PostgreSQL: il dettaglio delle vendite di un'Exclusive
    Card rispondeva 500 in produzione con la suite verde. Vale solo una
    transazione aperta dopo l'inizio del blocco, cioè dal codice provato.
    """
    from unittest import mock

    from django.db import NotSupportedError, connection
    from django.db.transaction import TransactionManagementError

    of_the_test = len(connection.atomic_blocks)

    def check(execute, sql, params, many, context):
        match = _FOR_UPDATE.search(sql) if isinstance(sql, str) else None
        if match:
            if len(connection.atomic_blocks) <= of_the_test:
                raise TransactionManagementError("select_for_update cannot be used outside of a transaction.")
            head = sql[: match.start()]
            nullable = set()
            for table, alias in _OUTER_JOIN.findall(head):
                nullable.update({table, alias} - {""})
            if nullable:
                # Senza OF si bloccano tutte le tabelle della query, anche quelle del join esterno.
                locked = {name.strip() for name in (match.group("of") or "").split(",") if name.strip()}
                if not locked or locked & nullable:
                    raise NotSupportedError("FOR UPDATE cannot be applied to the nullable side of an outer join")
            sql = head
        return execute(sql, params, many, context)

    features = connection.features
    with (
        mock.patch.object(features, "has_select_for_update", True),
        mock.patch.object(features, "has_select_for_update_of", True),
        mock.patch.object(features, "has_select_for_update_nowait", True),
        mock.patch.object(features, "has_select_for_update_skip_locked", True),
        mock.patch.object(features, "has_select_for_no_key_update", True),
        connection.execute_wrapper(check),
    ):
        yield
