"""Parametri delle rotte dell'agenda: date di query, voci della ricerca, sede,
visite e operatrici lette con il controllo della sede di chi chiama."""

import datetime as dt
import json

from django.utils.dateparse import parse_date
from ninja.errors import HttpError

from apps.core.models import Location
from common.permissions import allowed_location_ids, can_see_location, requested_location, visible_or_404
from common.utils import salon_get

from ..models import Appointment
from ..schemas import MAX_ITEMS_PER_REQUEST, MAX_YEAR, MIN_YEAR
from ..services import stay


def _parse_day(value: str) -> dt.date:
    """Giorno da un parametro di query: 400 per ogni data che non sta in piedi.

    `parse_date` restituisce None solo per il formato sbagliato: una data ben
    scritta ma inesistente («2026-02-30») solleva ValueError, e un anno al
    limite (9999-12-30) faceva traboccare l'aritmetica dei giorni. Entrambi
    arrivavano all'utente come 500, anche sull'endpoint pubblico.
    """
    try:
        day = parse_date(value or "")
    except ValueError:
        day = None
    if day is None or not (MIN_YEAR <= day.year <= MAX_YEAR):
        raise HttpError(400, "Data non valida (atteso YYYY-MM-DD)")
    return day


def _as_optional_id(value):
    """int positivo, None se assente. Rifiuta tutto il resto con 400.

    `True` è un int per Python ma non è un id: senza il controllo su bool
    passerebbe come service_id=1.
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HttpError(400, "Parametro items non valido")
    return value


def _parse_items_param(raw: str) -> list[dict]:
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        raise HttpError(400, "Parametro items non valido")
    if not isinstance(data, list) or not data:
        raise HttpError(400, "Parametro items non valido")
    if len(data) > MAX_ITEMS_PER_REQUEST:
        raise HttpError(400, f"Troppi servizi nella richiesta (massimo {MAX_ITEMS_PER_REQUEST})")
    items = []
    for entry in data:
        if not isinstance(entry, dict) or "service_id" not in entry:
            raise HttpError(400, "Parametro items non valido")
        service_id = _as_optional_id(entry["service_id"])
        if service_id is None:
            raise HttpError(400, "Parametro items non valido")
        items.append(
            {"service_id": service_id, "operator_id": _as_optional_id(entry.get("operator_id"))}
        )
    return items


def _get_location(ctx, location_id) -> Location | None:
    """La sede indicata (404 se non è del salone, 403 se chi chiama non la vede); None senza."""
    return requested_location(ctx, location_id)


def _get_visit_location(ctx, location_id) -> Location | None:
    """La sede di una visita nuova (prenotazione, import, ricerca degli orari).

    Con `location_id` è `_get_location`. Senza, per chi vede tutte le sedi resta
    None, come prima; per chi è limitato ad alcune sedi è la sua, se ne ha una
    sola, altrimenti 400. Una visita senza sede compare in ogni sede e la
    ricerca senza sede guarda le operatrici di tutte: con una chiamata fatta a
    mano la receptionist di Nord prenotava (o importava) su un'operatrice di
    Sud una visita che poi vedeva e gestiva da Nord (rilievo 18).
    """
    if location_id:
        return _get_location(ctx, location_id)
    mine = allowed_location_ids(ctx)
    if mine is None:
        return None
    # una sede chiusa fra le sue non conta: lì non si prenota più
    places = list(Location.objects.filter(salon=ctx.salon, id__in=mine, closed_at__isnull=True)[:2])
    if len(places) == 1:
        return places[0]
    raise HttpError(400, "Scegli la sede della visita")


def _get_appointment(ctx, appointment_id) -> Appointment:
    """La visita del salone, se chi chiama ne vede la sede; 404 altrimenti, come
    per una visita di un altro salone."""
    return visible_or_404(ctx, salon_get(Appointment, ctx, appointment_id))


def _require_whole_stay(ctx, appointment) -> None:
    """403 se la permanenza della visita comprende una sede che chi chiama non vede.

    Può passare da una sede all'altra (la cliente fa il colore in centro e il
    taglio a Nord): chi vede una sede sola non sposta le visite dell'altra.
    """
    if allowed_location_ids(ctx) is not None and any(
        not can_see_location(ctx, mate.location_id) for mate in stay.stay_of(appointment)
    ):
        raise HttpError(403, "La permanenza comprende visite di una sede a cui non hai accesso")


def _get_operator(ctx, operator_id, **extra):
    """L'operatrice del salone, se è di una sede che chi chiama vede (o senza sede)."""
    from apps.staff.models import Operator  # lazy: l'agenda dipende dallo staff

    return visible_or_404(ctx, salon_get(Operator, ctx, operator_id, **extra))
