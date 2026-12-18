"""Rotte del collegamento Treatwell: pannello in dashboard e collegamento del plugin.

Il plugin non usa queste rotte per lavorare (usa il WebSocket `/ws/treatwell`):
qui c'è solo lo scambio codice → chiave, che fa una volta.

Un collegamento per sede (rilievo #3): ogni rotta del pannello accetta
`?connection_id=` per dire su quale lavorare; senza, lavora sul primo del
salone, quello di sempre (la dashboard di prima non lo manda). Il collegamento
di una sede che chi chiama non vede risponde 404, come le visite.
"""

from django.conf import settings
from ninja import Router
from ninja.errors import HttpError

from common import ratelimit
from common.auth import staff_auth
from common.permissions import (
    allowed_location_ids,
    can_see_location,
    require_location,
    require_scope,
    visible_or_404,
)
from common.schemas import OkOut
from common.utils import salon_get

from . import outbound, pairing, services
from .models import TreatwellConnection, TreatwellOp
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
    TreatwellConnectionIn,
    TreatwellLocationIn,
)

router = Router(tags=["treatwell"])

REQUESTS = {"import", "catalog", "resync"}


def _connection(ctx, connection_id=None) -> TreatwellConnection | None:
    """Il collegamento chiesto, o quello di default (`services.default_for`); None se non ce n'è."""
    if connection_id is None:
        return services.default_for(ctx.salon, allowed_location_ids(ctx))
    return visible_or_404(ctx, salon_get(TreatwellConnection, ctx, connection_id))


def _status(ctx, conn):
    return services.status(ctx.salon, conn, location_ids=allowed_location_ids(ctx))


@router.get("/status", auth=staff_auth, response=StatusOut)
def treatwell_status(request, connection_id: int | None = None):
    """Plugin collegato o no, acceso o spento, login a Treatwell, operazioni in coda.

    Del collegamento `connection_id` (senza: il primo del salone), più l'elenco
    `connections` di tutti, uno per sede collegata.
    """
    ctx = request.auth
    require_scope(ctx, "integrations")
    return _status(ctx, _connection(ctx, connection_id))


@router.post("/pairing", auth=staff_auth, response=PairingCodeOut)
def treatwell_pairing_code(request, connection_id: int | None = None):
    """Codice per collegare il plugin di questo computer (o da digitare nel plugin).

    Per il collegamento `connection_id`, cioè per la sua sede; senza, per il primo
    del salone (creato se non c'è).
    """
    ctx = request.auth
    require_scope(ctx, "integrations")
    conn = _connection(ctx, connection_id)
    if conn is None and TreatwellConnection.objects.filter(salon=ctx.salon).exists():
        # Ci sono collegamenti, ma di sedi che chi chiama non vede.
        raise HttpError(403, "Non hai accesso a questa sede")
    return pairing.new_code(ctx.salon, ctx.user, conn=conn)


@router.post("/pair", response=PairOut)
def treatwell_pair(request, payload: PairIn):
    """Il plugin scambia il codice con la sua chiave. Pubblica, con un tetto per IP.

    `salon_name` è il salone; con più sedi collegate, salone e sede.
    """
    ratelimit.enforce(
        f"treatwell-pair:{ratelimit.client_ip(request)}", 10, 600, "Troppi tentativi: riprova fra qualche minuto"
    )
    done = pairing.redeem(payload.code)
    if done is None:
        raise HttpError(400, "Codice non valido o scaduto: generane uno nuovo dalla dashboard")
    conn, key = done
    ws_url = settings.TREATWELL_WS_URL or request.build_absolute_uri("/ws/treatwell").replace("http", "ws", 1)
    return {"key": key, "salon_id": conn.salon_id, "salon_name": pairing.display_name(conn), "ws_url": ws_url}


