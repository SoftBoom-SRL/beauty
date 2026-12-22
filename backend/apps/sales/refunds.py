"""Rimborso di una vendita in un giorno di cassa successivo: la vendita resta, il denaro esce oggi.

Annullare la vendita (`voiding.void_sale`) la cancella con i suoi pagamenti:
va bene il giorno stesso, quando il conto si rifà da capo, ma un rimborso
arrivato dieci giorni dopo riscriveva la cassa del giorno del pagamento e il
mese già chiuso, e il giorno del rimborso non mostrava nessuna uscita. Qui la
vendita resta dov'è e nasce un `SaleRefund` con la data di adesso, che la cassa
del giorno (`reports.cash_movements`, `reports.day_register`) e gli insight
contano come denaro uscito. Il resto è come l'annullo: la merce torna a
magazzino e i punti fedeltà accreditati dalla vendita si tolgono.

Lo usa il negozio online (`shop.orders`) per gli ordini rimborsati in un giorno
diverso da quello del pagamento. Un rimborso PARZIALE, che si può fare solo dalla
dashboard di Stripe, esce dalla cassa allo stesso modo ma non tocca merce e
punti (`sync_partial_refunds`). Così anche quello di un addebito no-show, che dal
gestionale non si rimborsa (`record_no_show_refund`).
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.services import log_activity
from common.money import CENT, from_cents

from .models import Payment, Sale, SaleRefund


def same_cash_day(sale: Sale, now=None) -> bool:
    """La vendita è del giorno di cassa di adesso (nel fuso del salone): lì si annulla, non si rimborsa."""
    now = now or timezone.now()
    return timezone.localdate(sale.created_at) == timezone.localdate(now)


def partial_refunds(salon, key: str):
    """I `SaleRefund` dei rimborsi parziali di `key` (la chiave del rimborso intero)."""
    return SaleRefund.objects.filter(salon=salon, key__startswith=f"{key}:")


def sync_partial_refunds(sale: Sale, moves: dict[str, int], *, key: str, method: str, reason: str) -> None:
    """Allinea i rimborsi parziali della vendita a quelli riusciti (`moves`: {id: centesimi}).

    Una riga per rimborso, con la data in cui arriva. Uno che smette di
    risultare riuscito (Stripe lo fallisce dopo) perde la sua, come per le
    caparre (`deposits.sync_deposit_refunds`). La merce e i punti restano come
    sono: che cosa sia rientrato Stripe non lo dice.
    """
    existing = {row.key: row for row in partial_refunds(sale.salon, key)}
    for refund_id, cents in moves.items():
        amount = from_cents(cents)
        row = existing.pop(f"{key}:{refund_id}", None)
        if row is None:
            SaleRefund.objects.create(
                salon=sale.salon, sale=sale, location_id=sale.location_id, key=f"{key}:{refund_id}",
                amount=amount, method=method, reason=(reason or "")[:300],
            )
        elif row.amount != amount:
            row.amount = amount
            row.save(update_fields=["amount"])
    for row in existing.values():
        row.delete()


def sync_no_show_refunds(appointment) -> None:
    """Allinea la cassa ai rimborsi dell'addebito no-show di questa visita."""
    from apps.agenda.services.refund_ledger import _refund_moves  # lazy

    sale = Sale.objects.filter(appointment=appointment, kind=Sale.Kind.POS).first()
    if sale is not None:
        sync_partial_refunds(
            sale, _refund_moves(appointment.no_show_refunds), key=f"no_show:{appointment.id}",
            method=Payment.Method.CARD, reason="Rimborso dell'addebito no-show",
        )


def record_no_show_refund(appointment, *, refund_id: str, cents: int, status: str, floor_cents: int) -> None:
    """Scrive quello che Stripe dice di un rimborso dell'addebito no-show.

    I soldi tornati alla cliente restavano negli incassi, e il registro non diceva
    niente (02-08 della revisione del 22/12/2026). Gli eventi si contano come
    quelli della caparra: uno per rimborso, senza farsi riportare indietro da uno
    vecchio.
    """
    from apps.agenda.services.locking import _lock_row  # lazy
    from apps.agenda.services.refund_ledger import _refunds_done_cents, _with_refund  # lazy

    with transaction.atomic():
        _lock_row(appointment)
        before = appointment.no_show_refunds or {}
        refunds, _outdated = _with_refund(
            before, refund_id=refund_id, cents=cents, status=status, floor_cents=floor_cents,
        )
        if refunds == before:
            return
        appointment.no_show_refunds = refunds
        appointment.save(update_fields=["no_show_refunds", "updated_at"])
        sync_no_show_refunds(appointment)
        done = _refunds_done_cents(refunds)
        if done == _refunds_done_cents(before):
            return
        log_activity(
            appointment.salon,
            "sale.no_show_refunded",
            f"Addebito no-show: restituiti in tutto € {from_cents(done)} — {appointment.client.full_name}",
            location=appointment.location_id,
            payload={
                "appointment_id": appointment.id,
                "payment_intent_id": appointment.no_show_payment_intent_id,
                "refunded": str(from_cents(done)),
                "refund_id": refund_id,
            },
        )


def refund_sale(salon, sale_id: int, *, amount, method: str, key: str, reason: str, actor=None) -> SaleRefund:
    """Registra il rimborso di `amount` sulla vendita `sale_id`, oggi, senza toccare la vendita.

    Rimette a magazzino quello che la vendita aveva scaricato e toglie i punti
    fedeltà che aveva dato, come l'annullo. `key` (unica per salone) rende la
    chiamata ripetibile: la seconda ritorna il rimborso già scritto e non fa
    altro. 404 se la vendita non c'è, 422 per un importo non valido o più alto
    di quanto la vendita ha incassato.
    """
    from apps.agenda.services.locking import lock_salon  # lazy
    from apps.marketing.loyalty import reverse_loyalty  # lazy

    from .voiding import _restock

    amount = Decimal(str(amount or 0)).quantize(CENT)
    if amount <= 0:
        raise HttpError(422, "Importo del rimborso non valido")
    with transaction.atomic():
        # Lo stesso ordine dell'annullo: prima il salone, poi la riga della vendita.
        lock_salon(salon)
        sale = (
            Sale.objects.select_for_update(of=("self",))
            .select_related("client")
            .filter(pk=sale_id, salon=salon)
            .first()
        )
        if sale is None:
            raise HttpError(404, "Vendita non trovata")
        done = SaleRefund.objects.filter(salon=salon, key=key).first()
        if done is not None:
            return done
        paid = sum((p.amount for p in sale.payments.all()), Decimal("0.00"))
        if amount > paid:
            raise HttpError(422, f"Il rimborso supera quanto incassato con la vendita (€ {paid})")
        _restock(sale, actor, reason=reason or f"Rimborso vendita #{sale.id}")
        reverse_loyalty(sale)
        refund = SaleRefund.objects.create(
            salon=salon, sale=sale, location_id=sale.location_id, key=key, amount=amount,
            method=method, reason=(reason or "")[:300], created_by=actor,
        )
        client_label = f" — {sale.client.full_name}" if sale.client else ""
        log_activity(
            salon,
            "sale.refunded",
            f"Rimborso della vendita #{sale.id} € {amount}{client_label}",
            actor=actor,
            location=sale.location,
            payload={
                "sale_id": sale.id,
                "refund_id": refund.id,
                "amount": str(amount),
                "method": method,
                "reason": refund.reason,
                "sale_created_at": sale.created_at.isoformat(),
                "client_id": sale.client_id,
            },
        )
    return refund
