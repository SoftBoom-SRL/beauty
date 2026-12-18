"""Dall'agenda a Treatwell: le visite prese o cambiate qui (assistente vocale, app,
dashboard) vanno scritte anche su Treatwell, dal plugin.

Non si accodano «eventi» ma differenze: `reconcile` confronta la visita com'è
adesso con l'ultimo stato visto su Treatwell (`TreatwellAppointment.remote_*`)
e, se non coincidono, prepara l'operazione che le fa coincidere. Così una
modifica arrivata da Treatwell non torna indietro (coincide già), dieci
modifiche ravvicinate diventano un'operazione sola, e un «torna indietro»
qui produce la disdetta là senza un caso a parte.

La scrittura è asincrona: la visita è già in agenda; il plugin la porta su
Treatwell appena può (in pochi secondi se il computer del salone è acceso).
"""

import datetime as dt
import logging

from django.db import transaction
from django.utils import timezone

from apps.agenda.models import Appointment
from apps.agenda.services.locking import lock_salon
from apps.core.services import log_activity

from . import bridge, mapping
from .inbound import ACTIVE_STATES, PLACEHOLDER_SERVICE_NAME
from .models import TreatwellAppointment, TreatwellConnection, TreatwellOp

logger = logging.getLogger("youty.treatwell")

# Le visite già passate non si riscrivono: su Treatwell le chiude la reception.
PAST_GRACE = dt.timedelta(hours=2)
MAX_ATTEMPTS = 5
# Un'operazione mandata al plugin che non ha avuto esito in questo tempo non si
# rimanda da sola: potrebbe essere stata eseguita, e rimandarla prenoterebbe due
# volte. Diventa «non riuscita» e la si ritenta a mano dopo aver guardato Treatwell.
SENT_TIMEOUT = dt.timedelta(minutes=10)


class Blocked(Exception):
    """La visita non si può scrivere su Treatwell finché manca un abbinamento."""


def _writable(conn: TreatwellConnection | None) -> bool:
    return bool(conn and conn.paired and conn.writes_enabled)


def desired_items(appt: Appointment) -> list[dict]:
    """La visita come appuntamenti di Treatwell, uno per servizio, nell'ordine.

    `service_id` è None per il segnaposto «Prenotazione Treatwell» (la visita
    è arrivata da Treatwell con un servizio non abbinato): lì il servizio resta
    quello di Treatwell e non si confronta.
    """
    items = list(appt.items.select_related("service", "operator").order_by("order", "id"))
    out = []
    start = appt.start
    for order, item in enumerate(items):
        staff_id = mapping.treatwell_id_for(item.operator, mapping.STAFF)
        if staff_id is None:
            raise Blocked(f"Operatrice «{item.operator.full_name}» non abbinata al gestionale esterno")
        if item.service.name_it == PLACEHOLDER_SERVICE_NAME:
            service_id = None
        else:
            service_id = mapping.treatwell_id_for(item.service, mapping.SERVICE)
            if service_id is None:
                raise Blocked(f"Servizio «{item.service.name_it}» non abbinato al gestionale esterno")
        local = timezone.localtime(start)
        out.append(
            {
                "order": order,
                "staff_id": staff_id,
                "service_id": service_id,
                "date": f"{local:%Y-%m-%d}",
                "time": f"{local:%H:%M}",
                "duration_min": item.duration_min + item.soak_min,
            }
        )
        start = start + dt.timedelta(minutes=item.duration_min + item.soak_min)
    return out


def _matches(link: TreatwellAppointment, want: dict) -> bool:
    start = link.remote_start and timezone.localtime(link.remote_start)
    return (
        start is not None
        and f"{start:%Y-%m-%d}" == want["date"]
        and f"{start:%H:%M}" == want["time"]
        and link.remote_staff_id == want["staff_id"]
        and (want["service_id"] is None or link.remote_service_id == want["service_id"])
        and link.remote_duration_min == want["duration_min"]
        and link.remote_state in ACTIVE_STATES
    )


