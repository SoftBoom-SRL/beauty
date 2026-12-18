"""Rotte del collegamento Treatwell: pannello in dashboard e collegamento del plugin.

Il plugin non usa queste rotte per lavorare (usa il WebSocket `/ws/treatwell`):
qui c'è solo lo scambio codice → chiave, che fa una volta.
"""

from django.conf import settings
from ninja import Router
from ninja.errors import HttpError

from common import ratelimit
from common.auth import staff_auth
from common.permissions import allowed_location_ids, require_scope
from common.schemas import OkOut

from . import outbound, pairing, services
from .models import TreatwellOp
from .schemas import (
    MappingIn,
    MappingOut,
    OpOut,
    PairIn,
    PairingCodeOut,
    PairOut,
    RequestIn,
    SettingsIn,
    StatusOut,
    TreatwellLocationIn,
)

router = Router(tags=["treatwell"])

REQUESTS = {"import", "catalog", "resync"}


@router.get("/status", auth=staff_auth, response=StatusOut)
def treatwell_status(request):
    """Plugin collegato o no, acceso o spento, login a Treatwell, operazioni in coda."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    return services.status(ctx.salon)


@router.post("/pairing", auth=staff_auth, response=PairingCodeOut)
def treatwell_pairing_code(request):
    """Codice per collegare il plugin di questo computer (o da digitare nel plugin)."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    return pairing.new_code(ctx.salon, ctx.user)


@router.post("/pair", response=PairOut)
def treatwell_pair(request, payload: PairIn):
    """Il plugin scambia il codice con la sua chiave. Pubblica, con un tetto per IP."""
    ratelimit.enforce(
        f"treatwell-pair:{ratelimit.client_ip(request)}", 10, 600, "Troppi tentativi: riprova fra qualche minuto"
    )
    done = pairing.redeem(payload.code)
    if done is None:
        raise HttpError(400, "Codice non valido o scaduto: generane uno nuovo dalla dashboard")
    conn, key = done
    ws_url = settings.TREATWELL_WS_URL or request.build_absolute_uri("/ws/treatwell").replace("http", "ws", 1)
    return {"key": key, "salon_id": conn.salon_id, "salon_name": conn.salon.name, "ws_url": ws_url}


@router.delete("/connection", auth=staff_auth, response=StatusOut)
def treatwell_disconnect(request):
    """Scollega il plugin: la sua chiave smette di valere."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    pairing.disconnect(ctx.salon, ctx.user)
    return services.status(ctx.salon)


@router.put("/settings", auth=staff_auth, response=StatusOut)
def treatwell_settings(request, payload: SettingsIn):
    """Accende o spegne le scritture su Treatwell (prenotazioni, spostamenti, disdette)."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    services.set_writes(ctx.salon, payload.writes_enabled, ctx.user)
    return services.status(ctx.salon)


@router.put("/location", auth=staff_auth, response=StatusOut)
def treatwell_location(request, payload: TreatwellLocationIn):
    """Sceglie la sede del salone collegata a Treatwell (null = come prima).

    Le prenotazioni prese su Treatwell arrivano in quella sede; da qui verso
    Treatwell si prenotano solo le visite di quella sede (con la principale,
    anche quelle senza sede). Le visite già su Treatwell restano allineate.
    Chi è limitato ad alcune sedi la sposta solo fra le sue (403 altrimenti).
    """
    ctx = request.auth
    require_scope(ctx, "integrations")
    # Profili sede: nessuno allarga quello che non ha. Chi vede solo alcune sedi
    # sposta il collegamento solo fra le sue: portarlo su una sede che non vede
    # (o toglierlo a una, o tornare a «nessuna scelta», cioè tutte) cambia
    # l'agenda di sedi che non sono sue.
    ids = allowed_location_ids(ctx)
    if ids is not None:
        current = services.connected_location_id(ctx.salon)
        if payload.location_id not in ids or current not in ids:
            raise HttpError(403, "Non hai accesso a questa sede")
    services.set_location(ctx.salon, payload.location_id, ctx.user)
    return services.status(ctx.salon)


@router.post("/request", auth=staff_auth, response=OkOut)
def treatwell_request(request, payload: RequestIn):
    """Chiede al plugin l'import iniziale, l'elenco aggiornato o un riallineamento dell'agenda."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    if payload.what not in REQUESTS:
        raise HttpError(400, "Richiesta sconosciuta")
    services.request_from_plugin(ctx.salon, payload.what, ctx.user)
    return {"ok": True}


@router.get("/mapping", auth=staff_auth, response=MappingOut)
def treatwell_mapping(request):
    """Operatrici e servizi di Treatwell e a cosa corrispondono nel portale."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    return services.mapping_view(ctx.salon)


@router.put("/mapping", auth=staff_auth, response=MappingOut)
def treatwell_mapping_save(request, payload: MappingIn):
    """Salva gli abbinamenti scelti a mano (null = togli l'abbinamento)."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    return services.save_mapping(
        ctx.salon,
        [row.dict() for row in payload.staff],
        [row.dict() for row in payload.services],
        ctx.user,
    )


@router.get("/ops", auth=staff_auth, response=list[OpOut])
def treatwell_ops(request):
    """Le ultime operazioni verso Treatwell, con errori e conflitti."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    return services.recent_ops(ctx.salon)


@router.post("/ops/{op_id}/retry", auth=staff_auth, response=OkOut)
def treatwell_op_retry(request, op_id: int):
    """Rimette in coda un'operazione non riuscita o ferma."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    op = TreatwellOp.objects.filter(salon=ctx.salon, pk=op_id).first()
    if op is None:
        raise HttpError(404, "Operazione non trovata")
    outbound.retry(op)
    return {"ok": True}
