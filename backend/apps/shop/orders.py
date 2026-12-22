"""Ordini del negozio online: carrello → ordine → link di pagamento, stati, annullo e rimborso.

Il pagamento lo conferma solo Stripe (payments.py): qui l'ordine nasce «in
attesa di pagamento», con le righe al prezzo del momento e i pezzi tenuti
finché il link è aperto (`services.reserved_qty`). Nessuna vendita e nessuno
scarico di magazzino finché i soldi non sono arrivati.

Lock: sempre prima il salone (`agenda.services.locking.lock_salon`, lo stesso
di cassa e annullo vendite), poi la riga dell'ordine, poi i prodotti.
"""

import logging
from decimal import Decimal

from django.db import DatabaseError, transaction
from django.db.models import Max, Q
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.services import default_location, log_activity
from common.money import CENT, from_cents, to_cents

from . import services
from .models import ShopListing, ShopOrder, ShopOrderLine
from .notify import emit_order_event

logger = logging.getLogger(__name__)

# Il minimo che Stripe accetta per un pagamento in euro.
MIN_ONLINE_TOTAL = Decimal("0.50")

# Stati in cui i soldi sono arrivati e l'ordine è ancora in piedi.
PAID_STATES = (
    ShopOrder.Status.PAID,
    ShopOrder.Status.READY,
    ShopOrder.Status.SHIPPED,
    ShopOrder.Status.COMPLETED,
)
# Rimborsi che valgono come «fatto» (pending: Stripe ci sta lavorando).
REFUND_DONE = ("succeeded", "pending", "requires_action")
# La voce di `stripe_refunds` di un pagamento che Stripe dice già restituito,
# senza dire con quale rimborso (vedi `stripe_service.refund_shop_order`).
ALREADY_REFUNDED = "già-restituito"
# Da quali stati si arriva a ciascuno stato che il salone può dare a mano.
TRANSITIONS = {
    ShopOrder.Status.READY: (ShopOrder.Status.PAID,),
    ShopOrder.Status.SHIPPED: (ShopOrder.Status.PAID, ShopOrder.Status.READY),
    ShopOrder.Status.COMPLETED: (ShopOrder.Status.PAID, ShopOrder.Status.READY, ShopOrder.Status.SHIPPED),
}
STATUS_EVENTS = {
    ShopOrder.Status.READY: "shop.order_ready",
    ShopOrder.Status.SHIPPED: "shop.order_shipped",
}
STATUS_LOG = {
    ShopOrder.Status.READY: "pronto",
    ShopOrder.Status.SHIPPED: "spedito",
    ShopOrder.Status.COMPLETED: "completato",
}


def _lock_salon(salon) -> None:
    from apps.agenda.services.locking import lock_salon  # lazy

    lock_salon(salon)


def shipping_cost_for(shop_settings, fulfilment: str, subtotal: Decimal) -> Decimal:
    """Costo di spedizione dell'ordine: zero col ritiro, zero oltre la soglia della spedizione gratuita."""
    if fulfilment != ShopOrder.Fulfilment.SHIPPING:
        return Decimal("0.00")
    threshold = shop_settings.free_shipping_over
    if threshold is not None and subtotal >= threshold:
        return Decimal("0.00")
    return Decimal(shop_settings.shipping_cost or 0).quantize(CENT)


def _merged_lines(lines: list[dict]) -> dict[int, int]:
    """{listing_id: qty} dal carrello, con le righe dello stesso prodotto sommate."""
    merged: dict[int, int] = {}
    for line in lines or []:
        listing_id = int(line.get("listing_id") or 0)
        qty = int(line.get("qty") or 0)
        if listing_id <= 0 or qty <= 0:
            raise HttpError(422, "Riga del carrello non valida")
        merged[listing_id] = merged.get(listing_id, 0) + qty
    if not merged:
        raise HttpError(422, "Il carrello è vuoto")
    if len(merged) > services.MAX_ORDER_LINES:
        raise HttpError(422, f"Al massimo {services.MAX_ORDER_LINES} prodotti diversi per ordine")
    for qty in merged.values():
        if qty > services.MAX_LINE_QTY:
            raise HttpError(422, f"Al massimo {services.MAX_LINE_QTY} pezzi per prodotto")
    return merged


