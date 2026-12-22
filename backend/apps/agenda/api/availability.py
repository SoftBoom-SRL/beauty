"""Orari liberi per lo staff: una prenotazione nuova, o «Riprogramma» di una visita."""

from ninja import Router

from common.auth import staff_auth
from common.permissions import require_scope
from ..schemas import SlotOut
# Il modulo dei servizi ha lo stesso nome della vista `availability`.
from ..services import availability as availability_services
from ..services import stay
from .params import (
    _get_appointment,
    _get_location,
    _get_visit_location,
    _parse_day,
    _parse_items_param,
    _require_whole_stay,
)

router = Router()


@router.get("/availability", auth=staff_auth, response=list[SlotOut])
def availability(
    request, date: str, items: str = "", location_id: int = None,
    exclude_appointment_id: int = None, with_stay: bool = False,
):
    """Orari liberi per una nuova prenotazione o, con `exclude_appointment_id`,
    per spostare quella visita («Riprogramma»).

    Nel secondo caso la visita non conta come occupata e il piano viene da lei
    (righe in ordine, durate e pose scritte, operatrici, servizi usciti dal
    listino compresi): `items` si ignora. Cercando col listino di oggi e con la
    visita stessa in agenda, spostarla di mezz'ora non era mai possibile e gli
    orari proposti a una visita allungata finivano in un 409 da forzare.
    Con `with_stay` si sposta tutta la permanenza (`/appointments/{id}/move-stay`):
    solo gli orari in cui, alla stessa distanza, ci stanno anche gli altri
    appuntamenti che si spostano con lei.
    """
    ctx = request.auth
    require_scope(ctx, "agenda")
    day = _parse_day(date)
    if exclude_appointment_id:
        moving = _get_appointment(ctx, exclude_appointment_id)
        if with_stay:
            _require_whole_stay(ctx, moving)
        parsed, keep_service_ids = availability_services._visit_plan(moving)
        # Qui le operatrici sono quelle della visita (`_visit_plan`), che chi
        # chiama già vede: la sede resta quella della visita, anche nessuna.
        location = _get_location(ctx, location_id) if location_id else moving.location
        return availability_services.get_free_slots(
            ctx.salon,
            day,
            parsed,
            location,
            exclude_appointment_id=moving.id,
            keep_service_ids=keep_service_ids,
            together=stay.moving_together(moving) if with_stay else (),
        )
    return availability_services.get_free_slots(
        ctx.salon,
        day,
        _parse_items_param(items),
        # senza sede, chi è limitato cerca nella sua (rilievo 18)
        location=_get_visit_location(ctx, location_id),
        # come la conferma: il banco può scegliere anche chi di solito non fa il servizio
        any_operator=True,
    )
