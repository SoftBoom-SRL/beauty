"""Quello che la dashboard legge e cambia dei collegamenti Treatwell.

Un collegamento per sede (rilievo #3): le funzioni lavorano su un collegamento
(`conn`). L'API, quando non le si dice quale, usa il primo del salone, quello
di sempre (`default_for`): per chi ha un collegamento solo non cambia niente.
"""

import datetime as dt
import secrets

from django.db import IntegrityError, transaction
from django.utils import timezone
from ninja.errors import HttpError

from apps.catalog.models import Service
from apps.core.models import ExternalRef
from apps.core.services import log_activity, open_locations
from apps.staff.models import Operator
from common.permissions import location_q

from . import bridge, mapping, signals
from .pairing import location_suffix
from .models import SOURCE, TreatwellConnection, TreatwellOp

# Oltre questo silenzio il plugin si considera spento anche se il processo dei
# WebSocket non ha fatto in tempo a segnarlo (riavvio, rete caduta).
ONLINE_WINDOW = dt.timedelta(minutes=3)


def primary(salon) -> TreatwellConnection | None:
    """Il primo collegamento del salone (quello di prima delle sedi), se c'è."""
    return TreatwellConnection.objects.select_related("salon").filter(salon=salon, ref_source=SOURCE).first()


def visible(salon, location_ids=None):
    """I collegamenti del salone che vede chi ha le sedi `location_ids` (None = tutte).

    Quelli senza sede («tutte le sedi») li vedono tutti, come le visite senza sede.
    """
    return (
        TreatwellConnection.objects.select_related("salon", "location")
        .filter(salon=salon)
        .filter(location_q(location_ids))
        .order_by("id")
    )


def default_for(salon, location_ids=None) -> TreatwellConnection | None:
    """Il collegamento su cui lavora una richiesta che non ne indica uno.

    Il primo del salone, se chi chiama ne vede la sede; altrimenti il primo che
    vede (chi lavora solo a Monza apre il pannello sul collegamento di Monza).
    """
    conns = list(visible(salon, location_ids))
    return next((c for c in conns if c.is_primary), None) or (conns[0] if conns else None)


def _online(conn) -> bool:
    return conn.online and bool(conn.last_seen_at and conn.last_seen_at > timezone.now() - ONLINE_WINDOW)


def _ops(conn) -> dict:
    counts = {
        s: TreatwellOp.objects.filter(salon_id=conn.salon_id, status=s, **conn.owned()).count()
        for s in (TreatwellOp.Status.PENDING, TreatwellOp.Status.SENT, TreatwellOp.Status.BLOCKED, TreatwellOp.Status.FAILED)
    }
    return {
        "pending": counts[TreatwellOp.Status.PENDING] + counts[TreatwellOp.Status.SENT],
        "blocked": counts[TreatwellOp.Status.BLOCKED],
        "failed": counts[TreatwellOp.Status.FAILED],
    }


def _summary(conn) -> dict:
    """Una riga dell'elenco dei collegamenti (una per sede collegata)."""
    return {
        "id": conn.id,
        "primary": conn.is_primary,
        "location_id": conn.location_id,
        "paired": conn.paired,
        "online": conn.paired and _online(conn),
        "treatwell_logged_in": conn.paired and conn.treatwell_logged_in,
        "writes_enabled": conn.writes_enabled,
        "last_error": conn.last_error if conn.paired else "",
        "ops": _ops(conn) if conn.paired else None,
    }


