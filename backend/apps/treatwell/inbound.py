"""Da Treatwell all'agenda: gli appuntamenti presi o cambiati su Treatwell occupano lo slot qui.

Il plugin ascolta il canale in tempo reale di Treatwell (lo stesso del
gestionale web) e manda qui gli appuntamenti cambiati, in forma ridotta:

    {"id", "state", "date": "AAAA-MM-GG", "time": "HH:MM", "duration_min",
     "staff_id", "service_id", "customer_id", "customer_name", "customer_phone",
     "updated_at"}

Si scrive con l'ORM come la sincronizzazione Yourang (`integrations.sync`):
niente caparre, niente WhatsApp, niente «torna indietro». La cliente ha già
avuto la conferma da Treatwell; qui serve solo che app e assistente vocale non
propongano un orario già preso. Una riga nel registro attività (fonte
«treatwell») fa aggiornare l'agenda aperta sulle altre postazioni.
"""

import datetime as dt
import logging
from dataclasses import dataclass, field

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime, parse_time

from apps.agenda.models import Appointment, AppointmentService
from apps.agenda.services.freed_slots import free_slot_event
from apps.agenda.services.locking import lock_salon
from apps.catalog.models import Service, ServiceCategory
from apps.clients.models import Client
from apps.core.services import log_activity
from apps.staff.models import Operator
from common.phone import find_client_by_phone, normalize_phone

from . import mapping
from .models import TreatwellAppointment, TreatwellConnection, TreatwellOp

logger = logging.getLogger("youty.treatwell")

PLACEHOLDER_SERVICE_NAME = "Prenotazione da gestionale esterno"
# Origine delle schede cliente e nota delle visite arrivate dal gestionale esterno.
ORIGIN = "Gestionale esterno"
NOTE = "Dal gestionale esterno"
# Stati di Treatwell che occupano l'operatrice; «requested» è la bozza che il
# gestionale crea appena si clicca uno slot vuoto, e sparisce se non si salva.
ACTIVE_STATES = {"booked", "checked_in", "checked_out", "archived"}
CANCELLED_STATES = {"canceled", "cancelled", "discarded", "deleted"}
NO_SHOW_STATES = {"missed"}
# Il passato non serve a nessuno: app e assistente prenotano da oggi in avanti.
HISTORY_DAYS = 1
UNMAPPED_PREFIX = "Operatrici del gestionale esterno non abbinate:"


@dataclass
class ApplyReport:
    created: int = 0
    updated: int = 0
    cancelled: int = 0
    skipped: int = 0
    unmapped_staff: set = field(default_factory=set)
    errors: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "created": self.created,
            "updated": self.updated,
            "cancelled": self.cancelled,
            "skipped": self.skipped,
            "unmapped_staff": sorted(self.unmapped_staff),
            "errors": self.errors[:20],
        }


def remote_state(tw: dict) -> dict:
    """I campi `remote_*` di un appuntamento di Treatwell, confrontabili con l'ultimo visto."""
    day = parse_date(str(tw.get("date") or ""))
    at = parse_time(str(tw.get("time") or ""))
    start = timezone.make_aware(dt.datetime.combine(day, at)) if day and at else None
    updated = parse_datetime(str(tw.get("updated_at") or ""))
    return {
        "remote_start": start,
        "remote_staff_id": _int(tw.get("staff_id")),
        "remote_service_id": _int(tw.get("service_id")),
        "remote_duration_min": _int(tw.get("duration_min")),
        "remote_state": str(tw.get("state") or "")[:20],
        "remote_updated_at": updated,
    }


def _int(value):
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def placeholder_service(salon) -> Service:
    """Servizio segnaposto per gli appuntamenti di Treatwell con un servizio non abbinato.

    Spento come il segnaposto di Yourang: non deve finire nel listino né
    essere prenotabile dall'app. Idoneo per ogni operatrice (vedi signals.py).
    """
    svc = Service.objects.filter(salon=salon, name_it=PLACEHOLDER_SERVICE_NAME).first()
    if svc is None:
        cat = (
            ServiceCategory.objects.filter(salon=salon).order_by("order", "id").first()
            or ServiceCategory.objects.create(salon=salon, name_it="Gestionale esterno")
        )
        svc = Service.objects.create(
            salon=salon, category=cat, name_it=PLACEHOLDER_SERVICE_NAME, duration_min=60, price=0, active=False
        )
    missing = list(Operator.objects.filter(salon=salon).exclude(services=svc).only("id"))
    if missing:
        svc.operators.add(*missing)
    return svc


