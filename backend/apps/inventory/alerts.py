"""Avvisi di sotto scorta: quando un movimento porta un prodotto alla sua scorta minima.

La soglia (`Product.min_threshold`) colorava di rosso la riga del magazzino e
alimentava «Genera ordini», ma nessuno veniva avvisato: chi non apriva il
magazzino scopriva la tinta finita con la cliente già in poltrona. Ora il
movimento che porta la giacenza da SOPRA la soglia a uguale o sotto
(`crossed_below`) lascia:

- una riga `stock.low` nel registro attività, che il feed live porta alla
  campanella di chi ha il magazzino (`core.livefeed`, prefisso `stock.`);
- l'evento `stock.low` per Yourang, così un'automazione può avvisare su
  WhatsApp;
- un'email ai destinatari scelti, solo se il titolare l'ha attivata
  (`StockAlertSettings.email_enabled`, spenta di serie).

Un avviso per discesa: finché la giacenza resta sotto soglia gli scarichi
successivi non ne mandano altri, e il prossimo arriva solo dopo che un carico
l'ha riportata sopra (il movimento deve partire da sopra la soglia). Con soglia
0 nessun avviso, come per i prodotti disattivati, che non si riordinano.

Con le giacenze per sede (`locations.py`) l'avviso guarda anche la sede del
movimento: scatta quando la sua giacenza scende alla scorta minima della sede
(la sua, se il titolare l'ha scritta, altrimenti quella del prodotto), e dice
quale sede. Un movimento manda al più un avviso: quello della sede, se la sede
è scesa, altrimenti quello sul totale come sempre.
"""

import logging
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email
from django.db import transaction
from django.utils.html import escape
from ninja.errors import HttpError

from apps.core.services import emit_event, log_activity

from .models import StockAlertSettings

logger = logging.getLogger("youty.inventory")

# Un tetto di sanità: l'avviso è per chi riordina, non una lista di diffusione.
MAX_RECIPIENTS = 5


def crossed_below(before, after, threshold) -> bool:
    """Vero se la giacenza passa da sopra la soglia a uguale o sotto (soglia > 0)."""
    return threshold > 0 and before > threshold and after <= threshold


def _qty(value) -> str:
    """12.00 → «12», 1.50 → «1.5»: le quantità come le scrive il magazzino."""
    return format(Decimal(value).normalize(), "f")


def alert_payload(product, stock_after, movement, *, location=None, threshold=None, total_after=None) -> dict:
    """Evento `stock.low` per Yourang: il prodotto, la giacenza, la soglia e il fornitore.

    Per l'avviso di una sede (`location`) giacenza e soglia sono quelle della
    sede, e in più ci sono la sede e il totale del salone (`total_stock_qty`).
    Senza sede il payload è quello di sempre.
    """
    supplier = product.supplier
    payload = {
        "product_id": product.id,
        "name": product.name,
        "sku": product.sku,
        "brand": product.brand,
        "package_unit": product.package_unit,
        "stock_qty": float(stock_after),
        "min_threshold": float(product.min_threshold if threshold is None else threshold),
        "reorder_qty": float(product.reorder_qty),
        "movement_id": movement.id,
        "movement_kind": movement.kind,
        "supplier": {
            "id": supplier.id,
            "name": supplier.name,
            "email": supplier.email,
            "phone": supplier.phone,
        },
    }
    if location is not None:
        payload["location"] = {"id": location.id, "name": location.name}
        payload["total_stock_qty"] = float(total_after)
    return payload


def notify_low_stock(product, stock_after, movement, *, location=None, threshold=None, total_after=None) -> None:
    """Avvisa che `product` è sceso alla scorta minima con `movement`.

    Con `location` l'avviso è della sede: `stock_after` e `threshold` sono la
    giacenza e la scorta minima della sede, `total_after` il totale del salone.

    Va chiamata dentro la transazione del movimento (`services.apply_movement`):
    registro ed evento nascono e muoiono con lui, l'email parte solo al commit.
    """
    salon = product.salon
    unit = f" {product.package_unit}" if product.package_unit else ""
    minimum = product.min_threshold if threshold is None else threshold
    where = f" a {location.name}" if location is not None else ""
    log_payload = {
        "product_id": product.id,
        "stock_qty": float(stock_after),
        "min_threshold": float(minimum),
        "movement_id": movement.id,
    }
    if location is not None:
        log_payload["location_id"] = location.id
    log_activity(
        salon,
        "stock.low",
        f"Sotto scorta{where}: {product.name} ({_qty(stock_after)}{unit}, minimo {_qty(minimum)})",
        location=location,
        payload=log_payload,
    )
    payload = alert_payload(
        product, stock_after, movement, location=location, threshold=threshold, total_after=total_after
    )
    emit_event(salon, "stock.low", payload)
    alert_settings = StockAlertSettings.objects.filter(salon=salon).first()
    if alert_settings is None or not alert_settings.email_enabled:
        return
    recipients = recipients_for(salon, alert_settings)
    if not recipients:
        return
    message = _message(salon, payload)
    transaction.on_commit(lambda: send_low_stock_email(salon.id, recipients, message))


# ---- l'email ---------------------------------------------------------------------