@router.delete("/connection", auth=staff_auth, response=StatusOut)
def treatwell_disconnect(request, connection_id: int | None = None):
    """Scollega il plugin del collegamento (senza `connection_id`: il primo): la sua chiave smette di valere."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    conn = _connection(ctx, connection_id)
    if conn is not None:
        pairing.disconnect(ctx.salon, ctx.user, conn=conn)
    return _status(ctx, conn)


@router.post("/connections", auth=staff_auth, response=StatusOut)
def treatwell_add_connection(request, payload: TreatwellConnectionIn):
    """Collega un'altra sede a un altro salone su Treatwell: un collegamento nuovo, scollegato.

    Risponde lo stato del collegamento nuovo (`connection_id`), da collegare con
    `POST /pairing?connection_id=` dal computer di quella sede. Scritture spente.
    400 con una sede sola, o se il collegamento che c'è vale per tutte le sedi
    (si sceglie prima la sua sede); 409 se la sede è già collegata; 404 per una
    sede di un altro salone; 403 per una sede che chi chiama non vede.
    """
    ctx = request.auth
    require_scope(ctx, "integrations")
    require_location(ctx, payload.location_id)
    conn = services.add_connection(ctx.salon, payload.location_id, ctx.user)
    return _status(ctx, conn)


@router.delete("/connections/{connection_id}", auth=staff_auth, response=OkOut)
def treatwell_remove_connection(request, connection_id: int):
    """Toglie il collegamento di una sede aggiunta dopo la prima.

    Il suo plugin smette di lavorare, le sue operazioni in coda e i suoi
    abbinamenti si cancellano; le visite restano in agenda e su Treatwell non si
    tocca niente. 400 per il primo collegamento (si scollega, non si toglie).
    """
    ctx = request.auth
    require_scope(ctx, "integrations")
    services.remove_connection(_connection(ctx, connection_id), ctx.user)
    return {"ok": True}


@router.put("/settings", auth=staff_auth, response=StatusOut)
def treatwell_settings(request, payload: SettingsIn, connection_id: int | None = None):
    """Accende o spegne le scritture su Treatwell (prenotazioni, spostamenti, disdette) del collegamento."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    conn = _connection(ctx, connection_id)
    services.set_writes(conn, payload.writes_enabled, ctx.user)
    return _status(ctx, conn)


@router.put("/location", auth=staff_auth, response=StatusOut)
def treatwell_location(request, payload: TreatwellLocationIn, connection_id: int | None = None):
    """Sceglie la sede del salone collegata a Treatwell (null = come prima).

    Le prenotazioni prese su Treatwell arrivano in quella sede; da qui verso
    Treatwell si prenotano solo le visite di quella sede (con la principale,
    anche quelle senza sede). Le visite già su Treatwell restano allineate.
    Chi è limitato ad alcune sedi la sposta solo fra le sue (403 altrimenti).
    Con più sedi collegate (`connection_id`) ogni collegamento ha la sua sede:
    null → 400, una sede già collegata → 409.
    """
    ctx = request.auth
    require_scope(ctx, "integrations")
    conn = _connection(ctx, connection_id)
    # Profili sede: nessuno allarga quello che non ha. Chi vede solo alcune sedi
    # sposta il collegamento solo fra le sue: portarlo su una sede che non vede
    # (o toglierlo a una, o tornare a «nessuna scelta», cioè tutte) cambia
    # l'agenda di sedi che non sono sue.
    ids = allowed_location_ids(ctx)
    if ids is not None:
        current = conn.location_id if conn else None
        if payload.location_id not in ids or current not in ids:
            raise HttpError(403, "Non hai accesso a questa sede")
    services.set_location(conn, payload.location_id, ctx.user)
    return _status(ctx, conn)


@router.post("/request", auth=staff_auth, response=OkOut)
def treatwell_request(request, payload: RequestIn, connection_id: int | None = None):
    """Chiede al plugin del collegamento l'import iniziale, l'elenco aggiornato o un riallineamento dell'agenda."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    if payload.what not in REQUESTS:
        raise HttpError(400, "Richiesta sconosciuta")
    services.request_from_plugin(_connection(ctx, connection_id), payload.what, ctx.user)
    return {"ok": True}


@router.get("/mapping", auth=staff_auth, response=MappingOut)
def treatwell_mapping(request, connection_id: int | None = None):
    """Operatrici e servizi di Treatwell (della venue del collegamento) e a cosa corrispondono nel portale."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    return services.mapping_view(_connection(ctx, connection_id))


@router.put("/mapping", auth=staff_auth, response=MappingOut)
def treatwell_mapping_save(request, payload: MappingIn, connection_id: int | None = None):
    """Salva gli abbinamenti del collegamento scelti a mano (null = togli l'abbinamento)."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    return services.save_mapping(
        _connection(ctx, connection_id),
        [row.dict() for row in payload.staff],
        [row.dict() for row in payload.services],
        ctx.user,
    )


@router.get("/ops", auth=staff_auth, response=list[OpOut])
def treatwell_ops(request, connection_id: int | None = None):
    """Le ultime operazioni verso Treatwell del collegamento, con errori e conflitti."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    return services.recent_ops(_connection(ctx, connection_id))


@router.post("/ops/{op_id}/retry", auth=staff_auth, response=OkOut)
def treatwell_op_retry(request, op_id: int):
    """Rimette in coda un'operazione non riuscita o ferma."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    op = TreatwellOp.objects.filter(salon=ctx.salon, pk=op_id).select_related("connection").first()
    if op is None:
        raise HttpError(404, "Operazione non trovata")
    # Quella di una sede che chi chiama non vede è come se non ci fosse.
    conn = op.connection or services.primary(ctx.salon)
    if conn is not None and not can_see_location(ctx, conn.location_id):
        raise HttpError(404, "Operazione non trovata")
    outbound.retry(op)
    return {"ok": True}