def _shipping_fields(fulfilment: str, shipping: dict | None) -> dict:
    if fulfilment != ShopOrder.Fulfilment.SHIPPING:
        return {}
    shipping = shipping or {}
    fields = {
        "shipping_name": (shipping.get("name") or "").strip(),
        "shipping_address": (shipping.get("address") or "").strip(),
        "shipping_zip": (shipping.get("zip") or "").strip(),
        "shipping_city": (shipping.get("city") or "").strip(),
        "shipping_province": (shipping.get("province") or "").strip(),
        "shipping_phone": (shipping.get("phone") or "").strip(),
    }
    if not (fields["shipping_name"] and fields["shipping_address"] and fields["shipping_zip"] and fields["shipping_city"]):
        raise HttpError(422, "Per la spedizione servono nome, indirizzo, CAP e città")
    return fields


def _already_completed(salon, client) -> list[int]:
    """Gli ordini in attesa che la cliente ha già pagato su Stripe: non si sostituiscono.

    L'evento del pagamento può tardare (un deploy, un ritentativo). L'ordine
    risultava ancora in attesa: comprando altro finiva «sostituito», e
    all'arrivo dell'evento l'acquisto di prima si rimborsava da solo (02-04 della
    revisione del 22/12/2026). Fuori dalla transazione, come ogni chiamata a Stripe.
    """
    from .payments import settle_completed_session

    pending = ShopOrder.objects.select_related("salon").filter(
        salon=salon, client=client, status=ShopOrder.Status.PENDING_PAYMENT, paid_at__isnull=True
    )
    return [order.pk for order in pending.exclude(stripe_session_id="") if settle_completed_session(order)]


def _replace_pending(salon, client, now, *, keep=()) -> list[ShopOrder]:
    """Chiude gli ordini ancora da pagare della cliente: li sostituisce quello che nasce adesso.

    La cliente che dalla pagina di Stripe torna indietro e riprova restava
    bloccata dal suo stesso ordine in attesa: i pezzi glieli teneva lui, e con
    l'ultimo pezzo in magazzino il prodotto le risultava esaurito per mezz'ora.
    Con più pezzi nasceva un secondo ordine, e in «I miei ordini» restavano due
    link pagabili (rilievo 24). Il carrello è uno solo: l'ordine nuovo prende il
    posto di quelli vecchi, che smettono di tenere i pezzi. Dentro la
    transazione dell'ordine nuovo: se quello non nasce (409, 422) i vecchi
    restano come sono. Sotto il lock del salone, già preso da chi chiama.
    `keep`: quelli che la cliente ha già pagato (`_already_completed`).
    """
    if client is None:
        return []
    pending = list(
        ShopOrder.objects.select_for_update()
        .filter(salon=salon, client=client, status=ShopOrder.Status.PENDING_PAYMENT, paid_at__isnull=True)
        .exclude(pk__in=keep)
        .order_by("id")
    )
    if pending:
        ShopOrder.objects.filter(pk__in=[o.pk for o in pending]).update(
            status=ShopOrder.Status.CANCELLED, cancel_reason="replaced", cancelled_at=now, updated_at=now,
        )
    return pending


