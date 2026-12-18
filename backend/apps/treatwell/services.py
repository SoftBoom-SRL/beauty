"""Quello che la dashboard legge e cambia del collegamento Treatwell."""

import datetime as dt

from django.utils import timezone
from ninja.errors import HttpError

from apps.catalog.models import Service
from apps.core.models import Location
from apps.core.services import log_activity
from apps.staff.models import Operator

from . import bridge, mapping, signals
from .models import TreatwellConnection, TreatwellOp

# Oltre questo silenzio il plugin si considera spento anche se il processo dei
# WebSocket non ha fatto in tempo a segnarlo (riavvio, rete caduta).
ONLINE_WINDOW = dt.timedelta(minutes=3)


def status(salon) -> dict:
    conn = TreatwellConnection.objects.filter(salon=salon).first()
    if conn is None or not conn.paired:
        return {
            "paired": False,
            "online": False,
            "pairing_active": bool(conn and conn.pairing_expires_at and conn.pairing_expires_at > timezone.now()),
        }
    online = conn.online and bool(conn.last_seen_at and conn.last_seen_at > timezone.now() - ONLINE_WINDOW)
    counts = {
        s: TreatwellOp.objects.filter(salon=salon, status=s).count()
        for s in (TreatwellOp.Status.PENDING, TreatwellOp.Status.SENT, TreatwellOp.Status.BLOCKED, TreatwellOp.Status.FAILED)
    }
    return {
        "paired": True,
        "online": online,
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
        "location_id": conn.location_id,
        "last_error": conn.last_error,
        "ops": {
            "pending": counts[TreatwellOp.Status.PENDING] + counts[TreatwellOp.Status.SENT],
            "blocked": counts[TreatwellOp.Status.BLOCKED],
            "failed": counts[TreatwellOp.Status.FAILED],
        },
        "catalog_received": bool(conn.catalog),
    }


def _conn(salon) -> TreatwellConnection:
    conn = TreatwellConnection.objects.filter(salon=salon).first()
    if conn is None or not conn.paired:
        raise HttpError(409, "Il plugin dell'agenda esterna non è collegato a questo salone")
    return conn


def set_writes(salon, enabled: bool, actor) -> None:
    conn = _conn(salon)
    if conn.writes_enabled == enabled:
        return
    conn.writes_enabled = enabled
    conn.save(update_fields=["writes_enabled", "updated_at"])
    signals.forget_cache(salon.id)
    log_activity(
        salon,
        "integration.treatwell",
        "Scritture sul gestionale esterno " + ("accese" if enabled else "spente"),
        actor=actor,
    )


def connected_location_id(salon):
    """La sede collegata a Treatwell (id), o None: nessuna scelta (tutte) o non collegato."""
    return TreatwellConnection.objects.filter(salon=salon).values_list("location_id", flat=True).first()


def set_location(salon, location_id, actor) -> None:
    """Sceglie la sede che corrisponde al salone su Treatwell (None = come prima).

    Vale da subito per le prenotazioni che arrivano da Treatwell e per le
    visite prese qui da allora in poi; quelle già su Treatwell restano
    allineate come prima (vedi `outbound.plan`), nessuna si disdice là.
    """
    conn = _conn(salon)
    location = None
    if location_id is not None:
        location = Location.objects.filter(salon=salon, pk=location_id).first()
        if location is None:
            raise HttpError(404, "Sede non trovata")
    if conn.location_id == (location.id if location else None):
        return
    conn.location = location
    conn.save(update_fields=["location", "updated_at"])
    log_activity(
        salon,
        "integration.treatwell",
        "Sede collegata al gestionale esterno: "
        + (location.name if location else "nessuna scelta (sede principale, come prima)"),
        actor=actor,
        payload={"location_id": location.id if location else None},
    )


def request_from_plugin(salon, what: str, actor=None) -> None:
    """Chiede una cosa al plugin (import, elenco aggiornato, riallineamento): la riceve appena è collegato."""
    conn = _conn(salon)
    asks = [a for a in conn.pending_requests or [] if a.get("what") != what]
    conn.pending_requests = asks + [{"what": what}]
    conn.save(update_fields=["pending_requests", "updated_at"])
    if what == "import":
        log_activity(salon, "integration.treatwell", "Import dal gestionale esterno richiesto al plugin", actor=actor)
    bridge.notify(salon.id)


def mapping_view(salon) -> dict:
    conn = _conn(salon)
    staff_map = mapping.current(salon, mapping.STAFF)
    service_map = mapping.current(salon, mapping.SERVICE)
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


def save_mapping(salon, staff: list[dict], services: list[dict], actor) -> dict:
    """Abbinamenti scelti a mano. `operator_id`/`service_id` None = togli l'abbinamento."""
    _conn(salon)
    for row in staff:
        tw_id = row.get("treatwell_id")
        if row.get("operator_id") is None:
            mapping.unlink(salon, mapping.STAFF, tw_id)
            continue
        op = Operator.objects.filter(salon=salon, pk=row["operator_id"]).first()
        if op is None:
            raise HttpError(404, "Operatrice non trovata")
        mapping.link(salon, mapping.STAFF, tw_id, op)
    for row in services:
        tw_id = row.get("treatwell_id")
        if row.get("service_id") is None:
            mapping.unlink(salon, mapping.SERVICE, tw_id)
            continue
        svc = Service.objects.filter(salon=salon, pk=row["service_id"]).first()
        if svc is None:
            raise HttpError(404, "Servizio non trovato")
        mapping.link(salon, mapping.SERVICE, tw_id, svc)
    log_activity(salon, "integration.treatwell", "Abbinamento con il gestionale esterno aggiornato", actor=actor)
    # Le visite ferme per un abbinamento mancante ripartono.
    from .outbound import retry  # lazy

    for op in TreatwellOp.objects.filter(salon=salon, status=TreatwellOp.Status.BLOCKED):
        retry(op)
    return mapping_view(salon)


def recent_ops(salon, limit: int = 50) -> list[dict]:
    ops = (
        TreatwellOp.objects.filter(salon=salon)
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