_TEXTS = {
    "it": {
        "subject": "Sotto scorta: {name}",
        "subject_at": "Sotto scorta a {location}: {name}",
        "hello": "Ciao,",
        "low": "{name} è sceso a {qty}{unit}: la scorta minima è {threshold}{unit}.",
        "low_at": "{name} a {location} è sceso a {qty}{unit}: la scorta minima della sede è {threshold}{unit}.",
        "reorder": "Quantità da riordinare: {reorder}{unit}.",
        "supplier": "Fornitore: {supplier}.",
        "open": "Per riordinare apri il Magazzino del gestionale:",
        "why": "Ricevi questa email perché gli avvisi di sotto scorta di {salon} sono attivi.",
    },
    "en": {
        "subject": "Low stock: {name}",
        "subject_at": "Low stock at {location}: {name}",
        "hello": "Hi,",
        "low": "{name} is down to {qty}{unit}: the minimum stock is {threshold}{unit}.",
        "low_at": "{name} at {location} is down to {qty}{unit}: the location's minimum stock is {threshold}{unit}.",
        "reorder": "Quantity to reorder: {reorder}{unit}.",
        "supplier": "Supplier: {supplier}.",
        "open": "To reorder, open the Inventory in the management app:",
        "why": "You receive this email because low-stock alerts are on for {salon}.",
    },
}


def _message(salon, payload: dict) -> tuple[str, str, str]:
    """Oggetto, testo e HTML dell'avviso, nella lingua del salone."""
    tx = _TEXTS.get(getattr(salon, "default_lang", "it"), _TEXTS["it"])
    unit = f" {payload['package_unit']}" if payload["package_unit"] else ""
    location = (payload.get("location") or {}).get("name")
    lines = [
        tx["low_at" if location else "low"].format(
            name=payload["name"], qty=_qty(str(payload["stock_qty"])), unit=unit,
            threshold=_qty(str(payload["min_threshold"])), location=location,
        )
    ]
    if payload["reorder_qty"] > 0:
        lines.append(tx["reorder"].format(reorder=_qty(str(payload["reorder_qty"])), unit=unit))
    if payload["supplier"]["name"]:
        lines.append(tx["supplier"].format(supplier=payload["supplier"]["name"]))
    link = settings.FRONTEND_ORIGIN.rstrip("/") + "/"
    why = tx["why"].format(salon=salon.name)
    text = "\n".join([tx["hello"], "", *lines, "", tx["open"], link, "", why]) + "\n"
    html = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:15px;line-height:1.5;color:#1f2937">'
        f"<p>{escape(tx['hello'])}</p>"
        + "".join(f"<p>{escape(line)}</p>" for line in lines)
        + f'<p>{escape(tx["open"])}<br><a href="{escape(link)}">{escape(link)}</a></p>'
        f'<p style="font-size:13px;color:#6b7280">{escape(why)}</p></div>'
    )
    subject = tx["subject_at" if location else "subject"].format(name=payload["name"], location=location)
    return subject, text, html


def send_low_stock_email(salon_id: int, recipients: list[str], message: tuple[str, str, str]) -> bool:
    """Manda l'avviso per email; True se è partito.

    Gira dopo il commit del movimento: un server di posta lento o giù non deve
    far fallire la vendita o lo scarico che l'ha provocato. Senza server email
    (settings.EMAIL_ENABLED) non parte niente, come per gli inviti.
    """
    if not settings.EMAIL_ENABLED:
        return False
    subject, text, html = message
    try:
        email = EmailMultiAlternatives(subject, text, to=recipients)
        email.attach_alternative(html, "text/html")
        email.send()
    except Exception as exc:  # SMTP o Mailgun giù, indirizzo rifiutato…
        logger.warning("Avviso di sotto scorta del salone %s: email non partita (%s)", salon_id, exc)
        return False
    return True


# ---- impostazioni ----------------------------------------------------------------


def owner_emails(salon) -> list[str]:
    """Le email dei titolari del salone: i destinatari quando non ne è scritto nessuno."""
    from apps.accounts.models import Membership  # lazy: accounts dipende da core

    emails = (
        Membership.objects.filter(salon=salon, is_owner=True, user__is_active=True)
        .order_by("id")
        .values_list("user__email", flat=True)
    )
    return [email for email in emails if email]


def recipients_for(salon, alert_settings) -> list[str]:
    return list(alert_settings.recipients or []) or owner_emails(salon)


def alert_settings_out(salon) -> dict:
    """Le impostazioni degli avvisi come le restituisce l'API (spente se non ci sono)."""
    row = StockAlertSettings.objects.filter(salon=salon).first()
    return {
        "email_enabled": bool(row and row.email_enabled),
        "recipients": list(row.recipients or []) if row else [],
        "owner_emails": owner_emails(salon),
        "email_available": bool(settings.EMAIL_ENABLED),
    }


def _clean_recipients(recipients: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in recipients or []:
        email = (raw or "").strip().lower()
        if not email:
            continue
        try:
            validate_email(email)
        except ValidationError:
            raise HttpError(422, f"Indirizzo email non valido: {email}") from None
        if email not in cleaned:
            cleaned.append(email)
    if len(cleaned) > MAX_RECIPIENTS:
        raise HttpError(422, f"Al massimo {MAX_RECIPIENTS} destinatari per gli avvisi")
    return cleaned


def save_alert_settings(salon, *, email_enabled: bool, recipients: list[str], actor=None) -> dict:
    """Scrive le impostazioni degli avvisi di sotto scorta e lo annota nel registro."""
    cleaned = _clean_recipients(recipients)
    with transaction.atomic():
        row, _ = StockAlertSettings.objects.get_or_create(salon=salon)
        row.email_enabled = bool(email_enabled)
        row.recipients = cleaned
        row.save(update_fields=["email_enabled", "recipients", "updated_at"])
        who = ", ".join(cleaned) if cleaned else "titolari"
        log_activity(
            salon,
            "stock.alerts_updated",
            f"Avvisi di sotto scorta per email: {'attivi' if row.email_enabled else 'spenti'} ({who})",
            actor=actor,
            payload={"email_enabled": row.email_enabled, "recipients": cleaned},
        )
    return alert_settings_out(salon)