def status(salon, conn: TreatwellConnection | None, *, location_ids=None) -> dict:
    """Lo stato di un collegamento (None: nessuno, «non collegato») e l'elenco di
    quelli che vede chi ha le sedi `location_ids`.

    I campi di sempre descrivono il collegamento scelto; `connection_id`,
    `primary` e `connections` sono in più, per la dashboard con più sedi.
    """
    extra = {
        "connection_id": conn.id if conn else None,
        "primary": conn.is_primary if conn else True,
        "location_id": conn.location_id if conn else None,
        "connections": [_summary(c) for c in visible(salon, location_ids)],
    }
    if conn is None or not conn.paired:
        return {
            "paired": False,
            "online": False,
            "pairing_active": bool(conn and conn.pairing_expires_at and conn.pairing_expires_at > timezone.now()),
            **extra,
        }
    return {
        "paired": True,
        "online": _online(conn),
        "pairing_active": False,
        "treatwell_logged_in": conn.treatwell_logged_in,
        "treatwell_user": conn.treatwell_user,
        "venue_id": conn.venue_id,
        "plugin_version": conn.plugin_version,
        "paired_at": conn.bridge_key_created_at,
        "last_seen_at": conn.last_seen_at,
        "last_change_at": conn.last_change_at,
        "imported_at": conn.imported_at,
        "writes_enabled": conn.writes_enabled,
        "last_error": conn.last_error,
        "ops": _ops(conn),
        "catalog_received": bool(conn.catalog),
        **extra,
    }


def _paired(conn) -> TreatwellConnection:
    if conn is None or not conn.paired:
        raise HttpError(409, "Il plugin dell'agenda esterna non è collegato a questo salone")
    return conn


def set_writes(conn, enabled: bool, actor) -> None:
    conn = _paired(conn)
    if conn.writes_enabled == enabled:
        return
    conn.writes_enabled = enabled
    conn.writes_since = timezone.now() if enabled else None
    conn.save(update_fields=["writes_enabled", "writes_since", "updated_at"])
    signals.forget_cache(conn.salon_id)
    if enabled:
        # Le visite future prese qui a scritture spente restavano libere là per sempre
        # (06-22 della revisione del 22/12/2026). Prima si rilegge l'agenda di là, così
        # quelle che ci sono già si riconoscono invece di prenotarle una seconda volta.
        request_from_plugin(conn, "resync")
    log_activity(
        conn.salon,
        "integration.treatwell",
        "Scritture sul gestionale esterno " + ("accese" if enabled else "spente") + location_suffix(conn),
        actor=actor,
        location=conn.location_id,
    )


def set_location(conn, location_id, actor) -> None:
    """Sceglie la sede che corrisponde al salone su Treatwell (None = come prima).

    Vale da subito per le prenotazioni che arrivano da Treatwell e per le
    visite prese qui da allora in poi; quelle già su Treatwell restano
    allineate come prima (vedi `outbound.plan`), nessuna si disdice là.
    Con più sedi collegate ogni collegamento ha la sua sede: «nessuna scelta»
    (tutte le sedi) non si può, e una sede già collegata nemmeno.
    """
    conn = _paired(conn)
    salon = conn.salon
    location = None
    if location_id is not None:
        location = open_locations(salon).filter(pk=location_id).first()
        if location is None:
            raise HttpError(404, "Sede non trovata")
    if conn.location_id == (location.id if location else None):
        return
    others = TreatwellConnection.objects.filter(salon=salon).exclude(pk=conn.pk)
    if location is None and others.exists():
        raise HttpError(400, "Con più sedi collegate ogni collegamento ha la sua sede")
    if location is not None and others.filter(location=location).exists():
        raise HttpError(409, f"La sede {location.name} è già collegata al gestionale esterno")
    conn.location = location
    try:
        with transaction.atomic():
            conn.save(update_fields=["location", "updated_at"])
    except IntegrityError:  # un altro collegamento l'ha presa nello stesso istante
        raise HttpError(409, "La sede è già collegata al gestionale esterno") from None
    log_activity(
        salon,
        "integration.treatwell",
        "Sede collegata al gestionale esterno: "
        + (location.name if location else "nessuna scelta (sede principale, come prima)"),
        actor=actor,
        location=location,
        payload={"location_id": location.id if location else None, "connection_id": conn.id},
    )