def create_order(salon, client, *, lines: list[dict], fulfilment: str, shipping: dict | None = None,
                 notes: str = "", lang: str = "it") -> ShopOrder:
    """Ordine «in attesa di pagamento» dal carrello della cliente, con i pezzi tenuti.

    404 se il negozio è chiuso; 422 per un carrello o un indirizzo non validi;
    409 se un prodotto non è più in vendita o non ce n'è abbastanza (il
    messaggio dice quanti ne restano). I prezzi sono quelli di adesso: il
    carrello della web app è solo una proposta. Gli ordini della cliente
    ancora da pagare si chiudono («replaced») e il loro link su Stripe scade
    (`_replace_pending`); quelli che ha già pagato restano (`_already_completed`).
    """
    shop_settings = services.require_open(salon)
    if fulfilment not in ShopOrder.Fulfilment.values:
        raise HttpError(422, "Modo di consegna non valido")
    if fulfilment == ShopOrder.Fulfilment.PICKUP and not shop_settings.pickup_enabled:
        raise HttpError(422, "Il ritiro in salone non è disponibile")
    if fulfilment == ShopOrder.Fulfilment.SHIPPING and not shop_settings.shipping_enabled:
        raise HttpError(422, "La spedizione non è disponibile")
    wanted = _merged_lines(lines)
    shipping_fields = _shipping_fields(fulfilment, shipping)
    from apps.sales.stripe_service import SHOP_CHECKOUT_LIFETIME  # lazy

    completed = _already_completed(salon, client) if client is not None else []
    now = timezone.now()
    with transaction.atomic():
        # Il lock del salone serializza la numerazione e il conteggio dei pezzi
        # tenuti: due clienti che ordinano l'ultimo pezzo nello stesso istante
        # non lo prendono tutte e due.
        _lock_salon(salon)
        listings = {
            listing.id: listing
            for listing in ShopListing.objects.filter(
                salon=salon, id__in=list(wanted), active=True, product__active=True,
            ).select_related("product")
            if listing.product.usage != "internal"
        }
        if set(wanted) - set(listings):
            raise HttpError(409, "Un prodotto del carrello non è più in vendita: aggiorna il carrello")
        # Prima di contare i pezzi tenuti: quelli dei suoi ordini vecchi tornano suoi.
        replaced = _replace_pending(salon, client, now, keep=completed)
        reserved = services.reserved_qty(salon, now=now)
        prepared = []
        subtotal = Decimal("0.00")
        for listing_id, qty in wanted.items():
            listing = listings[listing_id]
            product = listing.product
            name = listing.title_it or product.name
            left = services.available_qty(product, reserved)
            if qty > left:
                if left <= 0:
                    raise HttpError(409, f"«{name}» è esaurito: toglilo dal carrello")
                raise HttpError(409, f"«{name}»: ne restano {left}")
            unit_price = Decimal(listing.price or 0).quantize(CENT)
            if unit_price <= 0:
                raise HttpError(409, f"«{name}» non ha un prezzo: non si può ordinare")
            amount = (unit_price * qty).quantize(CENT)
            subtotal += amount
            prepared.append((listing, product, name, qty, unit_price, amount))
        shipping_cost = shipping_cost_for(shop_settings, fulfilment, subtotal)
        total = subtotal + shipping_cost
        if total < MIN_ONLINE_TOTAL:
            raise HttpError(422, f"L'importo minimo per pagare online è € {MIN_ONLINE_TOTAL}")
        number = (ShopOrder.objects.filter(salon=salon).aggregate(m=Max("number"))["m"] or 0) + 1
        order = ShopOrder.objects.create(
            salon=salon,
            location=default_location(salon),
            client=client,
            number=number,
            fulfilment=fulfilment,
            notes=(notes or "").strip()[:500],
            subtotal=subtotal,
            shipping_cost=shipping_cost,
            total=total,
            lang=lang if lang in ("it", "en") else "it",
            checkout_expires_at=now + SHOP_CHECKOUT_LIFETIME,
            **shipping_fields,
        )
        ShopOrderLine.objects.bulk_create([
            ShopOrderLine(
                order=order, listing=listing, product=product, name=name[:160],
                qty=qty, unit_price=unit_price, amount=amount,
            )
            for listing, product, name, qty, unit_price, amount in prepared
        ])
    if replaced:
        from apps.sales.stripe_service import expire_shop_checkout  # lazy: i test lo sostituiscono

        # Dopo il commit, come nell'annullo dal salone: se la cliente paga
        # proprio adesso il link vecchio, il webhook trova l'ordine annullato e
        # la rimborsa (payments.py).
        for old_order in replaced:
            expire_shop_checkout(old_order)
    return order


