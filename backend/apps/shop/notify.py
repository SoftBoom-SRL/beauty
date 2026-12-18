"""Chi viene a sapere di un ordine: Yourang/CRM (eventi `shop.*`) e il salone (mail).

Il backend non manda messaggi alle clienti: accoda gli eventi per Yourang
(`core.services.emit_event`), che sceglie canale e testo (WhatsApp «il tuo
ordine è pronto», automazioni del CRM). La mail al salone parte solo se il
titolare ha scritto un indirizzo nelle impostazioni del negozio e la posta del
server è configurata.
"""

import logging

from django.conf import settings
from django.db import transaction

from apps.core.services import emit_event

logger = logging.getLogger("youty.shop")


def order_key(order) -> str:
    """Chiave di consegna degli eventi dell'ordine: partono nell'ordine in cui nascono."""
    return f"shop_order:{order.id}"


def order_event_payload(order) -> dict:
    """Payload degli eventi `shop.*`: ordine, cliente e righe, con gli importi come stringhe."""
    client = order.client
    location = order.location
    return {
        "order_id": order.id,
        "number": order.code,
        "status": order.status,
        "fulfilment": order.fulfilment,
        "client_id": client.id if client else None,
        "client_name": client.full_name if client else "",
        "phone": client.contact_phone if client else "",
        "email": client.email if client else "",
        "lang": (client.lang if client else order.lang) or "it",
        "wa": client.wa if client else False,
        "subtotal": str(order.subtotal),
        "shipping_cost": str(order.shipping_cost),
        "total": str(order.total),
        "items": [
            {
                "product_id": line.product_id,
                "name": line.name,
                "qty": line.qty,
                "unit_price": str(line.unit_price),
                "amount": str(line.amount),
            }
            for line in order.lines.all()
        ],
        "pickup_address": location.address if (location and order.fulfilment == "pickup") else "",
        "tracking": order.tracking,
        "cancel_reason": order.cancel_reason,
        "paid_at": order.paid_at.isoformat() if order.paid_at else None,
    }


def emit_order_event(order, event_type: str) -> None:
    emit_event(order.salon, event_type, order_event_payload(order), coalesce_key=order_key(order))


def _mail_text(order) -> tuple[str, str]:
    client = order.client
    who = client.full_name if client else "—"
    how = "Ritiro in salone" if order.fulfilment == "pickup" else "Spedizione"
    rows = "\n".join(f"- {line.name} × {line.qty}: € {line.amount}" for line in order.lines.all())
    address = ""
    if order.fulfilment == "shipping":
        address = (
            f"\nIndirizzo: {order.shipping_name}, {order.shipping_address}, "
            f"{order.shipping_zip} {order.shipping_city} {order.shipping_province}".rstrip()
        )
    subject = f"Nuovo ordine online n. {order.code} — € {order.total}"
    body = (
        f"Ordine n. {order.code} pagato online.\n\n"
        f"Cliente: {who}\nConsegna: {how}{address}\n\n{rows}\n"
        f"Spedizione: € {order.shipping_cost}\nTotale: € {order.total}\n"
        + (f"\nNote della cliente: {order.notes}\n" if order.notes else "")
    )
    return subject, body


def mail_salon_on_commit(order, notify_email: str) -> None:
    """Dopo il commit, la mail «nuovo ordine» all'indirizzo del negozio (se c'è e la posta è configurata).

    Fuori dalla transazione: un server di posta lento o giù non deve far
    fallire (e far ripetere a Stripe) la registrazione del pagamento.
    """
    if not notify_email or not getattr(settings, "EMAIL_ENABLED", False):
        return
    subject, body = _mail_text(order)

    def send():
        from django.core.mail import EmailMultiAlternatives

        try:
            EmailMultiAlternatives(subject, body, to=[notify_email]).send()
        except Exception as exc:  # posta giù, indirizzo rifiutato…
            logger.warning("Ordine %s: mail al salone non partita (%s)", order.id, exc)

    transaction.on_commit(send)
