"""Rettifiche di cassa del titolare: i pagamenti di una vendita chiusa e i movimenti manuali.

Un incasso battuto in contanti e pagato con la carta restava sbagliato per
sempre nei totali per metodo, e l'unica strada era annullare il conto e
rifarlo da capo (`voiding.void_sale`), con la visita riaperta e i punti fedeltà
tolti e ridati. Allo stesso modo un fondo cassa mancante o una spesa pagata
con i contanti del cassetto non avevano un posto, e la cassa del giorno non
tornava con il cassetto. Qui il titolare (solo lui: `require_owner`
nell'endpoint) può:

- `correct_payments`: cambiare il metodo dei pagamenti di una vendita chiusa
  o la loro ripartizione fra metodi, a parità di totale incassato e nello
  stesso giorno di cassa. Venduto, dovuto, abbuono e incasso del giorno non
  cambiano: cambiano solo i totali per metodo.
- `record_cash_movement`: scrivere un movimento di cassa manuale
  (`CashAdjustment`), che entra nella cassa del suo giorno come «Rettifiche».

Ogni rettifica lascia una riga in `CashCorrection` con la fotografia di prima
e di dopo, chi e perché, più la riga del registro attività. Il registro non si
modifica né si cancella da nessuna API: un errore si corregge con un'altra
rettifica.
"""

import datetime as dt
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.services import log_activity
from common.money import CENT

from .models import CashAdjustment, CashCorrection, Payment, Sale
from .voiding import _from_shop_order

# I metodi che una rettifica può toccare: denaro contato dalla cassa. I
# pagamenti con gift card hanno scalato il saldo di una carta (cambiarli
# lascerebbe la carta scalata per un pagamento che non c'è più) e restano come
# sono; non si possono nemmeno introdurre con una rettifica.
EDITABLE_METHODS = (
    Payment.Method.CASH, Payment.Method.CARD, Payment.Method.TRANSFER, Payment.Method.OTHER,
)
# Un motivo di poche lettere («x», «ok») non spiega niente a chi controllerà i conti.
MIN_REASON = 3
# I metodi come li legge chi apre il registro attività (la riga è in italiano).
METHOD_LABELS = {"cash": "contanti", "card": "carta", "transfer": "bonifico", "other": "altro"}


def correction_blocker(sale: Sale) -> str:
    """Perché i pagamenti della vendita non si possono rettificare dalla cassa; "" se si può.

    La caparra e l'addebito di un no-show sono pagamenti online con Stripe (o
    caparre il cui metodo decide come tornano i rimborsi, `deposits.
    sync_deposit_refunds`): si toccano solo dai rimborsi dell'appuntamento.
    Lo stesso per la vendita di un ordine del negozio online: è pagata con la
    carta su Stripe, e da qui diventava «contanti» un incasso che nel cassetto
    non è mai entrato, mentre il rimborso dell'ordine torna comunque sulla carta.
    """
    if _from_shop_order(sale):
        return "È un ordine del negozio online pagato con carta (Stripe): i pagamenti non si rettificano"
    if sale.deposit_appointment_id is not None:
        return "È la caparra di un appuntamento: si gestisce dall'appuntamento e dai suoi rimborsi"
    if sale.kind == Sale.Kind.POS and sale.appointment_id is not None:
        return "È l'addebito con carta di un no-show (Stripe): si gestisce dai rimborsi"
    if not any(p.method in EDITABLE_METHODS for p in sale.payments.all()):
        return "Il conto non ha pagamenti in contanti, carta, bonifico o altro da rettificare"
    return ""


def _clean_reason(reason: str) -> str:
    reason = (reason or "").strip()
    if len(reason) < MIN_REASON:
        raise HttpError(422, "Scrivi il motivo della rettifica")
    return reason


def _actor_name(actor) -> str:
    if actor is None:
        return ""
    return ((actor.get_full_name() or actor.email) or "")[:120]


def _snapshot(payment: Payment) -> dict:
    return {
        "id": payment.id,
        "method": payment.method,
        "amount": str(payment.amount),
        "at": payment.created_at.isoformat(),
    }