def _split_name(full: str) -> tuple[str, str]:
    parts = (full or "").strip().split()
    if not parts:
        return ("Cliente", "")
    return (parts[0], " ".join(parts[1:]))


def client_for(salon, tw: dict, customers: dict, *, source: str = mapping.SOURCE) -> Client:
    """La scheda della cliente: già abbinata, poi per telefono, altrimenti nuova.

    `source`: gli abbinamenti del collegamento (le clienti di Treatwell sono per venue).
    """
    customer_id = _int(tw.get("customer_id"))
    linked = mapping.local_for(salon, mapping.CUSTOMER, customer_id, source=source) if customer_id else None
    if linked is not None:
        return linked
    info = customers.get(customer_id) or {}
    full_name = info.get("full_name") or tw.get("customer_name") or ""
    first = (info.get("first_name") or "").strip()
    last = (info.get("last_name") or "").strip()
    if not first:
        first, last = _split_name(full_name)
    phone = normalize_phone(info.get("phone") or tw.get("customer_phone") or "") or ""

    client = find_client_by_phone(salon, phone) if phone else None
    if client is None and not phone:
        client = Client.objects.filter(
            salon=salon, phone="", first_name__iexact=first, last_name__iexact=last
        ).first()
    if client is None:
        try:
            with transaction.atomic():
                client = Client.objects.create(
                    salon=salon,
                    first_name=first or "Cliente",
                    last_name=last,
                    phone=phone,
                    email=(info.get("email") or "")[:254],
                    origin=ORIGIN,
                    since=timezone.localdate(),
                )
                _blacklist_if_flagged(client, info)
        except IntegrityError:
            client = find_client_by_phone(salon, phone) if phone else None
            if client is None:
                raise
    if customer_id:
        mapping.link(salon, mapping.CUSTOMER, customer_id, client, source=source)
    return client


# Il motivo che la scheda nuova porta quando Treatwell la dà in lista nera.
BLACKLIST_REASON = "In lista nera sul gestionale esterno"


def _blacklist_if_flagged(client: Client, info: dict) -> None:
    """La scheda appena creata da Treatwell nasce in lista nera se là lo è.

    Solo le schede nate qui, in questo import: una cliente che il salone ha già
    in rubrica resta come il salone l'ha decisa. La prenotazione che arriva
    entra comunque in agenda: Treatwell l'ha già confermata alla cliente.
    """
    flagged = info.get("blacklisted_at")
    if not flagged:
        return
    from apps.clients.blacklist import blacklist_new_client  # lazy

    try:
        since = parse_datetime(str(flagged))
    except ValueError:  # data scritta male: vale da adesso
        since = None
    if since is not None and timezone.is_naive(since):
        since = timezone.make_aware(since)
    blacklist_new_client(client, since=since, reason=BLACKLIST_REASON)


def _log(appt: Appointment, event_type: str, summary: str, treatwell_id: int, **extra) -> None:
    log_activity(
        appt.salon,
        event_type,
        summary,
        location=appt.location_id,
        payload={"appointment_id": appt.id, "source": "treatwell", "treatwell_id": treatwell_id, **extra},
    )


def _cancel(appt: Appointment, treatwell_id: int, status=Appointment.Status.CANCELLED) -> bool:
    """Annulla (o segna no-show) una visita confermata perché su Treatwell non c'è più.

    Come `integrations.sync._cancel_from_remote`: solo un confermato, niente
    messaggi alla cliente (li manda Treatwell), caparra pagata → da rimborsare.
    """
    if appt.status != Appointment.Status.CONFIRMED:
        return False
    appt.status = status
    fields = ["status", "updated_at"]
    if status == Appointment.Status.CANCELLED:
        appt.cancel_reason = "Annullato sul gestionale esterno"
        fields.append("cancel_reason")
        if appt.deposit_status == Appointment.DepositStatus.PAID:
            appt.deposit_status = Appointment.DepositStatus.REFUND_DUE
            fields.append("deposit_status")
    appt.save(update_fields=fields)
    label = "annullato" if status == Appointment.Status.CANCELLED else "segnato come no-show"
    _log(appt, "appointment.cancelled", f"Appuntamento di {appt.client.full_name} {label} sul gestionale esterno", treatwell_id)
    if appt.start > timezone.now():
        free_slot_event(appt)
    return True


