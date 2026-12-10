"""Collegare il plugin Chrome a un salone: codice di 6 cifre in dashboard → chiave del plugin.

Il titolare apre «Collegamento Treatwell» e preme «Collega questo computer»:
la dashboard chiede un codice e lo passa al plugin (con un clic, se il plugin
è installato in quel Chrome, oppure lo si digita nel plugin). Il plugin lo
scambia con la chiave che userà sul WebSocket. Codice e chiave si salvano
solo come impronta; il codice vale 10 minuti e una volta sola.
"""

import datetime as dt
import secrets

from django.db import transaction
from django.utils import timezone

from apps.core.services import log_activity
from apps.integrations.voice import hash_key

from .models import TreatwellConnection

KEY_PREFIX = "ytw_"
CODE_TTL = dt.timedelta(minutes=10)


def connection_for(salon) -> TreatwellConnection:
    conn, _ = TreatwellConnection.objects.get_or_create(salon=salon)
    return conn


def new_code(salon, actor) -> dict:
    """Codice nuovo (il precedente smette di valere). Lo si mostra una volta sola."""
    conn = connection_for(salon)
    # Il codice si cerca fra tutti i saloni: due codici uguali attivi insieme
    # collegherebbero il plugin al salone sbagliato.
    for _ in range(20):
        code = f"{secrets.randbelow(1_000_000):06d}"
        if not TreatwellConnection.objects.exclude(pk=conn.pk).filter(
            pairing_code_hash=hash_key(code), pairing_expires_at__gt=timezone.now()
        ).exists():
            break
    conn.pairing_code_hash = hash_key(code)
    conn.pairing_expires_at = timezone.now() + CODE_TTL
    conn.save(update_fields=["pairing_code_hash", "pairing_expires_at", "updated_at"])
    log_activity(salon, "integration.treatwell", "Codice per collegare il plugin dell'agenda esterna", actor=actor)
    return {"code": code, "expires_at": conn.pairing_expires_at}


def redeem(code: str) -> tuple[TreatwellConnection, str] | None:
    """Scambia un codice valido con la chiave del plugin; None se non vale.

    La chiave precedente smette subito di valere: un solo computer collegato
    per salone, quello che ha usato l'ultimo codice.
    """
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(code) != 6:
        return None
    with transaction.atomic():
        conn = (
            TreatwellConnection.objects.select_for_update()
            .select_related("salon")
            .filter(pairing_code_hash=hash_key(code), pairing_expires_at__gt=timezone.now())
            .first()
        )
        if conn is None:
            return None
        key = KEY_PREFIX + secrets.token_urlsafe(32)
        conn.bridge_key_hash = hash_key(key)
        conn.bridge_key_created_at = timezone.now()
        conn.pairing_code_hash = ""
        conn.pairing_expires_at = None
        conn.last_error = ""
        conn.save(
            update_fields=[
                "bridge_key_hash",
                "bridge_key_created_at",
                "pairing_code_hash",
                "pairing_expires_at",
                "last_error",
                "updated_at",
            ]
        )
        log_activity(conn.salon, "integration.treatwell", "Plugin dell'agenda esterna collegato")
    return conn, key


def authenticate(key: str) -> TreatwellConnection | None:
    if not key or not str(key).startswith(KEY_PREFIX):
        return None
    return (
        TreatwellConnection.objects.select_related("salon")
        .filter(bridge_key_hash=hash_key(str(key)))
        .first()
    )


def check_venue(conn: TreatwellConnection, venue_id) -> str:
    """Il login Treatwell del plugin è quello del salone? "" se sì, altrimenti il motivo.

    Al primo collegamento la venue si fissa; poi un login di un'altra venue (un
    altro salone Treatwell) viene rifiutato, e una venue già collegata a un altro
    salone del portale non si può collegare una seconda volta.
    """
    if not venue_id:
        return ""
    venue_id = int(venue_id)
    if conn.venue_id and conn.venue_id != venue_id:
        return f"Il login del gestionale è di un altro salone (venue {venue_id}, questo salone è collegato alla venue {conn.venue_id})"
    taken = (
        TreatwellConnection.objects.exclude(pk=conn.pk)
        .filter(venue_id=venue_id, bridge_key_hash__isnull=False)
        .select_related("salon")
        .first()
    )
    if taken is not None:
        return f"Questo salone del gestionale è già collegato a un altro salone del portale ({taken.salon.name})"
    if not conn.venue_id:
        conn.venue_id = venue_id
        conn.save(update_fields=["venue_id", "updated_at"])
    return ""


def disconnect(salon, actor) -> None:
    """Scollega il plugin: la chiave smette di valere e le scritture si spengono."""
    conn = TreatwellConnection.objects.filter(salon=salon).first()
    if conn is None:
        return
    conn.bridge_key_hash = None
    conn.bridge_key_created_at = None
    conn.pairing_code_hash = ""
    conn.pairing_expires_at = None
    conn.writes_enabled = False
    conn.online = False
    conn.save()
    log_activity(salon, "integration.treatwell", "Plugin dell'agenda esterna scollegato", actor=actor)