def start_checkout(order: ShopOrder) -> ShopOrder:
    """Crea il link di pagamento Stripe dell'ordine appena nato e lo salva sull'ordine.

    Se Stripe non lo crea, l'ordine si annulla subito: non deve tenere i
    pezzi per mezz'ora senza che nessuno possa pagarlo. 409 se intanto la
    cliente ne ha avviato un altro (due schede, un invio ripetuto dalla rete):
    questo è già «sostituito», e il suo link andava alla cliente lo stesso. Pagato
    quello, i soldi tornavano indietro (02-09 della revisione del 22/12/2026).
    """
    from apps.sales.stripe_service import create_shop_checkout, expire_shop_checkout  # lazy: i test li sostituiscono

    try:
        session = create_shop_checkout(order, list(order.lines.all()))
    except HttpError:
        ShopOrder.objects.filter(pk=order.pk, status=ShopOrder.Status.PENDING_PAYMENT).update(
            status=ShopOrder.Status.CANCELLED, cancel_reason="checkout_failed",
            cancelled_at=timezone.now(), updated_at=timezone.now(),
        )
        raise
    order.stripe_session_id = session["id"]
    order.checkout_url = session["url"]
    order.checkout_expires_at = session["expires_at"]
    order.stripe_account = session["account"]
    with transaction.atomic():
        order.status = ShopOrder.objects.select_for_update().get(pk=order.pk).status
        order.save(update_fields=[
            "stripe_session_id", "checkout_url", "checkout_expires_at", "stripe_account", "updated_at",
        ])
    if order.status != ShopOrder.Status.PENDING_PAYMENT:
        expire_shop_checkout(order)
        raise HttpError(409, "Hai appena avviato un altro pagamento: completa quello")
    return order


def checkout_open(order: ShopOrder, now=None) -> bool:
    """Il link di pagamento si può ancora usare (ordine in attesa e non scaduto)."""
    now = now or timezone.now()
    return (
        order.status == ShopOrder.Status.PENDING_PAYMENT
        and bool(order.checkout_url)
        and order.checkout_expires_at is not None
        and order.checkout_expires_at > now
    )


# ---- Stati dati dal salone -----------------------------------------------------------


def _locked_order(salon, order_id: int) -> ShopOrder:
    # Solo la riga dell'ordine (`of=("self",)`): cliente e sede possono mancare,
    # e su PostgreSQL FOR UPDATE sul lato vuoto di un LEFT OUTER JOIN è un errore.
    order = (
        ShopOrder.objects.select_for_update(of=("self",))
        .select_related("client", "location", "salon")
        .filter(pk=order_id, salon=salon)
        .first()
    )
    if order is None:
        raise HttpError(404, "Ordine non trovato")
    return order


def set_status(salon, order_id: int, status: str, *, tracking: str = "", actor=None) -> ShopOrder:
    """Pronto, spedito, completato (ritirato): solo in avanti, e «spedito» solo per le spedizioni."""
    if status not in TRANSITIONS:
        raise HttpError(422, "Stato non valido: pronto, spedito o completato")
    with transaction.atomic():
        _lock_salon(salon)
        order = _locked_order(salon, order_id)
        if status == ShopOrder.Status.SHIPPED and order.fulfilment != ShopOrder.Fulfilment.SHIPPING:
            raise HttpError(400, "È un ritiro in salone: non si spedisce")
        if order.status == status:
            return order  # doppio clic: già fatto
        if order.status not in TRANSITIONS[status]:
            raise HttpError(400, f"L'ordine è «{order.get_status_display()}»: non può diventare «{ShopOrder.Status(status).label}»")
        now = timezone.now()
        order.status = status
        fields = ["status", "updated_at"]
        stamp = {"ready": "ready_at", "shipped": "shipped_at", "completed": "completed_at"}[status]
        setattr(order, stamp, now)
        fields.append(stamp)
        if tracking:
            order.tracking = tracking.strip()[:200]
            fields.append("tracking")
        order.save(update_fields=fields)
        who = f" — {order.client.full_name}" if order.client else ""
        log_activity(
            salon, "shop.order_status", f"Ordine online n. {order.code} {STATUS_LOG[status]}{who}",
            actor=actor, location=order.location,
            payload={"order_id": order.id, "status": status, "client_id": order.client_id},
        )
        if status in STATUS_EVENTS:
            emit_order_event(order, STATUS_EVENTS[status])
    return order


# ---- Annullo e rimborso ----------------------------------------------------------------


def refund_due(order: ShopOrder) -> bool:
    """Soldi arrivati su un ordine che non li deve tenere (annullato o esaurito) e non ancora restituiti."""
    return (
        order.status == ShopOrder.Status.CANCELLED
        and order.paid_at is not None
        and order.refund_status not in REFUND_DONE
    )