def _pending_own_booking(conn, start, operator, client) -> Appointment | None:
    """Una visita del portale appena mandata a Treatwell e non ancora confermata dal plugin.

    Il canale in tempo reale di Treatwell può annunciare l'appuntamento appena
    scritto dal plugin prima che il plugin abbia mandato l'esito: senza questo
    controllo la stessa cliente comparirebbe due volte in agenda. Solo le
    operazioni di questo collegamento: quelle di un'altra sede vanno a un'altra venue.
    """
    candidates = TreatwellOp.objects.filter(
        salon=conn.salon,
        **conn.owned(),
        kind=TreatwellOp.Kind.BOOK,
        status=TreatwellOp.Status.SENT,
        appointment__start=start,
        appointment__client=client,
    ).select_related("appointment")
    for op in candidates:
        if op.appointment and op.appointment.items.filter(operator=operator).exists():
            return op.appointment
    return None


def _create(conn, tw: dict, remote: dict, customers: dict, report: ApplyReport) -> None:
    salon = conn.salon
    source = conn.ref_source
    operator = mapping.local_for(salon, mapping.STAFF, remote["remote_staff_id"], source=source)
    if operator is None:
        report.unmapped_staff.add(remote["remote_staff_id"])
        report.skipped += 1
        return
    service = (
        mapping.local_for(salon, mapping.SERVICE, remote["remote_service_id"], source=source)
        or placeholder_service(salon)
    )
    duration = remote["remote_duration_min"] or service.duration_min or 60
    client = client_for(salon, tw, customers, source=source)
    own = _pending_own_booking(conn, remote["remote_start"], operator, client)
    if own is not None:
        TreatwellAppointment.objects.update_or_create(
            salon=salon,
            treatwell_id=tw["id"],
            defaults={
                "appointment": own,
                "item_order": 0,
                "origin": TreatwellAppointment.Origin.YOUTY,
                "connection": conn.owner,
                **remote,
            },
        )
        return
    appt = Appointment.objects.create(
        salon=salon,
        # La sede collegata a Treatwell (senza scelta, la principale come prima).
        location=mapping.location_for(conn),
        client=client,
        operator=operator,
        start=remote["remote_start"],
        status=Appointment.Status.CONFIRMED,
        created_via=Appointment.CreatedVia.TREATWELL,
        note=NOTE,
    )
    from apps.catalog.services import price_for  # lazy: il listino per sede è del catalogo

    AppointmentService.objects.create(
        appointment=appt,
        service=service,
        operator=operator,
        duration_min=duration,
        soak_min=0,
        # Il prezzo della sede collegata, come al banco e dall'app: con il listino
        # del salone la piega da 35 € a Nord nasceva a 30 € e la cassa incassava meno.
        # Senza righe di listino per sede è il prezzo di sempre.
        price=price_for(service, appt.location) if service.name_it != PLACEHOLDER_SERVICE_NAME else 0,
    )
    TreatwellAppointment.objects.create(
        salon=salon,
        treatwell_id=tw["id"],
        appointment=appt,
        item_order=0,
        origin=TreatwellAppointment.Origin.TREATWELL,
        connection=conn.owner,
        **remote,
    )
    _log(appt, "appointment.created", f"Prenotazione dal gestionale esterno per {client.full_name}", tw["id"])
    report.created += 1


