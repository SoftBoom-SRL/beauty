"""Caparre pagate che non sono dovute: tornano subito alla cliente, una volta sola.

Un link resta pagabile più a lungo della caparra che chiede. Quando i soldi
arrivano l'appuntamento può non esserci più («Torna indietro»); la caparra può
essere già stata pagata da un altro link, non servire più, o essere salita oltre
quanto è arrivato. Negli ultimi due casi l'evento finiva solo nel registro e i
soldi restavano al salone (02-05 della revisione del 22/12/2026).

Ogni pagamento ha la sua riga nel registro attività: dice perché torna indietro
e com'è andata, e serve a non rimborsarlo due volte. Stripe manda
`payment_intent.succeeded` e `checkout.session.completed` quasi insieme, e ripete
le consegne. Chi decide (deposits.py, stripe_webhooks.py) scrive la riga con
`register`, sotto il lock del salone; `give_back` chiama Stripe a lock rilasciato
e ci scrive l'esito.
"""

import datetime as dt
import logging

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from ninja.errors import HttpError

from apps.core.models import ActivityLog
from apps.core.services import log_activity

from . import stripe_service

logger = logging.getLogger("youty.stripe")

# Perché il pagamento torna indietro: il tipo della riga nel registro.
ORPHAN = "deposit.orphan_payment"
DUPLICATE = "deposit.duplicate_payment"
NOT_DUE = "deposit.payment_ignored"
INSUFFICIENT = "deposit.payment_mismatch"

# Inizio della chiave d'idempotenza del rimborso. Per lo stesso pagamento è sempre
# la stessa: se un primo tentativo era arrivato a Stripe, Stripe lo ridà invece di
# rifarlo (le chiavi valgono 24 ore; dopo, il secondo rimborso di un pagamento già
# rimborsato è rifiutato, e la riga dice di controllare a mano).
_KEYS = {
    ORPHAN: "orphan-deposit",
    DUPLICATE: "duplicate-deposit",
    NOT_DUE: "not-due-deposit",
    INSUFFICIENT: "insufficient-deposit",
}

# `refund_status` della riga prima dell'esito: registrata, e presa da una consegna.
_WAITING = "waiting"
_CLAIMED = "in_progress"
_IN_PROGRESS = "rimborso in corso"

# Una riga presa da più di così è di una consegna morta prima dell'esito (worker
# ucciso): la prima consegna che la trova la riprende. Più fresca, è di una
# consegna ancora al lavoro, e chiamare Stripe insieme a lei con la stessa chiave
# farebbe rifiutare una delle due.
CLAIM_TIMEOUT = dt.timedelta(minutes=10)


def _row(salon, intent_id: str) -> ActivityLog | None:
    """La riga di questo pagamento, se c'è.

    Quelle scritte prima del 22/12/2026 per un pagamento non più richiesto o
    insufficiente non hanno `refund_id`, e non contano: il rimborso non è mai
    stato tentato.
    """
    return ActivityLog.objects.filter(
        salon=salon, type__in=_KEYS, payload__payment_intent_id=intent_id, payload__has_key="refund_id",
    ).order_by("id").first()


def registered(salon, intent_id: str) -> bool:
    """Questo pagamento è già fra quelli da restituire?

    Va chiesto prima di decidere: fra una consegna e l'altra la caparra può
    essere tornata dovuta, e un pagamento già restituito la farebbe risultare
    pagata.
    """
    return _row(salon, intent_id) is not None


def register(
    salon, log_type: str, reason: str, intent_id: str, *,
    cents: int, account: str = "", client_name: str = "", location=None, payload: dict,
) -> None:
    """Scrive una volta sola che il pagamento va restituito. Vuole il lock del salone già preso."""
    if registered(salon, intent_id):
        return
    log_activity(
        salon,
        log_type,
        f"{reason}: {_IN_PROGRESS}" + (f" — {client_name}" if client_name else ""),
        location=location,
        payload={
            **payload,
            "payment_intent_id": intent_id,
            "amount_cents": int(cents or 0),
            "refund_id": "",
            "refund_status": _WAITING,
            "account": account or "",
        },
    )


def _claim_is_stuck(log: ActivityLog, now) -> bool:
    """Vero se la riga è stata presa da più di CLAIM_TIMEOUT.

    L'istante della presa è `claimed_at` nel payload; una riga che non lo ha
    (o lo ha illeggibile) conta dalla sua creazione.
    """
    try:
        claimed_at = parse_datetime(str(log.payload.get("claimed_at") or ""))
    except ValueError:
        claimed_at = None
    if claimed_at is None or timezone.is_naive(claimed_at):
        claimed_at = log.created_at
    return now - claimed_at > CLAIM_TIMEOUT


def _claim(salon, intent_id: str) -> ActivityLog | None:
    """Prende la riga per questa consegna. None se l'esito c'è già.

    503 se la sta restituendo un'altra consegna: con un 200 Stripe dava questa per
    buona e non la ripeteva più, e se quel worker moriva prima dell'esito il
    rimborso non ripartiva. Con il 503 Stripe riprova: troverà l'esito, oppure una
    presa abbastanza vecchia da riprenderla.
    """
    from apps.agenda.services.locking import lock_salon  # lazy

    with transaction.atomic():
        lock_salon(salon)
        log = _row(salon, intent_id)
        if log is None or log.payload.get("refund_status") not in (_WAITING, _CLAIMED):
            return None
        now = timezone.now()
        if log.payload["refund_status"] == _CLAIMED and not _claim_is_stuck(log, now):
            logger.info("Caparra %s: la sta restituendo un'altra consegna, a Stripe si chiede di riprovare", intent_id)
            raise HttpError(503, "Rimborso della caparra in corso: riprova tra poco")
        log.payload = {**log.payload, "refund_status": _CLAIMED, "claimed_at": now.isoformat()}
        log.save(update_fields=["payload"])
        return log


def give_back(salon, intent_id: str) -> None:
    """Rimborsa per intero un pagamento registrato e ne scrive l'esito sulla riga.

    Fuori da ogni transazione: con il lock tenuto durante la chiamata, una
    risposta lenta di Stripe fermava l'agenda del salone per tutto quel tempo.
    L'esito si scrive anche se la chiamata esplode (worker fermato, per esempio):
    la riga non resta «in corso» per sempre, e dice di controllare a mano.
    """
    log = _claim(salon, intent_id)
    if log is None:
        return
    refund = None
    try:
        refund = stripe_service.refund_payment_intent(
            salon,
            intent_id,
            idempotency_key=f"{_KEYS[log.type]}-{salon.id}-{intent_id}",
            account=log.payload.get("account") or "",  # quello su cui sono arrivati i soldi
        )
    finally:
        status = (refund or {}).get("status") or ""
        if refund is None:
            outcome = "da rimborsare a mano su Stripe"
        elif status in ("pending", "requires_action"):
            outcome = _IN_PROGRESS
        else:
            outcome = "rimborsata"
        log.summary = log.summary.replace(_IN_PROGRESS, outcome)
        # L'istante della presa serve solo finché è «in corso».
        log.payload = {
            **{key: value for key, value in log.payload.items() if key != "claimed_at"},
            "refund_id": (refund or {}).get("id", ""),
            "refund_status": status,
        }
        log.save(update_fields=["summary", "payload"])