# La stessa regola per le query: le due vanno cambiate insieme.
REFUND_DUE = Q(status=ShopOrder.Status.CANCELLED, paid_at__isnull=False) & ~Q(refund_status__in=REFUND_DONE)


def refunded_amount(order: ShopOrder) -> Decimal:
    """Quanto è già tornato alla cliente secondo Stripe (i rimborsi in corso non contano ancora)."""
    from apps.agenda.services.refund_ledger import _refunds_done_cents  # lazy

    return min(from_cents(_refunds_done_cents(order.stripe_refunds)), order.total)


def _cancel_unpaid(salon, order_id: int, *, reason: str, why: str, actor=None) -> ShopOrder:
    """Annulla sotto lock un ordine in attesa di pagamento. 400 se non lo è, o non lo è più."""
    with transaction.atomic():
        _lock_salon(salon)
        order = _locked_order(salon, order_id)
        if order.status != ShopOrder.Status.PENDING_PAYMENT:
            raise HttpError(400, f"L'ordine è già «{order.get_status_display()}»")
        order.status = ShopOrder.Status.CANCELLED
        order.cancel_reason = reason
        order.cancelled_at = timezone.now()
        order.save(update_fields=["status", "cancel_reason", "cancelled_at", "updated_at"])
        log_activity(
            salon, "shop.order_cancelled", f"Ordine online n. {order.code} annullato ({why})",
            actor=actor, location=order.location, payload={"order_id": order.id, "client_id": order.client_id},
        )
    return order


def close_unpaid_orders(salon, *, reachable: bool = True) -> None:
    """Il salone non ha più Stripe: gli ordini in attesa di pagamento si annullano, e i loro link si chiudono.

    Il link restava pagabile per mezz'ora, e di un account scollegato l'evento del
    pagamento può non arrivare più: soldi al salone e ordine «scaduto» (02-10
    della revisione del 22/12/2026). Un ordine che la cliente ha appena pagato si
    registra adesso, finché l'account si raggiunge. `reachable`: False quando
    l'accesso l'ha già tolto il titolare da Stripe, e i link non si toccano più.
    """
    from apps.sales.stripe_service import expire_shop_checkout  # lazy: i test lo sostituiscono

    from .payments import settle_completed_session

    pending = ShopOrder.objects.select_related("salon").filter(
        salon=salon, status=ShopOrder.Status.PENDING_PAYMENT, paid_at__isnull=True
    )
    for order in pending:
        # Un link che non si chiude può essere già stato pagato.
        if reachable and not expire_shop_checkout(order) and settle_completed_session(order):
            continue
        try:
            _cancel_unpaid(salon, order.pk, reason="stripe_disconnected", why="non pagato, Stripe scollegato")
        except HttpError:
            continue  # pagato o annullato nel frattempo


def cancel_order(salon, order_id: int, *, actor=None, can_refund: bool = False) -> ShopOrder:
    """Annulla un ordine. In attesa di pagamento: si chiude e basta (anche il link su Stripe).

    Pagato (o pronto, spedito, completato): rimborso su Stripe, la merce torna a
    magazzino e i punti fedeltà si tolgono; la vendita si annulla come dalla
    cassa (`sales.voiding`) se è dello stesso giorno, altrimenti resta e il
    rimborso esce dalla cassa di oggi (`_close_refunded`). Il rimborso lo decide
    il titolare (`can_refund`), come l'annullo di una vendita in cassa.
    """
    order = ShopOrder.objects.filter(pk=order_id, salon=salon).first()
    if order is None:
        raise HttpError(404, "Ordine non trovato")
    if order.status in PAID_STATES or refund_due(order):
        if not can_refund:
            raise HttpError(403, "Il rimborso di un ordine pagato lo fa il titolare")
        return refund_order(salon, order_id, actor=actor)
    order = _cancel_unpaid(salon, order_id, reason="staff", why="non pagato", actor=actor)
    from apps.sales.stripe_service import expire_shop_checkout  # lazy

    # Dopo il commit e senza fermarsi su un errore: se la cliente paga
    # nell'istante dell'annullo, il webhook trova l'ordine annullato e la
    # rimborsa (payments.py).
    expire_shop_checkout(order)
    return order


