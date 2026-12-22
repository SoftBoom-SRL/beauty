"""Le clienti di Treatwell e le schede del portale: chi è chi, e la scheda nuova quando manca.

Su Treatwell ogni cliente ha un id per venue; qui la stessa persona ha una scheda
sola, che si riconosce dall'abbinamento già fatto, dal telefono e, solo senza
numero, dal nome.
"""

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.clients.models import Client
from common.phone import find_client_by_phone, normalize_phone, phone_key

from . import mapping

# Origine delle schede arrivate dal gestionale esterno.
ORIGIN = "Gestionale esterno"
# Il motivo che la scheda nuova porta quando Treatwell la dà in lista nera.
BLACKLIST_REASON = "In lista nera sul gestionale esterno"


def _split_name(full: str) -> tuple[str, str]:
    parts = (full or "").split()
    return (parts[0], " ".join(parts[1:])) if parts else ("Cliente", "")


def card_of(info: dict) -> dict:
    """La cliente come la dà Treatwell (`driver.normalize_customer`), con nome e telefono puliti."""
    first, last = (info.get("first_name") or "").strip(), (info.get("last_name") or "").strip()
    if not first:
        first, last = _split_name(info.get("full_name") or last)
    return {
        "id": info.get("id"),
        "first_name": first[:80],
        "last_name": last[:80],
        "phone": normalize_phone(info.get("phone") or "") or "",
        "email": (info.get("email") or "")[:254],
        "blacklisted_at": info.get("blacklisted_at"),
    }


def card_for(appointment: dict, customers: dict) -> dict:
    """La cliente di un appuntamento: dalla rubrica arrivata insieme, o da ciò che dice l'appuntamento."""
    customer_id = appointment.get("customer_id")
    info = customers.get(customer_id) or {}
    return card_of(
        {
            **info,
            "id": customer_id,
            "full_name": info.get("full_name") or appointment.get("customer_name"),
            "phone": info.get("phone") or appointment.get("customer_phone"),
        }
    )


def find(salon, card: dict, *, source: str = mapping.SOURCE) -> Client | None:
    """La scheda che c'è già, o None.

    Col telefono di un'altra (la madre che prenota per la figlia) il nome dice di
    chi è la visita, se in rubrica la figlia si contatta tramite lei: finiva
    sulla scheda della madre, e l'abbinamento restava a lei per sempre (06-18
    della revisione del 22/12/2026). Vale anche per un abbinamento sbagliato
    allora, che così si corregge da sé.
    """
    from apps.clients.profiles import dependent_named  # lazy

    holder = mapping.local_for(salon, mapping.CUSTOMER, card["id"], source=source)
    if holder is None and card["phone"]:
        holder = find_client_by_phone(salon, card["phone"])
    if holder is not None:
        return dependent_named(holder, card["first_name"], card["last_name"]) or holder
    if card["phone"]:
        return None
    return Client.objects.filter(
        salon=salon, phone="", first_name__iexact=card["first_name"], last_name__iexact=card["last_name"]
    ).first()


def remember(salon, card: dict, client: Client, *, source: str = mapping.SOURCE) -> None:
    """Abbina la cliente di Treatwell alla scheda, se non lo è già."""
    if card["id"] and mapping.local_for(salon, mapping.CUSTOMER, card["id"], source=source) != client:
        mapping.link(salon, mapping.CUSTOMER, card["id"], client, source=source)


def find_or_create(salon, card: dict, *, source: str = mapping.SOURCE) -> Client:
    """La scheda della cliente: quella che c'è, altrimenti una nuova."""
    client = find(salon, card, source=source)
    if client is None:
        try:
            with transaction.atomic():
                client = Client.objects.create(
                    salon=salon,
                    first_name=card["first_name"],
                    last_name=card["last_name"],
                    phone=card["phone"],
                    email=card["email"],
                    origin=ORIGIN,
                    since=timezone.localdate(),
                )
                blacklist_if_flagged(client, card)
        except IntegrityError:
            client = find_client_by_phone(salon, card["phone"]) if card["phone"] else None
            if client is None:
                raise
    remember(salon, card, client, source=source)
    return client


def same_client(client: Client, card: dict, found: Client | None) -> bool:
    """La visita di `client` è di quella cliente di Treatwell? Per scheda, per numero o per nome."""
    from apps.clients.search import name_key  # lazy

    if found is not None and client.pk == found.pk:
        return True
    here = phone_key(client.contact_phone)
    if here and here == phone_key(card["phone"]):
        return True
    name = name_key(card["first_name"], card["last_name"])
    return bool(name) and name == name_key(client.first_name, client.last_name)


def blacklist_if_flagged(client: Client, card: dict) -> None:
    """La scheda appena creata da Treatwell nasce in lista nera se là lo è.

    Solo le schede nate qui, in questo import: una cliente che il salone ha già
    in rubrica resta come il salone l'ha decisa. La prenotazione che arriva
    entra comunque in agenda: Treatwell l'ha già confermata alla cliente.
    """
    flagged = card.get("blacklisted_at")
    if not flagged:
        return
    from apps.clients.blacklist import blacklist_new_client  # lazy

    try:
        since = parse_datetime(str(flagged))
    except ValueError:  # data scritta male: vale da adesso
        since = None
    if since is not None and timezone.is_naive(since):
        since = timezone.make_aware(since)
    blacklist_new_client(client, since=since, reason=BLACKLIST_REASON)
