"""Rotte del collegamento Treatwell: pannello in dashboard e collegamento del plugin.

Il plugin non usa queste rotte per lavorare (usa il WebSocket `/ws/treatwell`):
qui c'è solo lo scambio codice → chiave, che fa una volta.

Un collegamento per sede (rilievo #3): ogni rotta del pannello accetta
`?connection_id=` per dire su quale lavorare; senza, lavora sul primo del
salone, quello di sempre (la dashboard di prima non lo manda). Il collegamento
di una sede che chi chiama non vede risponde 404, come le visite. Le scritture
seguono la regola unica dei profili sede (`_writable`): chi vede solo alcune
sedi tocca solo il collegamento di una delle sue, mai quello per tutte le sedi.
"""

from django.conf import settings
from ninja import Router
from ninja.errors import HttpError

from common import ratelimit
from common.auth import staff_auth
from common.permissions import (
    allowed_location_ids,
    can_see_location,
    location_reach,
    require_scope,
    require_within_my_locations,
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


# Profili sede: le scritture sui collegamenti seguono la regola unica
# `common.permissions.within_my_locations`, come membri, inviti e operatrici.
# Prima la applicava solo la scelta della sede: la responsabile del Mare, col
# collegamento di sempre su «tutte le sedi», ne spegneva le scritture, lo
# scollegava o lo ricollegava al suo computer, ne cambiava l'abbinamento o ne
# chiedeva l'import, e la sincronizzazione del Centro cambiava con lei.
OTHER_LOCATIONS_CONNECTION = (
    "Questo collegamento vale anche per sedi a cui non hai accesso: può gestirlo chi le vede tutte"
)
CONNECTION_LOCATION_REQUIRED = "Scegli una delle tue sedi per il collegamento"
NEW_CONNECTION_FOR_ALL = (
    "Il primo collegamento vale anche per sedi a cui non hai accesso: può collegarlo chi le vede tutte"
)


def _require_connection_within(ctx, conn) -> None:
    """403 se chi chiama è limitato e il collegamento è di un'altra sede o di tutte (sede vuota)."""
    require_within_my_locations(ctx, location_reach(conn.location_id), OTHER_LOCATIONS_CONNECTION)


def _writable(ctx, connection_id=None) -> TreatwellConnection | None:
    """Il collegamento su cui scrivere (come `_connection`), se chi chiama può toccarlo; 403 altrimenti.

    None quando non ce n'è nessuno che chi chiama vede: le funzioni dei servizi
    rispondono come prima («non collegato»). Chi vede tutte le sedi tocca tutto.
    """
    conn = _connection(ctx, connection_id)
    if conn is not None:
        _require_connection_within(ctx, conn)
    return conn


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
    conn = _writable(ctx, connection_id)
    if conn is None:
        # Nessun collegamento che chi chiama vede: il codice creerebbe il primo,
        # che vale per tutte le sedi (o, se ci sono collegamenti di sedi che non
        # vede, ricollegherebbe il primo di quelli).
        require_within_my_locations(ctx, None, NEW_CONNECTION_FOR_ALL)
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
    """Scollega il plugin del collegamento (senza `connection_id`: il primo): la sua chiave smette di valere.

    403 per chi vede solo alcune sedi, se il collegamento è per tutte le sedi."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    conn = _writable(ctx, connection_id)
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
    require_within_my_locations(ctx, location_reach(payload.location_id), CONNECTION_LOCATION_REQUIRED)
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
    services.remove_connection(_writable(ctx, connection_id), ctx.user)
    return {"ok": True}


@router.put("/settings", auth=staff_auth, response=StatusOut)
def treatwell_settings(request, payload: SettingsIn, connection_id: int | None = None):
    """Accende o spegne le scritture su Treatwell (prenotazioni, spostamenti, disdette) del collegamento.

    403 per chi vede solo alcune sedi, se il collegamento è per tutte le sedi."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    conn = _writable(ctx, connection_id)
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
    # Profili sede: nessuno allarga quello che non ha. Chi vede solo alcune sedi
    # sposta il collegamento solo fra le sue: portarlo su una sede che non vede
    # (o toglierlo a una, o tornare a «nessuna scelta», cioè tutte) cambia
    # l'agenda di sedi che non sono sue.
    conn = _writable(ctx, connection_id)
    if conn is None:
        # Nessun collegamento che chi chiama vede: per chi è limitato è il 403 di prima.
        require_within_my_locations(ctx, None)
    require_within_my_locations(ctx, location_reach(payload.location_id), CONNECTION_LOCATION_REQUIRED)
    services.set_location(conn, payload.location_id, ctx.user)
    return _status(ctx, conn)


@router.post("/request", auth=staff_auth, response=OkOut)
def treatwell_request(request, payload: RequestIn, connection_id: int | None = None):
    """Chiede al plugin del collegamento l'import iniziale, l'elenco aggiornato o un riallineamento dell'agenda.

    403 per chi vede solo alcune sedi, se il collegamento è per tutte le sedi."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    if payload.what not in REQUESTS:
        raise HttpError(400, "Richiesta sconosciuta")
    services.request_from_plugin(_writable(ctx, connection_id), payload.what, ctx.user)
    return {"ok": True}


@router.get("/mapping", auth=staff_auth, response=MappingOut)
def treatwell_mapping(request, connection_id: int | None = None):
    """Operatrici e servizi di Treatwell (della venue del collegamento) e a cosa corrispondono nel portale."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    return services.mapping_view(_connection(ctx, connection_id))


@router.put("/mapping", auth=staff_auth, response=MappingOut)
def treatwell_mapping_save(request, payload: MappingIn, connection_id: int | None = None):
    """Salva gli abbinamenti del collegamento scelti a mano (null = togli l'abbinamento).

    403 per chi vede solo alcune sedi, se il collegamento è per tutte le sedi."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    return services.save_mapping(
        _writable(ctx, connection_id),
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
    """Rimette in coda un'operazione non riuscita o ferma.

    403 per chi vede solo alcune sedi, se è del collegamento per tutte le sedi.
    409 se le scritture sul gestionale esterno sono spente: non partirebbe."""
    ctx = request.auth
    require_scope(ctx, "integrations")
    op = TreatwellOp.objects.filter(salon=ctx.salon, pk=op_id).select_related("connection").first()
    if op is None:
        raise HttpError(404, "Operazione non trovata")
    # Quella di una sede che chi chiama non vede è come se non ci fosse.
    conn = op.connection or services.primary(ctx.salon)
    if conn is not None and not can_see_location(ctx, conn.location_id):
        raise HttpError(404, "Operazione non trovata")
    if conn is not None:
        _require_connection_within(ctx, conn)
    if conn is None or not (conn.paired and conn.writes_enabled):
        raise HttpError(409, "Le scritture sul gestionale esterno sono spente: accendile, poi riprova")
    outbound.retry(op)
    return {"ok": True}