def refund_order(salon, order_id: int, *, actor=None) -> ShopOrder:
    """Rimborso intero su Stripe, poi (sotto lock) ordine rimborsato, merce a magazzino e vendita
    annullata (stesso giorno) o rimborso in cassa oggi (giorno successivo), vedi `_close_refunded`.

    Prima si controlla che la vendita si possa annullare: se no il rimborso
    non parte (422 con il motivo).
    """
    from apps.sales.voiding import content_blocker  # lazy

    order = ShopOrder.objects.select_related("sale", "salon").filter(pk=order_id, salon=salon).first()
    if order is None:
        raise HttpError(404, "Ordine non trovato")
    if not (order.status in PAID_STATES or refund_due(order)):
        raise HttpError(400, f"L'ordine è «{order.get_status_display()}»: non c'è niente da rimborsare")
    if not order.stripe_payment_intent_id:
        raise HttpError(400, "Il pagamento di questo ordine non è su Stripe: rimborsalo a mano")
    if order.sale is not None:
        reason = content_blocker(order.sale)
        if reason:
            raise HttpError(422, reason)
    refunded = ask_refund(order, actor=actor, reason="staff")
    if refunded is None:
        raise HttpError(400, "Rimborso non riuscito su Stripe: riprova, o rimborsa dalla dashboard di Stripe")
    return refunded


def ask_refund(order: ShopOrder, *, actor=None, reason: str) -> ShopOrder | None:
    """Chiede a Stripe di restituire tutto quello che resta e ne scrive l'esito; None se non rimborsa.

    Fuori da ogni transazione, come tutte le chiamate a Stripe: con la chiave
    per ordine due richieste insieme non restituiscono due volte, e la seconda
    trova l'ordine già rimborsato. Un rifiuto si conta fra i tentativi non
    riusciti, perché quello dopo parta con una chiave nuova
    (`stripe_service.refund_shop_order`).
    """
    from apps.agenda.services.refund_ledger import _failed_refunds  # lazy
    from apps.sales.stripe_service import refund_shop_order  # lazy: i test lo sostituiscono

    refund = refund_shop_order(order)
    if refund is None:
        return None
    refund_id, cents, status = refund.get("id") or "", int(refund.get("amount") or 0), refund.get("status") or ""
    if status not in REFUND_DONE:
        attempt = f"tentativo-{_failed_refunds(order.stripe_refunds) + 1}"
        record_refund(order.salon, order.id, refund_id=refund_id or attempt, cents=cents, status="failed")
        return None
    return record_refund(
        order.salon, order.id, refund_id=refund_id, cents=cents, status=status, whole=True,
        actor=actor, reason=reason,
    )


def record_refund(salon, order_id: int, *, refund_id: str = "", cents: int = 0, status: str = "",
                  floor_cents: int = 0, whole: bool = False, actor=None, reason: str = "stripe") -> ShopOrder:
    """Scrive quello che Stripe dice di un rimborso e ne ricava lo stato dell'ordine.

    Ci passano il rimborso chiesto da qui, quello automatico (`payments._auto_refund`)
    e gli eventi di Stripe, compresi i rimborsi fatti a mano dalla sua dashboard.
    Quelli si perdevano: l'ordine restava «pagato», con la vendita in cassa e la
    merce fuori dal magazzino, e «Annulla e rimborsa» non poteva più allinearlo
    perché Stripe rispondeva «già rimborsato» (02-01 della revisione del 22/12/2026).

    - Restituito tutto, o in viaggio: ordine rimborsato (`_close_refunded`).
    - Restituita una parte: l'ordine resta in piedi e la parte esce dalla cassa.
    - Un rimborso già contato che Stripe poi non riesce a fare: l'ordine torna
      «da rimborsare». Prima restava «Rimborsato» con i soldi ancora al salone,
      e nessuno se ne accorgeva (02-02).

    Un evento ripetuto, o più vecchio di quello già scritto, non cambia niente.
    `whole`: è il rimborso di tutto quello che restava, anche se di qualche
    rimborso parziale precedente non è arrivato l'evento.
    """
    from apps.agenda.services.refund_ledger import (  # lazy
        REFUND_GONE,
        _refunds_committed_cents,
        _refunds_done_cents,
        _with_refund,
    )

    with transaction.atomic():
        _lock_salon(salon)
        order = _locked_order(salon, order_id)
        total = to_cents(order.total)
        before = order.stripe_refunds or {}
        key = refund_id or (ALREADY_REFUNDED if whole else "")
        if whole:
            others = {k: row for k, row in before.items() if k != key}
            cents = max(int(cents or 0), total - _refunds_committed_cents(others))
            if order.status == ShopOrder.Status.REFUNDED:
                _claim_refund(order, actor=actor, reason=reason)
        refunds, outdated = _with_refund(before, refund_id=key, cents=cents, status=status, floor_cents=floor_cents)
        if refunds == before:
            return order
        order.stripe_refunds = refunds
        if refund_id and not outdated:
            order.refund_id = refund_id
        if _refunds_committed_cents(refunds) >= total:
            order.refund_status = "succeeded" if _refunds_done_cents(refunds) >= total else "pending"
            if order.status != ShopOrder.Status.REFUNDED:
                _close_refunded(order, actor=actor, reason=reason)
                return order
        elif order.status == ShopOrder.Status.REFUNDED:
            # Solo un rimborso che Stripe dichiara non riuscito riapre l'ordine.
            if status in REFUND_GONE and not outdated:
                _reopen_refund(order)
        else:
            _record_partial(order, before)
        order.save()
    return order