def _describe(rows) -> str:
    """«contanti € 60.00, carta € 40.00»: i pagamenti in una riga del registro attività."""
    return ", ".join(f"{METHOD_LABELS.get(row['method'], row['method'])} € {row['amount']}" for row in rows)


def _by_method(rows) -> dict:
    """{metodo: totale} di righe {method, amount}: per capire se la rettifica cambia qualcosa."""
    totals: dict[str, Decimal] = {}
    for row in rows:
        totals[row["method"]] = totals.get(row["method"], Decimal("0.00")) + Decimal(str(row["amount"]))
    return {k: v for k, v in totals.items() if v != 0}


def _new_parts(parts: list[dict]) -> list[dict]:
    """Le righe nuove {method, amount}: metodi di cassa, importi positivi, un metodo per riga."""
    merged: dict[str, Decimal] = {}
    for part in parts:
        method = part.get("method")
        if method not in EDITABLE_METHODS:
            raise HttpError(422, "Metodo non ammesso in una rettifica: contanti, carta, bonifico o altro")
        amount = Decimal(str(part.get("amount") or 0)).quantize(CENT)
        if amount <= 0:
            raise HttpError(422, "Ogni pagamento della rettifica deve avere un importo positivo")
        # Due righe con lo stesso metodo sono un pagamento solo: la cassa li somma comunque.
        merged[method] = merged.get(method, Decimal("0.00")) + amount
    if not merged:
        raise HttpError(422, "Indica i pagamenti corretti")
    return [{"method": method, "amount": amount} for method, amount in merged.items()]


def correct_payments(
    salon, sale_id: int, *, payments: list[dict], reason: str, payment_ids: list[int] | None = None, actor=None
) -> Sale:
    """Rettifica metodo o ripartizione dei pagamenti di una vendita, a parità di totale.

    `payment_ids` sono i pagamenti da sostituire (di serie: tutti quelli in
    contanti, carta, bonifico o altro); devono essere arrivati nello stesso
    giorno del salone, perché le righe nuove prendono il loro istante e la
    cassa di ogni giorno deve restare quella che era. `payments` sono le righe
    nuove [{method, amount}] e devono sommare esattamente quanto quelle
    sostituite: venduto, dovuto e incasso non cambiano, solo i totali per
    metodo. Le righe esistenti si riscrivono nell'ordine (stessi id per un
    cambio di metodo), le mancanti si aggiungono, quelle in più si tolgono:
    la fotografia di prima resta nel registro (`CashCorrection.before`).

    404 se la vendita non è del salone; 422 con il motivo se non si può.
    """
    from apps.agenda.services.locking import lock_salon  # lazy: lo stesso ordine dei lock della cassa

    reason = _clean_reason(reason)
    parts = _new_parts(payments)
    with transaction.atomic():
        lock_salon(salon)
        sale = Sale.objects.select_for_update().filter(pk=sale_id, salon=salon).first()
        if sale is None:
            raise HttpError(404, "Vendita non trovata")
        blocker = correction_blocker(sale)
        if blocker:
            raise HttpError(422, blocker)
        editable = [p for p in sale.payments.order_by("created_at", "id") if p.method in EDITABLE_METHODS]
        if payment_ids:
            wanted = set(payment_ids)
            chosen = [p for p in editable if p.id in wanted]
            if len(chosen) != len(wanted):
                raise HttpError(422, "Uno dei pagamenti indicati non è di questa vendita o non si può rettificare")
        else:
            chosen = editable
        days = {timezone.localdate(p.created_at) for p in chosen}
        if len(days) > 1:
            raise HttpError(
                422, "I pagamenti di questo conto sono arrivati in giorni diversi: rettificali un giorno alla volta"
            )
        if len({p.location_id for p in chosen}) > 1:
            # Le righe nuove prendono la sede della prima: il saldo pagato a Prati
            # di un conto di Africano cambierebbe cassa insieme al metodo.
            raise HttpError(
                422, "I pagamenti di questo conto sono entrati nelle casse di sedi diverse: rettificane una alla volta"
            )
        old_total = sum((p.amount for p in chosen), Decimal("0.00"))
        new_total = sum((part["amount"] for part in parts), Decimal("0.00"))
        if new_total != old_total:
            raise HttpError(
                422, f"La rettifica deve lasciare invariato il totale incassato (€ {old_total.quantize(CENT)})"
            )
        before = [_snapshot(p) for p in chosen]
        if _by_method(before) == _by_method(parts):
            raise HttpError(422, "I pagamenti sono già così: nessuna rettifica da registrare")

        at, location_id = chosen[0].created_at, chosen[0].location_id
        kept = []
        for payment, part in zip(chosen, parts):
            payment.method = part["method"]
            payment.amount = part["amount"]
            payment.save(update_fields=["method", "amount"])
            kept.append(payment)
        for part in parts[len(chosen):]:
            kept.append(Payment.objects.create(
                sale=sale, method=part["method"], amount=part["amount"], created_at=at, location_id=location_id,
            ))
        surplus = [p.id for p in chosen[len(parts):]]
        if surplus:
            Payment.objects.filter(pk__in=surplus).delete()

        day = days.pop().isoformat()
        after = [_snapshot(p) for p in kept]
        CashCorrection.objects.create(
            salon=salon,
            kind=CashCorrection.Kind.PAYMENTS,
            sale=sale,
            before={"sale_id": sale.id, "day": day, "payments": before},
            after={"sale_id": sale.id, "day": day, "payments": after},
            reason=reason,
            actor=actor if (actor is not None and getattr(actor, "pk", None)) else None,
            actor_name=_actor_name(actor),
        )
        log_activity(
            salon,
            "sale.payments_corrected",
            f"Pagamenti della vendita #{sale.id} rettificati: {_describe(before)} → {_describe(after)}",
            actor=actor,
            location=sale.location_id,
            payload={
                "sale_id": sale.id,
                "day": day,
                "before": before,
                "after": after,
                "reason": reason,
            },
        )
    return sale