def _customer(appt: Appointment) -> dict:
    client = appt.client
    contact = client.contact_client if not client.phone and client.contact_client_id else None
    return {
        "treatwell_id": mapping.treatwell_id_for(client, mapping.CUSTOMER),
        "full_name": client.full_name,
        "phone": client.phone or (contact.phone if contact else ""),
        "email": client.email or "",
    }


def plan(appt: Appointment | None, links: list[TreatwellAppointment], *, in_scope: bool = True) -> tuple[str, dict] | None:
    """L'operazione che porta Treatwell allo stato della visita, o None se coincidono.

    `in_scope` falso: la visita è di un'altra sede (`mapping.serves`). Là non si
    prenota, e non resta «ferma» per operatrici che non c'entrano; ma se è già
    su Treatwell (scritta prima della scelta della sede, o arrivata da lì) la si
    tiene allineata come sempre, così una disdetta qui non lascia l'orario
    occupato là. Disdire là una visita viva solo perché ha cambiato sede no:
    la decisione resta alla reception.
    """
    live = [link for link in links if link.remote_state in ACTIVE_STATES]
    gone = appt is None or appt.status in Appointment.INACTIVE_STATUSES or appt.removed_from_agenda_at
    if gone:
        if not live:
            return None
        return TreatwellOp.Kind.CANCEL, {"treatwell_ids": [link.treatwell_id for link in live]}
    if appt.status != Appointment.Status.CONFIRMED or appt.start < timezone.now() - PAST_GRACE:
        return None
    if not live and not in_scope:
        return None
    want = desired_items(appt)
    if live and len(live) == len(want) and all(_matches(link, w) for link, w in zip(live, want)):
        return None
    payload = {
        "items": want,
        "customer": _customer(appt),
        "notes": (appt.note or "")[:500],
    }
    if not live:
        if appt.created_via == Appointment.CreatedVia.TREATWELL and links:
            # Arrivata da Treatwell e là non più attiva: è Treatwell a decidere.
            return None
        return TreatwellOp.Kind.BOOK, payload
    payload["treatwell_ids"] = [link.treatwell_id for link in live]
    return TreatwellOp.Kind.MOVE, payload


def reconcile(appointment_id: int, salon_id: int) -> TreatwellOp | None:
    """Prepara (o toglie) l'operazione su Treatwell per una visita. Idempotente."""
    conn = TreatwellConnection.objects.select_related("salon").filter(salon_id=salon_id).first()
    if not _writable(conn):
        return None
    with transaction.atomic():
        lock_salon(conn.salon)
        appt = (
            Appointment.objects.select_related("client__contact_client")
            .filter(pk=appointment_id, salon_id=salon_id)
            .first()
        )
        links = list(
            TreatwellAppointment.objects.filter(salon_id=salon_id, appointment_id=appointment_id).order_by("item_order", "id")
        )
        open_ops = list(
            TreatwellOp.objects.select_for_update()
            .filter(salon_id=salon_id, appointment_id=appointment_id, status__in=TreatwellOp.OPEN_STATUSES)
            .order_by("id")
        )
        if any(op.status == TreatwellOp.Status.SENT for op in open_ops):
            # Il plugin sta già lavorando su questa visita: si ricontrolla
            # quando arriva l'esito (vedi `apply_result`).
            return None
        in_scope = appt is None or mapping.serves(conn, appt)
        try:
            planned = plan(appt, links, in_scope=in_scope)
        except Blocked as exc:
            return _upsert(conn, appointment_id, open_ops, None, {}, blocked=str(exc))
        if planned is None:
            for op in open_ops:
                op.status = TreatwellOp.Status.SUPERSEDED
                op.save(update_fields=["status", "updated_at"])
            return None
        kind, payload = planned
        return _upsert(conn, appointment_id, open_ops, kind, payload)


