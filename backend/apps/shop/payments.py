"""Eventi Stripe degli ordini del negozio: pagamento arrivato, link scaduto, pagamento fallito, rimborso.

Ci arrivano da `sales.stripe_webhooks.handle_event` quando i metadata dicono
`kind=shop_order`; i rimborsi, che non li portano, quando il pagamento è di un
ordine (`on_refund`). Stripe manda lo stesso pagamento più volte e per più strade
(`checkout.session.completed` e `payment_intent.succeeded` quasi insieme):
il primo che arriva fa tutto, sotto il lock del salone e della riga
dell'ordine, gli altri trovano `paid_at` già scritto e non fanno niente.

Pagato = vendita della cassa (`sales.services.finalize_sale`, tipo «pos»,
pagamento con carta), che scarica il magazzino e accredita i punti fedeltà come
una vendita al banco, più l'evento `shop.order_paid` per Yourang/CRM. Se nel
frattempo un prodotto è finito (venduto al banco), l'ordine non si può evadere:
si rimborsa da solo e la cliente lo sa dall'evento `shop.order_refunded`.
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.models import Salon
from apps.core.services import log_activity
from apps.inventory.models import Product
from common.money import to_cents

from .models import ShopOrder
from .notify import emit_order_event, mail_salon_on_commit
from .services import get_settings

logger = logging.getLogger("youty.shop")


def handle_stripe_event(event_type: str, obj: dict, metadata: dict, account: str = "") -> None:
    """Smista un evento Stripe (firma già verificata) di un ordine del negozio."""
    if event_type == "checkout.session.completed":
        # Con un metodo di pagamento «differito» la sessione si chiude prima che
        # i soldi arrivino: si aspetta `async_payment_succeeded`.
        if obj.get("payment_status") in (None, "paid"):
            on_paid(metadata, account, intent=_stripe_id(obj.get("payment_intent")),
                    cents=obj.get("amount_total"), session_id=obj.get("id") or "")
    elif event_type == "checkout.session.async_payment_succeeded":
        on_paid(metadata, account, intent=_stripe_id(obj.get("payment_intent")),
                cents=obj.get("amount_total"), session_id=obj.get("id") or "")
    elif event_type == "payment_intent.succeeded":
        on_paid(metadata, account, intent=obj.get("id") or "",
                cents=obj.get("amount_received") or obj.get("amount"))
    elif event_type == "checkout.session.expired":
        on_unpaid(metadata, account, session_id=obj.get("id") or "", reason="expired")
    elif event_type == "checkout.session.async_payment_failed":
        on_unpaid(metadata, account, session_id=obj.get("id") or "", reason="payment_failed")


def settle_completed_session(order: ShopOrder) -> bool:
    """La cliente ha già completato il pagamento di un ordine in attesa? Lo si chiede a Stripe.

    Se i soldi ci sono il pagamento si registra subito, come fa l'evento: quando
    arriva trova tutto fatto. Con un metodo di pagamento «differito» i soldi
    arrivano dopo, ma la cliente la sua parte l'ha fatta.
    """
    from apps.sales.stripe_service import shop_checkout_session  # lazy: i test lo sostituiscono

    session = shop_checkout_session(order) or {}
    if session.get("status") != "complete":
        return False
    handle_stripe_event("checkout.session.completed", session, session.get("metadata") or {}, order.stripe_account)
    return True


def _stripe_id(value) -> str:
    if isinstance(value, dict):
        return value.get("id") or ""
    return value or ""


def _salon_of(metadata: dict, account: str):
    """Il salone dell'evento, se l'account Stripe è uno di quelli che usiamo per lui (altrimenti None).

    Come per le caparre: l'account di oggi del salone, o quello firmato nei
    metadata quando il link è nato. Senza, un salone collegato potrebbe
    dichiarare nei metadata l'ordine di un altro salone e farlo risultare pagato.
    """
    from apps.sales.stripe_service import account_token_matches, salon_account_id  # lazy

    try:
        salon_id = int(metadata.get("salon_id") or 0)
    except (TypeError, ValueError):
        return None
    salon = Salon.objects.select_related("settings").filter(pk=salon_id).first() if salon_id else None
    if salon is None:
        return None
    if (account or "") == (salon_account_id(salon) or ""):
        return salon
    if account_token_matches(salon, metadata.get("acct") or "", account):
        return salon
    logger.warning("Evento Stripe di un ordine del salone %s da un account non riconosciuto (%r)", salon_id, account)
    return None


def _order_id(metadata: dict) -> int:
    try:
        return int(metadata.get("shop_order_id") or 0)
    except (TypeError, ValueError):
        return 0


def _lock(salon, order_id: int):
    from apps.agenda.services.locking import lock_salon  # lazy

    lock_salon(salon)
    # `of=("self",)`: si blocca solo la riga dell'ordine. Cliente e sede possono
    # mancare (LEFT OUTER JOIN) e PostgreSQL rifiuta FOR UPDATE sul lato vuoto
    # di un join esterno: senza, ogni evento Stripe del negozio andava in errore.
    return (
        ShopOrder.objects.select_for_update(of=("self",))
        .select_related("client", "location", "salon")
        .filter(pk=order_id, salon=salon)
        .first()
    )


def on_paid(metadata: dict, account: str, *, intent: str, cents, session_id: str = "") -> None:
    salon = _salon_of(metadata, account)
    order_id = _order_id(metadata)
    if salon is None or not order_id:
        return
    outcome, order = _apply_payment(salon, order_id, intent=intent, cents=cents, session_id=session_id,
                                    account=account)
    if outcome == "refund":
        _auto_refund(salon, order)


def _sale_blocks(order: ShopOrder) -> list[dict]:
    """Le righe della vendita: i prodotti al prezzo dell'ordine, più la spedizione.

    `SaleLine` non ha un tipo «spedizione»: la spedizione pagata è una riga
    senza servizio né operatrice, come la caparra (`sales.services._money_sale`),
    così il denaro entra tutto in cassa e la vendita torna col pagamento.
    """
    lines = [
        {
            "line_type": "product",
            "product_id": line.product_id,
            "qty": line.qty,
            "unit_price": line.unit_price,
        }
        for line in order.lines.all()
    ]
    if order.shipping_cost > 0:
        lines.append({"line_type": "service", "qty": 1, "unit_price": order.shipping_cost})
    return [{"operator_id": None, "lines": lines}]


def _short_lines(order: ShopOrder) -> list[str]:
    """I prodotti dell'ordine che il magazzino non ha più (letti sotto lock, in ordine di id).

    Con le giacenze per sede conta la merce della sede dell'ordine, da cui la
    vendita scarica (`inventory.locations.shop_stock_qty`).
    """
    from apps.inventory.locations import shop_stock_qty  # lazy

    lines = list(order.lines.all())
    ids = sorted({line.product_id for line in lines if line.product_id})
    products = {p.id: p for p in Product.objects.select_for_update().filter(id__in=ids).order_by("id")}
    short = []
    for line in lines:
        product = products.get(line.product_id)
        if product is None or Decimal(shop_stock_qty(product, order.location)) < line.qty:
            short.append(line.name)
    return short


def _apply_payment(salon, order_id: int, *, intent: str, cents, session_id: str, account: str):
    """Registra il pagamento sotto lock. Ritorna (esito, ordine): paid | duplicate | refund | mismatch | ignored."""
    from apps.sales.models import Sale  # lazy
    from apps.sales.services import finalize_sale  # lazy: i test lo sostituiscono

    with transaction.atomic():
        order = _lock(salon, order_id)
        if order is None:
            logger.warning("Pagamento Stripe per l'ordine %s del salone %s, che non esiste", order_id, salon.id)
            return "ignored", None
        if session_id and order.stripe_session_id and session_id != order.stripe_session_id:
            logger.warning("Sessione %s non è quella dell'ordine %s: ignorata", session_id, order.id)
            return "ignored", order
        if order.paid_at is not None:
            return "duplicate", order  # stesso pagamento già registrato (Stripe lo rimanda)
        try:
            received = int(cents or 0)
        except (TypeError, ValueError):
            received = 0
        if received != to_cents(order.total):
            log_activity(
                salon, "shop.payment_mismatch",
                f"Pagamento dell'ordine online n. {order.code} di importo diverso dal totale: controlla su Stripe",
                location=order.location,
                payload={"order_id": order.id, "received_cents": received, "expected": str(order.total),
                         "payment_intent_id": intent},
            )
            return "mismatch", order
        now = timezone.now()
        order.paid_at = now
        order.stripe_payment_intent_id = intent or order.stripe_payment_intent_id
        order.stripe_account = account or order.stripe_account
        who = f" — {order.client.full_name}" if order.client else ""

        if order.status != ShopOrder.Status.PENDING_PAYMENT:
            # Pagato un ordine già annullato (dal salone, o scaduto mentre la
            # cliente pagava): i soldi non si tengono, si restituiscono.
            order.refund_status = "due"
            order.save()
            log_activity(
                salon, "shop.order_paid_after_cancel",
                f"Ordine online n. {order.code} pagato dopo l'annullo: rimborso in corso{who}",
                location=order.location, payload={"order_id": order.id, "client_id": order.client_id},
            )
            return "refund", order

        short = _short_lines(order)
        if short:
            order.status = ShopOrder.Status.CANCELLED
            order.cancel_reason = "out_of_stock"
            order.cancelled_at = now
            order.refund_status = "due"
            order.save()
            log_activity(
                salon, "shop.order_out_of_stock",
                f"Ordine online n. {order.code} pagato ma esaurito ({', '.join(short)}): rimborso in corso{who}",
                location=order.location, payload={"order_id": order.id, "client_id": order.client_id,
                                                  "products": short},
            )
            return "refund", order

        sale = None
        try:
            with transaction.atomic():
                sale = finalize_sale(
                    salon,
                    kind=Sale.Kind.POS,
                    blocks=_sale_blocks(order),
                    payments=[{"method": "card", "amount": order.total}],
                    client=order.client,
                    location=order.location,
                    actor=None,
                    # Per la fedeltà non è una visita, e la spedizione non è un servizio.
                    online_order=True,
                )
        except HttpError as exc:
            # I soldi sono arrivati e la merce c'è: l'ordine è pagato comunque.
            # La vendita la registra a mano il salone, che lo legge nel registro.
            log_activity(
                salon, "shop.order_sale_failed",
                f"Ordine online n. {order.code} pagato, ma la vendita non si è registrata: {exc}",
                location=order.location, payload={"order_id": order.id, "client_id": order.client_id},
            )
        order.status = ShopOrder.Status.PAID
        order.sale = sale
        order.save()
        log_activity(
            salon, "shop.order_paid", f"Ordine online n. {order.code} pagato € {order.total}{who}",
            location=order.location,
            payload={"order_id": order.id, "client_id": order.client_id, "total": str(order.total),
                     "sale_id": sale.id if sale else None, "fulfilment": order.fulfilment},
        )
        emit_order_event(order, "shop.order_paid")
        mail_salon_on_commit(order, get_settings(salon).notify_email)
    return "paid", order


def _auto_refund(salon, order: ShopOrder) -> None:
    """Restituisce un pagamento che l'ordine non può tenere (annullato o esaurito).

    Fuori dalla transazione, come ogni chiamata a Stripe. Se Stripe non
    rimborsa, l'ordine resta «da rimborsare»: il titolare lo vede e lo
    rimborsa con «Rimborsa», o dalla dashboard di Stripe (`on_refund`).
    """
    from .orders import ask_refund

    if ask_refund(order, reason=order.cancel_reason or "cancelled") is not None:
        return
    with transaction.atomic():
        order = _lock(salon, order.id)
        if order is None or order.status == ShopOrder.Status.REFUNDED:
            return  # la risposta si è persa, ma il rimborso c'è: l'ha già scritto il suo evento
        order.refund_status = "failed"
        order.save(update_fields=["refund_status", "updated_at"])
        log_activity(
            salon, "shop.order_refund_failed",
            f"Ordine online n. {order.code}: rimborso automatico non riuscito, rimborsa dal Negozio online",
            location=order.location, payload={"order_id": order.id, "client_id": order.client_id},
        )


def on_refund(facts: dict, account: str = "") -> None:
    """Un rimborso sul pagamento di un ordine: chiesto da qui, automatico o fatto a mano su Stripe.

    Il Refund non porta i metadata dell'ordine: lo si riconosce dal
    PaymentIntent, e dall'account su cui il pagamento è arrivato. `facts` è
    quello che `sales.stripe_webhooks._refund_facts` legge dall'evento.
    """
    from .orders import record_refund

    order = ShopOrder.objects.select_related("salon").filter(stripe_payment_intent_id=facts["intent_id"]).first()
    if order is None:
        return
    if (order.stripe_account or "") != (account or ""):
        logger.warning("Rimborso Stripe dell'ordine %s da un account non riconosciuto (%r)", order.id, account)
        return
    record_refund(
        order.salon, order.id, refund_id=facts["refund_id"], cents=facts["cents"], status=facts["status"],
        floor_cents=facts["floor_cents"],
    )


def on_unpaid(metadata: dict, account: str, *, session_id: str, reason: str) -> None:
    """Link scaduto o pagamento fallito: l'ordine non pagato si annulla, i pezzi tornano liberi."""
    salon = _salon_of(metadata, account)
    order_id = _order_id(metadata)
    if salon is None or not order_id:
        return
    with transaction.atomic():
        order = _lock(salon, order_id)
        if order is None or order.status != ShopOrder.Status.PENDING_PAYMENT or order.paid_at is not None:
            return
        if session_id and order.stripe_session_id and session_id != order.stripe_session_id:
            return
        order.status = ShopOrder.Status.CANCELLED
        order.cancel_reason = reason
        order.cancelled_at = timezone.now()
        order.save(update_fields=["status", "cancel_reason", "cancelled_at", "updated_at"])