def record_cash_movement(
    salon, *, amount, method: str, reason: str, day: dt.date | None = None, location=None, actor=None
) -> CashAdjustment:
    """Scrive un movimento di cassa manuale nel giorno `day` (di serie oggi, nel fuso del salone).

    `amount` positivo è denaro entrato, negativo denaro uscito; zero non è un
    movimento. Il giorno può essere passato (la cassa di ieri che non tornava)
    ma non futuro: la cassa di domani non esiste ancora.
    """
    reason = _clean_reason(reason)
    amount = Decimal(str(amount or 0)).quantize(CENT)
    if amount == 0:
        raise HttpError(422, "L'importo del movimento non può essere zero")
    if method not in EDITABLE_METHODS:
        raise HttpError(422, "Metodo non ammesso in un movimento di cassa: contanti, carta, bonifico o altro")
    today = timezone.localdate()
    day = day or today
    if day > today:
        raise HttpError(422, "Non si registra un movimento di cassa in un giorno futuro")
    with transaction.atomic():
        movement = CashAdjustment.objects.create(
            salon=salon,
            location=location,
            day=day,
            amount=amount,
            method=method,
            reason=reason,
            created_by=actor if (actor is not None and getattr(actor, "pk", None)) else None,
        )
        after = {
            "adjustment_id": movement.id,
            "day": day.isoformat(),
            "amount": str(amount),
            "method": method,
            "location_id": movement.location_id,
        }
        CashCorrection.objects.create(
            salon=salon,
            kind=CashCorrection.Kind.MOVEMENT,
            adjustment=movement,
            after=after,
            reason=reason,
            actor=movement.created_by,
            actor_name=_actor_name(actor),
        )
        sign = "entrata" if amount > 0 else "uscita"
        log_activity(
            salon,
            "sale.cash_movement",
            f"Movimento di cassa del {day.strftime('%d/%m/%Y')}: {sign} € {abs(amount)} "
            f"({METHOD_LABELS.get(method, method)}) — {reason}",
            actor=actor,
            location=location,
            payload={**after, "reason": reason},
        )
    return movement