def reconcile_deleted(salon_id: int, links: list[dict]) -> TreatwellOp | None:
    """Una visita cancellata davvero (es. «torna indietro» di una creazione): disdetta su Treatwell."""
    conn = TreatwellConnection.objects.filter(salon_id=salon_id).first()
    live = [link["treatwell_id"] for link in links if link["remote_state"] in ACTIVE_STATES]
    if not _writable(conn) or not live:
        return None
    op = TreatwellOp.objects.create(
        salon_id=salon_id, kind=TreatwellOp.Kind.CANCEL, payload={"treatwell_ids": live}
    )
    bridge.notify(salon_id)
    return op


def _upsert(conn, appointment_id, open_ops, kind, payload, *, blocked: str = "") -> TreatwellOp:
    op = open_ops[0] if open_ops else TreatwellOp(salon=conn.salon, appointment_id=appointment_id)
    for extra in open_ops[1:]:
        extra.status = TreatwellOp.Status.SUPERSEDED
        extra.save(update_fields=["status", "updated_at"])
    if blocked:
        op.kind = op.kind or TreatwellOp.Kind.BOOK
        op.status = TreatwellOp.Status.BLOCKED
        op.last_error = blocked[:500]
    else:
        op.kind = kind
        op.payload = payload
        op.status = TreatwellOp.Status.PENDING
        op.last_error = ""
        op.attempts = 0
        op.next_attempt_at = None
    op.save()
    if not blocked:
        bridge.notify(conn.salon_id)
    return op


def claim(salon_id: int, limit: int = 10) -> list[dict]:
    """Le operazioni da mandare al plugin adesso (segnate «inviate»).

    Una per visita alla volta, nell'ordine in cui sono nate. Le inviate da
    troppo tempo senza esito diventano «non riuscite» (vedi SENT_TIMEOUT).
    """
    now = timezone.now()
    out = []
    with transaction.atomic():
        stale = TreatwellOp.objects.select_for_update().filter(
            salon_id=salon_id, status=TreatwellOp.Status.SENT, sent_at__lt=now - SENT_TIMEOUT
        )
        for op in stale:
            op.status = TreatwellOp.Status.FAILED
            op.last_error = "Nessuna risposta dal plugin: controlla sul gestionale esterno prima di riprovare"
            op.save(update_fields=["status", "last_error", "updated_at"])
        busy = set(
            TreatwellOp.objects.filter(salon_id=salon_id, status=TreatwellOp.Status.SENT)
            .exclude(appointment_id=None)
            .values_list("appointment_id", flat=True)
        )
        candidates = (
            TreatwellOp.objects.select_for_update(skip_locked=True)
            .filter(salon_id=salon_id, status=TreatwellOp.Status.PENDING)
            .order_by("id")
        )
        for op in candidates:
            if op.next_attempt_at and op.next_attempt_at > now:
                continue
            if op.appointment_id and op.appointment_id in busy:
                continue
            op.status = TreatwellOp.Status.SENT
            op.sent_at = now
            op.attempts += 1
            op.save(update_fields=["status", "sent_at", "attempts", "updated_at"])
            busy.add(op.appointment_id)
            out.append({"id": op.id, "kind": op.kind, "appointment_id": op.appointment_id, **op.payload})
            if len(out) >= limit:
                break
    return out


