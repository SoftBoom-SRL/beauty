"""Lista nera: le clienti che il salone non vuole più far prenotare da sole.

Chi salta gli appuntamenti senza avvisare, chi è stata scortese: il salone la
segna e da quel momento l'app e l'assistente vocale non le prendono più
prenotazioni né iscrizioni alla lista d'attesa, e gli annunci dei posti liberi
non la cercano. Alla cliente non si dice mai «lista nera»: riceve un invito
neutro a contattare il salone (`BOOKING_BLOCKED_MESSAGE`).

Lo staff invece resta libero: vede il segno rosso (scheda, blocco in agenda)
e, se vuole, la prenota lo stesso dopo una conferma della dashboard. Bloccare
la reception vorrebbe dire costringerla a togliere e rimettere il segno per
ogni eccezione.

Una scheda senza `blacklisted_at` (tutte quelle che esistevano prima) si
comporta esattamente come prima.
"""

from django.db import transaction
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.services import log_activity

from .models import Client

# Il messaggio che vede la cliente (app) o sente (assistente vocale): neutro, di
# proposito. Non deve far capire che la scheda è segnata.
BOOKING_BLOCKED_MESSAGE = "Per prenotare contatta il salone"
MAX_REASON = 255


def is_blacklisted(client) -> bool:
    return bool(client is not None and getattr(client, "blacklisted_at", None))


def ensure_can_self_book(client) -> None:
    """403 col messaggio neutro se la cliente è in lista nera (app, lista d'attesa).

    Vale per ciò che la cliente fa DA SOLA; i gesti dello staff non passano di qui.
    """
    if is_blacklisted(client):
        raise HttpError(403, BOOKING_BLOCKED_MESSAGE)


def set_blacklist(ctx, client: Client, reason: str = "") -> Client:
    """Mette la cliente in lista nera (o ne aggiorna il motivo); ritorna la scheda riletta.

    Riletta sotto lock e scritta colonna per colonna: un salvataggio completo
    riporterebbe indietro consensi e dati Stripe cambiati nel frattempo (C15).
    Se era già in lista nera resta la data di allora: cambia solo il motivo.
    """
    reason = (reason or "").strip()[:MAX_REASON]
    with transaction.atomic():
        client = Client.objects.select_for_update().get(pk=client.pk)
        changed = []
        if client.blacklisted_at is None:
            client.blacklisted_at = timezone.now()
            client.blacklisted_by = ctx.user if getattr(ctx.user, "pk", None) else None
            changed += ["blacklisted_at", "blacklisted_by"]
        if client.blacklist_reason != reason:
            client.blacklist_reason = reason
            changed.append("blacklist_reason")
        if not changed:
            return client
        client.save(update_fields=changed)
        # `client.updated` e non un tipo nuovo: la lista e la scheda aperte
        # sulle altre postazioni si rileggono già con quello.
        log_activity(
            ctx.salon,
            "client.updated",
            f"{client.full_name} in lista nera" + (f": {reason}" if reason else ""),
            actor=ctx.user,
            payload={"client_id": client.id, "fields": changed, "blacklisted": True},
        )
    return client


def clear_blacklist(ctx, client: Client) -> Client:
    """Toglie la cliente dalla lista nera; ritorna la scheda riletta. Già fuori: niente."""
    with transaction.atomic():
        client = Client.objects.select_for_update().get(pk=client.pk)
        if client.blacklisted_at is None and not client.blacklist_reason:
            return client
        client.blacklisted_at = None
        client.blacklisted_by = None
        client.blacklist_reason = ""
        client.save(update_fields=["blacklisted_at", "blacklisted_by", "blacklist_reason"])
        log_activity(
            ctx.salon,
            "client.updated",
            f"{client.full_name} tolta dalla lista nera",
            actor=ctx.user,
            payload={
                "client_id": client.id,
                "fields": ["blacklisted_at", "blacklisted_by", "blacklist_reason"],
                "blacklisted": False,
            },
        )
    return client


def blacklist_new_client(client: Client, *, since, reason: str) -> None:
    """Segna in lista nera una scheda APPENA creata da un canale esterno (Treatwell).

    Solo per schede nate in quell'import: una cliente che il salone ha già in
    rubrica la decide il salone, e un segno arrivato da fuori non la cambia.
    """
    client.blacklisted_at = since or timezone.now()
    client.blacklist_reason = (reason or "")[:MAX_REASON]
    client.save(update_fields=["blacklisted_at", "blacklist_reason"])
    log_activity(
        client.salon,
        "client.updated",
        f"{client.full_name} in lista nera ({client.blacklist_reason})",
        payload={"client_id": client.id, "fields": ["blacklisted_at", "blacklist_reason"], "blacklisted": True},
    )
