"""Come l'agenda si mostra: la visita per lo staff e per la cliente, i regali che la
coprono, le pause, la lista d'attesa, i gesti da «torna indietro».

Solo lettura e forma dei dati: nessuna regola di dominio (quelle stanno in
`services`). Le usano le rotte dell'agenda e la scheda cliente (clients).
"""

import datetime as dt
from collections import defaultdict

from django.utils import timezone

from . import undo as undo_log
from .services import deposits


def _fmt_min(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _cabin_name(item) -> str:
    """Il nome della cabina che la voce occupa nella sede della visita, "" se nessuna.

    Quella scelta per la sede nei «Prezzi per sede», altrimenti quella del
    servizio: la stessa regola delle prenotazioni (`catalog.services.terms_for`).
    Il listino della sede si guarda solo se è già stato letto con le voci
    (`service__location_overrides__cabin`: la vista giorno e le risposte su
    una visita sola, vedi `_appointment_out`); gli elenchi che non lo leggono
    (storico della cliente, cassa) mostrano la cabina del servizio, come prima,
    senza una query per voce.
    """
    from apps.catalog.services import location_override  # lazy

    if "location_overrides" in getattr(item.service, "_prefetched_objects_cache", {}):
        override = location_override(item.service, item.appointment.location_id)
        if override is not None and override.cabin_id:
            return override.cabin.name
    return item.service.cabin.name if item.service.cabin_id else ""


def _item_out(item) -> dict:
    return {
        "id": item.id,
        "service_id": item.service_id,
        "service_name": item.service.name_it,
        "operator_id": item.operator_id,
        "operator_name": item.operator.full_name,
        "duration_min": item.duration_min,
        "soak_min": item.soak_min,
        "price": item.price,
        "order": item.order,
        # la cabina che il servizio occupa nella sede della visita (vuota se non ne ha una)
        "cabin_name": _cabin_name(item),
        # operatrice scelta da chi prenota (True) o assegnata dal sistema
        # (False); None per le visite di prima: nessun segno
        "operator_requested": item.operator_requested,
    }


def first_visit_index(salon, client_ids) -> dict | None:
    """{cliente: primo giorno in salone} per il segno «Nuova» (clients.services.first_visit_days).

    Calcolato una volta per vista, come `gift_index`: le viste dell'agenda non
    fanno due query per appuntamento. None se il titolare non ha acceso il
    segno (`SalonSettings.new_client_badge`): nessuna visita è «Nuova».
    """
    from apps.clients.services import first_visit_days, new_client_badge_on  # lazy: regola dell'anagrafica

    if not new_client_badge_on(salon):
        return None
    return first_visit_days(salon, client_ids)


def is_new_client(appointment, first_days: dict | None) -> bool:
    """«Nuova»: prima del giorno di questa visita la cliente in salone non c'era mai stata.

    Il giorno della prima visita resta «Nuova» per tutte le sue visite di quel
    giorno (mani e piedi con due operatrici sono una visita sola, come in
    `client_stats`), anche dopo l'incasso. Con il segno spento (`first_days`
    None) mai.
    """
    if first_days is None:
        return False
    first = first_days.get(appointment.client_id)
    return first is None or first >= timezone.localdate(appointment.start)


def gift_index(salon, client_ids) -> dict[int, list]:
    """{client_id: [GiftCard]} delle gift card «a trattamento» attive e pagate.

    Quali carte coprono quale cliente lo decide `services.deposits.spendable_gift_cards`
    (destinataria, o acquirente senza nessun destinatario; scadenza verificata
    in lettura; saldo o sedute ancora da fare): la stessa regola con cui la
    caparra esclude i servizi già pagati da un regalo, da un pagamento in
    anticipo o da un pacchetto. Calcolata una volta per vista, così l'agenda non
    fa una query per appuntamento.
    """
    cards = deposits.spendable_gift_cards(salon, client_ids).select_related(
        "gift_service", "buyer_client", "package"
    )
    index: dict[int, list] = defaultdict(list)
    for card in cards:
        owner = card.recipient_client_id or card.buyer_client_id
        index[owner].append(card)
    return index


# Codici delle gift card: sono denaro al portatore. In agenda li vede interi solo
# chi lavora con quegli strumenti — marketing o cassa (chi fa il conto li usa
# per scalare il regalo) — come negli elenchi del marketing; per gli altri
# restano le ultime quattro cifre. Prima un'operatrice con la sola agenda li
# leggeva tutti dalle viste giorno, settimana e mese. La regola e la maschera
# sono quelle del marketing (`codes_hidden`, `mask_code`).
def _codes_hidden(viewer) -> bool:
    """Vero se chi guarda è staff senza marketing né cassa (la cliente vede i suoi)."""
    from apps.marketing.codes import codes_hidden  # lazy: regola del marketing

    return bool(codes_hidden(viewer))


def _mask_code(code: str) -> str:
    from apps.marketing.codes import mask_code  # lazy: stessa maschera del marketing

    return mask_code(code)


def _gifts_out(appointment, gifts_by_client, hide_codes: bool = False) -> list[dict]:
    """I trattamenti già pagati che coprono i servizi della visita (`appt.gifts`).

    Le chiavi di sempre (gift_card_id, code, service_id, service_name, balance,
    from_name) restano identiche: la cassa precompila i pagamenti con queste.
    Le altre dicono che cosa si sta guardando — un regalo, un trattamento pagato
    in anticipo, le sedute di un pacchetto — e quante sedute restano: la
    reception deve vedere che il servizio è già pagato, e la cassa quanto
    scalare per una seduta (`session_value`) e se la riga è pagata per intero
    (`covers_line`).
    """
    cards = gifts_by_client.get(appointment.client_id) or []
    if not cards:
        return []
    from apps.marketing.gift_cards import covers_line  # lazy: regola del marketing

    service_ids = {item.service_id for item in appointment.items.all()}
    return [
        {
            "gift_card_id": card.id,
            "code": _mask_code(card.code) if hide_codes else card.code,
            "service_id": card.gift_service_id,
            "service_name": card.gift_service.name_it,
            "balance": card.balance,
            # «In regalo da…» solo se l'ha comprata qualcun altro: una carta
            # comprata per sé mostrava alla cliente «In regalo da» sé stessa.
            "from_name": (
                card.buyer_client.full_name
                if card.buyer_client_id and card.buyer_client_id != appointment.client_id
                else ""
            ),
            "kind": card.kind,
            "sessions_total": card.sessions_total,
            "sessions_left": card.sessions_left,
            "session_value": card.session_value,
            "covers_line": covers_line(card),
            "package_name": card.package.name if card.package_id else "",
            "expires_at": card.expires_at,
        }
        for card in cards
        if card.gift_service_id in service_ids
    ]


def _items_with_cabins(appointment):
    """Le voci della visita. Se chi chiama non le ha già lette (le risposte su una
    visita sola), si leggono insieme al listino per sede dei loro servizi: la
    cabina della sede della visita (`_cabin_name`) costa due query per visita,
    non una per voce. Le voci già lette (gli elenchi) restano come sono."""
    items = appointment.items.all()
    if "items" not in getattr(appointment, "_prefetched_objects_cache", {}):
        items = items.prefetch_related("service__location_overrides__cabin")
    return items


# `first_days` non passato: si legge per questa visita. None vuol dire «segno spento».
_FIRST_DAYS_UNREAD = object()


def _appointment_out(appointment, gifts_by_client=None, viewer=None, first_days=_FIRST_DAYS_UNREAD) -> dict:
    """La visita come la vede lo staff. `viewer` (il contesto di chi chiede)
    decide se i codici delle gift card escono interi: senza, restano interi.
    `first_days` (`first_visit_index`) serve al segno «Nuova»: chi serializza
    molte visite lo calcola una volta (None = segno spento); senza, lo si legge
    per questa."""
    client = appointment.client
    if gifts_by_client is None:
        gifts_by_client = gift_index(appointment.salon, [appointment.client_id])
    if first_days is _FIRST_DAYS_UNREAD:
        first_days = first_visit_index(appointment.salon, [appointment.client_id])
    return {
        "id": appointment.id,
        "client": {
            "id": client.id,
            "full_name": client.full_name,
            "phone": client.phone,
            "blacklisted": bool(client.blacklisted_at),
        },
        "client_is_new": is_new_client(appointment, first_days),
        "client_note": appointment.client_note,
        "operator_id": appointment.operator_id,
        "location_id": appointment.location_id,
        "start": appointment.start,
        "end": appointment.end,
        "status": appointment.status,
        "deposit_status": appointment.deposit_status,
        "deposit_amount": appointment.deposit_amount,
        "deposit_refunded_amount": appointment.deposit_refunded_amount,
        "deposit_credit": appointment.deposit_credit,
        "deposit_due_at": appointment.deposit_due_at,
        "deposit_payment_link": appointment.deposit_payment_link or "",
        "total_duration_min": appointment.total_duration_min,
        "total_price": appointment.total_price,
        "note": appointment.note,
        "flexible": appointment.flexible,
        "created_via": appointment.created_via,
        "cancel_reason": appointment.cancel_reason,
        "cancelled_late": appointment.cancelled_late,
        "removed_from_agenda_at": appointment.removed_from_agenda_at,
        "auto_released": appointment.auto_released,
        "forced": appointment.forced,
        # Conto unico: la vendita di un'altra visita della cliente che ha
        # incassato anche questa (la visita è chiusa e non ha una vendita sua).
        "paid_in_sale_id": appointment.paid_in_sale_id,
        "items": [_item_out(item) for item in _items_with_cabins(appointment)],
        "gifts": _gifts_out(appointment, gifts_by_client, _codes_hidden(viewer)),
        "updated_at": appointment.updated_at,
    }


def _pause_out(pause) -> dict:
    return {
        "id": pause.id,
        "operator_id": pause.operator_id,
        "operator_name": pause.operator.full_name,
        "start": pause.start,
        "duration_min": pause.duration_min,
        "note": pause.note,
    }


def _waitlist_out(entry) -> dict:
    return {
        "id": entry.id,
        "client_id": entry.client_id,
        "client_name": entry.client.full_name,
        "service_id": entry.service_id,
        "service_name": entry.service.name_it,
        "service_name_en": entry.service.name_en,
        "operator_id": entry.operator_id,
        "operator_name": entry.operator.full_name if entry.operator else None,
        "preference": entry.preference,
        "exact_days": entry.exact_days,
        "exact_time": entry.exact_time,
        "status": entry.status,
        "contacted_at": entry.contacted_at,
        "created_at": entry.created_at,
        "location_id": entry.location_id,
        "location_name": entry.location.name if entry.location_id else None,
    }


def _undo_out(entry) -> dict:
    return {
        "id": entry.id,
        "kind": entry.kind,
        "label": entry.label,
        "created_at": entry.created_at,
        "expires_at": entry.created_at
        + dt.timedelta(minutes=undo_log.UNDO_WINDOW_MINUTES),
    }


def client_main_place(salon):
    """La sede principale se la web app ha più sedi prenotabili, altrimenti None.

    È il «contesto» di `_client_appointment_out`: con più sedi ogni visita dice
    la sua (rilievo #34), e quella senza sede è della principale; con una sede
    sola la sede non si dice, come prima. Si calcola una volta per richiesta.
    """
    from apps.core.services import online_locations

    places = online_locations(salon)
    return places[0] if len(places) > 1 else None


def _client_place_out(appointment, main_place) -> dict | None:
    if main_place is None:
        return None
    place = appointment.location if appointment.location_id else main_place
    return {"id": place.id, "name": place.name, "address": place.address, "phone": place.phone}


def _client_appointment_out(appointment, gifts_by_client=None, main_place=None) -> dict:
    """La visita per la web app. `main_place` è `client_main_place(salon)`:
    senza, la sede non si dice (`location` null)."""
    return {
        "id": appointment.id,
        "start": appointment.start,
        "end": appointment.end,
        "status": appointment.status,
        "operator": {
            "id": appointment.operator_id,
            "name": appointment.operator.full_name,
        },
        "services": [
            {
                "service_id": item.service_id,
                "operator_id": item.operator_id,
                "name": item.service.name_it,
                "name_en": item.service.name_en,
                "duration_min": item.duration_min,
                "price": item.price,
            }
            for item in appointment.items.all()
        ],
        "total_price": appointment.total_price,
        "deposit_status": appointment.deposit_status,
        "deposit_amount": appointment.deposit_amount,
        "deposit_due_at": appointment.deposit_due_at,
        "deposit_payment_link": appointment.deposit_payment_link or "",
        "auto_released": appointment.auto_released,
        "gifts": _gifts_out(appointment, gifts_by_client or {}),
        "location": _client_place_out(appointment, main_place),
    }
