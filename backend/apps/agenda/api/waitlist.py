"""Lista d'attesa vista dallo staff: chi aspetta, e chi è stata contattata."""

from ninja import Router

from common.auth import staff_auth
from common.permissions import allowed_location_ids, location_q, require_scope, visible_or_404
from common.utils import salon_get

from ..models import WaitlistEntry
from ..presenters import _waitlist_out
from ..schemas import WaitlistOut
from ..services import waitlist

router = Router()


@router.get("/waitlist", auth=staff_auth, response=list[WaitlistOut])
def list_waitlist(request):
    """Chi aspetta ancora un posto, dalla prima che si è iscritta. Chi nel
    frattempo ha prenotato quel servizio (con l'operatrice e nella sede chieste)
    non c'è più; se la visita viene annullata, ricompare."""
    ctx = request.auth
    require_scope(ctx, "agenda")
    entries = (
        waitlist.still_waiting(ctx.salon, WaitlistEntry.Status.ACTIVE)
        # chi vede solo alcune sedi: le attese per le loro operatrici, per
        # un'operatrice senza sede o per «qualsiasi operatrice», e per le loro
        # sedi o per «qualsiasi sede»
        .filter(location_q(allowed_location_ids(ctx), "operator__location"))
        .filter(location_q(allowed_location_ids(ctx), "location"))
        .select_related("client", "service", "operator", "location")
        .order_by("created_at")
    )
    return [_waitlist_out(e) for e in entries]


@router.post("/waitlist/{int:entry_id}/contacted", auth=staff_auth, response=WaitlistOut)
def waitlist_contacted(request, entry_id: int):
    ctx = request.auth
    require_scope(ctx, "agenda")
    entry = salon_get(WaitlistEntry, ctx, entry_id)
    if entry.operator_id:
        visible_or_404(ctx, entry.operator)
    visible_or_404(ctx, entry)
    return _waitlist_out(waitlist.mark_contacted(ctx.salon, entry, actor=ctx.user))