def _claim_refund(order: ShopOrder, *, actor, reason: str) -> None:
    """Il rimborso chiesto da qui l'ha già scritto il suo evento, arrivato prima della risposta di Stripe.

    L'evento non sa chi ha premuto «Rimborsa»: senza, il registro non diceva
    chi era stato e l'ordine risultava rimborsato dalla dashboard di Stripe.
    """
    from apps.core.models import ActivityLog  # lazy

    if order.cancel_reason == "stripe":
        ShopOrder.objects.filter(pk=order.pk).update(cancel_reason=reason)
        order.cancel_reason = reason
    if actor is not None:
        ActivityLog.objects.filter(
            salon=order.salon, type="shop.order_refunded", actor=None, payload__order_id=order.id,
        ).update(actor=actor)


def _refund_key(order: ShopOrder) -> str:
    """La chiave del rimborso dell'ordine in cassa (`SaleRefund.key`)."""
    return f"shop_order:{order.id}"


def _record_partial(order: ShopOrder, before: dict) -> None:
    """Una parte dei soldi è tornata alla cliente (dalla dashboard di Stripe: da qui il rimborso è intero).

    L'ordine resta com'è. La parte restituita esce dalla cassa di oggi, come il
    rimborso intero di un giorno successivo: se no «Incassato oggi» contava
    denaro che non c'è più. Merce e punti non cambiano. Un ordine annullato e
    ancora da rimborsare in cassa non ha più niente da togliere.
    """
    from apps.agenda.services.refund_ledger import _refund_moves, _refunds_done_cents  # lazy
    from apps.sales.refunds import sync_partial_refunds  # lazy

    if order.status in PAID_STATES and order.sale is not None:
        sync_partial_refunds(
            order.sale, _refund_moves(order.stripe_refunds), key=_refund_key(order), method="card",
            reason=f"Rimborso parziale ordine online n. {order.code}",
        )
    done, done_before = _refunds_done_cents(order.stripe_refunds), _refunds_done_cents(before)
    if done == done_before:
        return
    what = "rimborso parziale su Stripe" if done > done_before else "rimborso parziale non riuscito su Stripe"
    who = f" — {order.client.full_name}" if order.client else ""
    log_activity(
        order.salon, "shop.order_partially_refunded",
        f"Ordine online n. {order.code}: {what}, restituiti in tutto € {from_cents(done)} su € {order.total}{who}",
        location=order.location,
        payload={
            "order_id": order.id, "client_id": order.client_id, "refunded": str(from_cents(done)),
            "total": str(order.total),
        },
    )