def add_connection(salon, location_id, actor) -> TreatwellConnection:
    """Un collegamento nuovo per un'altra sede: la sua venue, il suo plugin, le sue scritture.

    Solo con più sedi, e solo se ogni collegamento che c'è ha già la sua sede:
    con quello di sempre su «tutte le sedi» le visite della sede nuova
    andrebbero a due venue. Si chiede prima di scegliergli una sede. Il
    collegamento nasce scollegato e con le scritture spente; i suoi abbinamenti
    sono suoi (`ref_source`). Senza nessun collegamento, è il primo.
    """
    location = open_locations(salon).filter(pk=location_id).first()
    if location is None:
        raise HttpError(404, "Sede non trovata")
    if open_locations(salon).count() < 2:
        raise HttpError(400, "Si collega un'altra sede solo quando il salone ne ha più di una")
    from apps.agenda.services.locking import lock_salon  # lazy

    try:
        with transaction.atomic():
            # Due «collega un'altra sede» insieme non passano entrambi i controlli.
            lock_salon(salon)
            existing = list(TreatwellConnection.objects.filter(salon=salon))
            if any(c.location_id is None for c in existing):
                raise HttpError(
                    400,
                    "Il collegamento che c'è vale per tutte le sedi: scegli prima la sua sede, poi collega l'altra",
                )
            if any(c.location_id == location.id for c in existing):
                raise HttpError(409, f"La sede {location.name} è già collegata al gestionale esterno")
            source = f"{SOURCE}:{secrets.token_hex(6)}" if existing else SOURCE
            conn = TreatwellConnection.objects.create(salon=salon, location=location, ref_source=source)
    except IntegrityError:
        raise HttpError(409, f"La sede {location.name} è già collegata al gestionale esterno") from None
    log_activity(
        salon,
        "integration.treatwell",
        f"Collegamento al gestionale esterno aggiunto per la sede {location.name}",
        actor=actor,
        location=location,
        payload={"connection_id": conn.id, "location_id": location.id},
    )
    return conn


def remove_connection(conn, actor) -> None:
    """Toglie il collegamento di una sede aggiunta dopo la prima.

    Il plugin di quella sede smette di lavorare (la sua chiave non vale più), le
    sue operazioni in coda e i suoi abbinamenti si cancellano. Le visite restano
    in agenda e su Treatwell non si tocca niente. Il primo collegamento non si
    toglie: si scollega il plugin, come sempre.
    """
    if conn.is_primary:
        raise HttpError(400, "Il primo collegamento non si toglie: scollega il plugin")
    salon = conn.salon
    name = conn.location.name if conn.location_id else ""
    with transaction.atomic():
        ExternalRef.objects.filter(salon=salon, source=conn.ref_source).delete()
        conn.delete()  # visite collegate e operazioni di questo collegamento (CASCADE)
    signals.forget_cache(salon.id)
    # Il plugin di quella sede, se è collegato adesso, se ne accorge subito.
    bridge.notify(salon.id)
    log_activity(
        salon,
        "integration.treatwell",
        "Collegamento al gestionale esterno tolto" + (f" per la sede {name}" if name else ""),
        actor=actor,
        location=conn.location_id,
    )


def request_from_plugin(conn, what: str, actor=None) -> None:
    """Chiede una cosa al plugin: la serve appena è collegato (`worker.Worker`).

    «import», «catalog» (l'elenco aggiornato), «resync» (rileggere l'agenda di là e
    scriverci ciò che manca) e «reread» (solo rileggerla). `at` distingue una
    richiesta nuova da quella uguale che il plugin sta già servendo.
    """
    conn = _paired(conn)
    with transaction.atomic():
        locked = TreatwellConnection.objects.select_for_update().only("id", "pending_requests").get(pk=conn.pk)
        asks = [a for a in locked.pending_requests or [] if a.get("what") != what]
        conn.pending_requests = asks + [{"what": what, "at": timezone.now().isoformat()}]
        conn.save(update_fields=["pending_requests", "updated_at"])
    if what == "import":
        log_activity(
            conn.salon, "integration.treatwell", "Import dal gestionale esterno richiesto al plugin" + location_suffix(conn),
            actor=actor, location=conn.location_id,
        )
    bridge.notify(conn.salon_id)