def apply_result(conn: TreatwellConnection, msg: dict) -> int | None:
    """L'esito di un'operazione dal plugin. Ritorna la visita da ricontrollare, se c'è.

    `msg`: {"op_id", "ok", "appointments": [appuntamento di Treatwell, con
    "order"], "cancelled": [id], "conflict": "...", "error": "...", "retry": bool}
    """
    from .inbound import remote_state  # lazy: inbound importa da qui le costanti

    op = TreatwellOp.objects.filter(salon=conn.salon, pk=msg.get("op_id")).first()
    if op is None:
        return None
    with transaction.atomic():
        lock_salon(conn.salon)
        op.refresh_from_db()
        if msg.get("ok"):
            for tw in msg.get("appointments") or []:
                remote = remote_state(tw)
                TreatwellAppointment.objects.update_or_create(
                    salon=conn.salon,
                    treatwell_id=int(tw["id"]),
                    defaults={
                        "appointment_id": op.appointment_id,
                        "item_order": int(tw.get("order") or 0),
                        "origin": TreatwellAppointment.Origin.YOUTY,
                        **remote,
                    },
                )
            if op.appointment_id:
                _adopt_treatwell_details(op.appointment_id, msg.get("appointments") or [])
            for tw_id in msg.get("cancelled") or []:
                TreatwellAppointment.objects.filter(salon=conn.salon, treatwell_id=int(tw_id)).update(
                    remote_state="canceled", updated_at=timezone.now()
                )
            op.status = TreatwellOp.Status.DONE
            op.done_at = timezone.now()
            op.result = {k: msg.get(k) for k in ("appointments", "cancelled") if msg.get(k)}
            op.conflict = str(msg.get("conflict") or "")[:200]
            op.last_error = ""
            op.save()
            if op.conflict and op.appointment_id:
                log_activity(
                    conn.salon,
                    "treatwell.conflict",
                    f"Sul gestionale esterno: {op.conflict}",
                    payload={"appointment_id": op.appointment_id, "source": "treatwell"},
                )
        else:
            op.last_error = str(msg.get("error") or "Errore sconosciuto dal plugin")[:500]
            if msg.get("retry") and op.attempts < MAX_ATTEMPTS:
                op.status = TreatwellOp.Status.PENDING
                op.next_attempt_at = timezone.now() + dt.timedelta(seconds=30 * 2 ** op.attempts)
            else:
                op.status = TreatwellOp.Status.FAILED
                log_activity(
                    conn.salon,
                    "treatwell.failed",
                    f"Non scritto sul gestionale esterno: {op.last_error}",
                    payload={"appointment_id": op.appointment_id, "source": "treatwell"},
                )
            op.save()
    return op.appointment_id if op.status == TreatwellOp.Status.DONE else None


def _adopt_treatwell_details(appointment_id: int, written: list[dict]) -> None:
    """Dopo la scrittura su Treatwell la visita prende da lì durata e scheda cliente.

    Treatwell ha la durata per operatrice (il refill di Alessia dura più di
    quello delle colleghe), il portale una per servizio: si tiene quella di
    Treatwell, che è il tempo che l'operatrice resta occupata davvero, e così la
    visita e Treatwell coincidono (altrimenti la differenza rimetterebbe in coda
    uno spostamento a ogni giro). `update()` e non `save()`: non è una modifica
    da riportare su Treatwell. La cliente creata là si abbina alla scheda qui.
    """
    from apps.agenda.models import AppointmentService  # lazy

    appt = Appointment.objects.select_related("client").filter(pk=appointment_id).first()
    if appt is None:
        return
    items = list(AppointmentService.objects.filter(appointment_id=appointment_id).order_by("order", "id"))
    for tw in written:
        order = int(tw.get("order") or 0)
        minutes = tw.get("duration_min")
        if order < len(items) and minutes:
            item = items[order]
            if item.duration_min + item.soak_min != int(minutes):
                AppointmentService.objects.filter(pk=item.pk).update(duration_min=max(int(minutes) - item.soak_min, 5))
        if tw.get("customer_id") and mapping.treatwell_id_for(appt.client, mapping.CUSTOMER) is None:
            mapping.link(appt.salon, mapping.CUSTOMER, tw["customer_id"], appt.client)


def retry(op: TreatwellOp) -> None:
    """Rimette in coda un'operazione non riuscita o ferma (dalla dashboard)."""
    if op.status not in (TreatwellOp.Status.FAILED, TreatwellOp.Status.BLOCKED):
        return
    if op.appointment_id:
        op.status = TreatwellOp.Status.SUPERSEDED
        op.save(update_fields=["status", "updated_at"])
        reconcile(op.appointment_id, op.salon_id)
    else:
        op.status = TreatwellOp.Status.PENDING
        op.attempts = 0
        op.next_attempt_at = None
        op.save(update_fields=["status", "attempts", "next_attempt_at", "updated_at"])
        bridge.notify(op.salon_id)