def _reopen_refund(order: ShopOrder) -> None:
    """Il rimborso già contato non è riuscito: i soldi sono ancora al salone, l'ordine è «da rimborsare».

    La vendita già annullata (o il rimborso già uscito dalla cassa), la merce e
    i punti restano come sono: quel denaro è della cliente, e il rimborso che si
    rifà da «Rimborsa» trova la cassa già a posto e non la tocca due volte.
    """
    order.status = ShopOrder.Status.CANCELLED
    order.refund_status = "failed"
    order.refunded_at = None
    who = f" — {order.client.full_name}" if order.client else ""
    log_activity(
        order.salon, "shop.order_refund_failed",
        f"Ordine online n. {order.code}: Stripe non è riuscito a restituire i soldi, "
        f"rimborsa di nuovo dal Negozio online{who}",
        location=order.location,
        payload={"order_id": order.id, "client_id": order.client_id, "refund_id": order.refund_id},
    )


def _close_refunded(order: ShopOrder, *, actor=None, reason: str) -> None:
    """L'ordine diventa rimborsato: merce a magazzino, punti tolti, log ed evento. Sotto lock, da `record_refund`.

    La vendita dell'ordine: nello stesso giorno di cassa del pagamento si
    annulla come dalla cassa (`sales.voiding.void_sale`). In un giorno
    successivo resta nel giorno del pagamento, e il rimborso è un'uscita nella
    cassa di oggi (`sales.refunds.refund_sale`, decisione del titolare): prima
    la vendita si cancellava anche dieci giorni dopo, e il giorno e il mese del
    pagamento, già chiusi, perdevano l'incasso a posteriori mentre il giorno del
    rimborso non mostrava nessuna uscita (rilievo 28). Quello che era già tornato
    in parte è già uscito: oggi esce solo il resto.
    """
    from apps.sales.refunds import partial_refunds, refund_sale, same_cash_day  # lazy
    from apps.sales.voiding import void_sale  # lazy

    salon = order.salon
    now = timezone.now()
    order.status = ShopOrder.Status.REFUNDED
    order.refunded_at = now
    order.cancelled_at = order.cancelled_at or now
    order.cancel_reason = order.cancel_reason or reason
    voided = sale_refund = None
    if order.sale_id:
        same_day = same_cash_day(order.sale, now)
        partial = partial_refunds(salon, _refund_key(order))
        try:
            with transaction.atomic():
                if same_day:
                    # Con la vendita sparisce tutto l'incasso, anche la parte già uscita.
                    partial.delete()
                    voided = void_sale(salon, order.sale_id, actor=actor, from_shop=True)
                else:
                    sale_refund = refund_sale(
                        salon, order.sale_id, amount=order.total - sum(r.amount for r in partial), method="card",
                        key=_refund_key(order), reason=f"Rimborso ordine online n. {order.code}",
                        actor=actor,
                    )
        except (HttpError, DatabaseError) as exc:
            # I soldi sono già tornati alla cliente: l'ordine è rimborsato
            # comunque, la vendita resta e la si sistema a mano dalla cassa.
            # Anche un errore del database (il savepoint lo annulla da solo)
            # non deve lasciare «pagato» un ordine già rimborsato su Stripe.
            if isinstance(exc, DatabaseError):
                logger.exception("Annullo della vendita #%s dell'ordine %s non riuscito", order.sale_id, order.id)
            done = "non si è annullata" if same_day else "non ha registrato il rimborso in cassa"
            log_activity(
                salon, "shop.order_refund_unvoided",
                f"Ordine online n. {order.code} rimborsato, ma la vendita #{order.sale_id} {done}: {exc}",
                actor=actor, location=order.location,
                payload={"order_id": order.id, "sale_id": order.sale_id},
            )
        else:
            if same_day:
                # La vendita non c'è più: la riga in memoria non deve riscriverne l'id.
                order.sale = None
    order.save()
    who = f" — {order.client.full_name}" if order.client else ""
    log_activity(
        salon, "shop.order_refunded", f"Ordine online n. {order.code} rimborsato € {order.total}{who}",
        actor=actor, location=order.location,
        payload={
            "order_id": order.id, "client_id": order.client_id, "total": str(order.total),
            "refund_id": order.refund_id, "refund_status": order.refund_status,
            "voided_sale_id": voided["sale_id"] if voided else None, "reason": order.cancel_reason,
            "sale_refund_id": sale_refund.id if sale_refund else None,
        },
    )
    emit_order_event(order, "shop.order_refunded")