def mappings_changed(conn) -> None:
    """Riparte quello che aspettava un abbinamento, e l'avviso resta solo per chi manca ancora."""
    from . import inbound, outbound  # lazy

    for op in TreatwellOp.objects.filter(salon=conn.salon, status=TreatwellOp.Status.BLOCKED, **conn.owned()):
        outbound.retry(op)
    inbound.note_unmapped_staff(conn)


def mapping_view(conn) -> dict:
    conn = _paired(conn)
    salon = conn.salon
    staff_map = mapping.current(salon, mapping.STAFF, source=conn.ref_source)
    service_map = mapping.current(salon, mapping.SERVICE, source=conn.ref_source)
    catalog = conn.catalog or {}
    return {
        "staff": [
            {"treatwell_id": s["id"], "name": s.get("name") or "", "operator_id": staff_map.get(s["id"])}
            for s in catalog.get("staff") or []
        ],
        "services": [
            {
                "treatwell_id": s["id"],
                "name": s.get("name") or "",
                "category": s.get("category") or "",
                "service_id": service_map.get(s["id"]),
            }
            for s in catalog.get("services") or []
        ],
        "operators": [
            {"id": op.id, "name": op.full_name}
            for op in Operator.objects.filter(salon=salon, active=True).order_by("order", "id")
        ],
        "local_services": [
            {"id": svc.id, "name": svc.name_it}
            for svc in Service.objects.filter(salon=salon, archived_at__isnull=True).order_by("name_it")
        ],
    }


def save_mapping(conn, staff: list[dict], services: list[dict], actor) -> dict:
    """Abbinamenti scelti a mano. `operator_id`/`service_id` None = togli l'abbinamento."""
    conn = _paired(conn)
    salon = conn.salon
    source = conn.ref_source
    for row in staff:
        tw_id = row.get("treatwell_id")
        if row.get("operator_id") is None:
            mapping.unlink(salon, mapping.STAFF, tw_id, source=source)
            continue
        op = Operator.objects.filter(salon=salon, pk=row["operator_id"]).first()
        if op is None:
            raise HttpError(404, "Operatrice non trovata")
        mapping.link(salon, mapping.STAFF, tw_id, op, source=source)
    for row in services:
        tw_id = row.get("treatwell_id")
        if row.get("service_id") is None:
            mapping.unlink(salon, mapping.SERVICE, tw_id, source=source)
            continue
        svc = Service.objects.filter(salon=salon, pk=row["service_id"]).first()
        if svc is None:
            raise HttpError(404, "Servizio non trovato")
        mapping.link(salon, mapping.SERVICE, tw_id, svc, source=source)
    log_activity(
        salon, "integration.treatwell", "Abbinamento con il gestionale esterno aggiornato" + location_suffix(conn),
        actor=actor, location=conn.location_id,
    )
    mappings_changed(conn)
    if staff or services:
        # Le prenotazioni di un'operatrice non abbinata erano state saltate: abbinata,
        # non entravano lo stesso finché qualcuno non riallineava (06-14 della revisione
        # del 22/12/2026).
        request_from_plugin(conn, "reread")
    return mapping_view(conn)


def recent_ops(conn, limit: int = 50) -> list[dict]:
    if conn is None:
        return []
    ops = (
        TreatwellOp.objects.filter(salon_id=conn.salon_id, **conn.owned())
        .exclude(status=TreatwellOp.Status.SUPERSEDED)
        .select_related("appointment__client")
        .order_by("-id")[:limit]
    )
    return [
        {
            "id": op.id,
            "kind": op.kind,
            "status": op.status,
            "appointment_id": op.appointment_id,
            "client_name": op.appointment.client.full_name if op.appointment else "",
            "start": op.appointment.start if op.appointment else None,
            "error": op.last_error,
            "conflict": op.conflict,
            "created_at": op.created_at,
            "done_at": op.done_at,
        }
        for op in ops
    ]