def _update(link: TreatwellAppointment, tw: dict, remote: dict, report: ApplyReport, *, source: str = mapping.SOURCE) -> None:
    """Applica a una visita già collegata solo ciò che su Treatwell è cambiato davvero."""
    appt = link.appointment

    def changed(name: str) -> bool:
        return getattr(link, name) != remote[name]

    state = remote["remote_state"]
    if appt is not None and changed("remote_state") and (state in CANCELLED_STATES or state in NO_SHOW_STATES):
        status = Appointment.Status.NO_SHOW if state in NO_SHOW_STATES else Appointment.Status.CANCELLED
        # Gli altri servizi della visita sulla stessa venue: quelli rimasti sulla
        # venue di un'altra sede (la visita ha cambiato sede) non c'entrano.
        siblings = list(
            TreatwellAppointment.objects.filter(appointment=appt, connection_id=link.connection_id)
            .exclude(pk=link.pk)
            .values_list("remote_state", flat=True)
        )
        # Una visita con più servizi è annullata solo quando lo sono tutti i suoi
        # appuntamenti su Treatwell: uno solo tolto là non cancella gli altri.
        if all(s in CANCELLED_STATES or s in NO_SHOW_STATES for s in siblings):
            if _cancel(appt, tw["id"], status):
                report.cancelled += 1
        else:
            _log(appt, "appointment.updated", f"Sul gestionale esterno è stato tolto un servizio della visita di {appt.client.full_name}: da controllare", tw["id"])
    elif appt is not None and state in ACTIVE_STATES and appt.status == Appointment.Status.CONFIRMED:
        items = list(appt.items.select_related("service", "operator"))
        moved = changed("remote_start") and remote["remote_start"] and appt.start != remote["remote_start"]
        restaffed = changed("remote_staff_id")
        resized = changed("remote_duration_min") and remote["remote_duration_min"]
        if len(items) == 1 and (moved or restaffed or resized):
            item = items[0]
            old_start = appt.start
            fields = []
            if moved:
                appt.start = remote["remote_start"]
                fields.append("start")
            if restaffed:
                operator = mapping.local_for(appt.salon, mapping.STAFF, remote["remote_staff_id"], source=source)
                if operator is not None and operator.id != item.operator_id:
                    item.operator = operator
                    appt.operator = operator
                    fields.append("operator")
            if resized and item.duration_min + item.soak_min != remote["remote_duration_min"]:
                item.duration_min = remote["remote_duration_min"]
                item.soak_min = 0
            item.save(update_fields=["operator", "duration_min", "soak_min"])
            if fields:
                appt.save(update_fields=fields + ["updated_at"])
            if moved:
                _log(appt, "appointment.moved", f"Appuntamento di {appt.client.full_name} spostato sul gestionale esterno", tw["id"], old_start=old_start.isoformat())
            else:
                _log(appt, "appointment.updated", f"Appuntamento di {appt.client.full_name} aggiornato sul gestionale esterno", tw["id"])
            report.updated += 1
        elif len(items) > 1 and (moved or restaffed or resized):
            # Una visita con più servizi cambiata in un pezzo solo su Treatwell non
            # si ricompone da qui: lo dice alla reception invece di indovinare.
            _log(appt, "appointment.updated", f"La visita di {appt.client.full_name} è cambiata sul gestionale esterno: da controllare", tw["id"])
    for name, value in remote.items():
        setattr(link, name, value)
    link.save()


def apply_changes(conn: TreatwellConnection, appointments: list[dict], customers: list[dict] | None = None) -> dict:
    """Porta in agenda gli appuntamenti cambiati su Treatwell. Idempotente."""
    report = ApplyReport()
    customers_by_id = {c.get("id"): c for c in customers or [] if c.get("id") is not None}
    first_day = timezone.localdate() - dt.timedelta(days=HISTORY_DAYS)
    for tw in appointments or []:
        tw_id = _int(tw.get("id"))
        remote = remote_state(tw)
        state = remote["remote_state"]
        if tw_id is None or remote["remote_start"] is None or state == "requested":
            report.skipped += 1
            continue
        tw["id"] = tw_id
        try:
            with transaction.atomic():
                # Il lock del salone serializza già ogni scrittura in agenda. Un
                # lock di riga qui non si può prendere: la visita collegata può
                # mancare (join esterno), e PostgreSQL rifiuta FOR UPDATE sul lato
                # che può essere nullo. Su SQLite (i test) il lock è ignorato e
                # l'errore non si vedeva: ogni appuntamento da Treatwell veniva scartato.
                lock_salon(conn.salon)
                link = (
                    TreatwellAppointment.objects.select_related("appointment__client")
                    .filter(salon=conn.salon, treatwell_id=tw_id)
                    .first()
                )
                if link is not None:
                    _update(link, tw, remote, report, source=conn.ref_source)
                elif state in ACTIVE_STATES and remote["remote_start"].date() >= first_day:
                    _create(conn, tw, remote, customers_by_id, report)
                else:
                    report.skipped += 1
        except Exception as exc:  # noqa: BLE001 — un appuntamento non ferma gli altri
            logger.exception("Treatwell: appuntamento %s non applicato", tw_id)
            report.errors.append(f"#{tw_id}: {exc}"[:200])
    conn.last_change_at = timezone.now()
    if report.unmapped_staff:
        names = _staff_names(conn, report.unmapped_staff)
        conn.last_error = f"{UNMAPPED_PREFIX} {names}"[:500]
    elif conn.last_error.startswith(UNMAPPED_PREFIX) and report.created + report.updated:
        # L'abbinamento ora c'è: l'avviso di prima non vale più.
        conn.last_error = ""
    conn.save(update_fields=["last_change_at", "last_error", "updated_at"])
    return report.as_dict()


def _staff_names(conn, ids) -> str:
    known = {s.get("id"): s.get("name") for s in (conn.catalog or {}).get("staff") or []}
    return ", ".join(str(known.get(i) or f"#{i}") for i in sorted(i for i in ids if i is not None))
