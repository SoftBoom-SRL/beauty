"""Da Treatwell all'agenda: gli appuntamenti presi o cambiati su Treatwell occupano lo slot qui.

Il plugin ascolta il canale in tempo reale di Treatwell (lo stesso del
gestionale web) e manda qui gli appuntamenti cambiati, in forma ridotta:

    {"id", "state", "date": "AAAA-MM-GG", "time": "HH:MM", "duration_min",
     "staff_id", "service_id", "customer_id", "customer_name", "customer_phone",
     "updated_at"}

Niente caparre, niente WhatsApp, niente «torna indietro»: la cliente ha già
avuto la conferma da Treatwell; qui serve solo che app e assistente vocale non
propongano un orario già preso. Gli effetti sulla visita stanno in
`agenda.services.external`, che cosa segue di ciò che è cambiato là in `follow.py`.
Una riga nel registro attività (fonte «treatwell») fa aggiornare l'agenda aperta
sulle altre postazioni.
"""

import datetime as dt
import logging
from dataclasses import dataclass, field
from functools import cached_property

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.agenda.models import Appointment, AppointmentService
from apps.agenda.services.external import cancelled_elsewhere, no_show_elsewhere, restored_elsewhere
from apps.agenda.services.locking import lock_salon
from apps.clients import archived
from apps.clients.search import name_key
from apps.core.services import log_activity
from apps.staff.models import Operator
from common.phone import phone_key

from . import customers, mapping, outbound
from .follow import Follow, Piece
from .models import TreatwellAppointment, TreatwellConnection, TreatwellOp
from .remote import (
    ACTIVE_STATES,
    CANCELLED_STATES,
    DRAFT_STATE,
    GONE_STATES,
    NO_SHOW_STATES,
    VALUES,
    as_int,
    day_of,
    known,
    remote_state,
)
from .signals import schedule

logger = logging.getLogger("youty.treatwell")

# Nota delle visite arrivate dal gestionale esterno.
NOTE = "Dal gestionale esterno"
# Il motivo che porta una visita chiusa da Treatwell: se là torna attiva, torna
# attiva anche qui. Una annullata dal salone, no.
CANCELLED_THERE = "Annullato sul gestionale esterno"
NO_SHOW_THERE = "No-show sul gestionale esterno"
# Il passato non serve a nessuno: app e assistente prenotano da oggi in avanti.
HISTORY_DAYS = 1
# Lo spostamento a un altro giorno sono due notizie (uno sparisce, uno nasce):
# se arrivano separate, entro questo tempo sono ancora lo stesso appuntamento.
MOVE_WINDOW = dt.timedelta(minutes=10)
# Quanto prima della prenotazione di un suo servizio può cominciare una visita.
LONGEST_VISIT = dt.timedelta(hours=12)
UNMAPPED_PREFIX = "Operatrici del gestionale esterno non abbinate:"

Status = Appointment.Status
OpKind = TreatwellOp.Kind
OpStatus = TreatwellOp.Status
Origin = TreatwellAppointment.Origin


@dataclass
class ApplyReport:
    created: int = 0
    updated: int = 0
    cancelled: int = 0
    linked: int = 0
    skipped: int = 0
    unmapped_staff: set = field(default_factory=set)
    errors: list = field(default_factory=list)
    failed: list[int] = field(default_factory=list)   # gli appuntamenti di `errors`

    @property
    def changed(self) -> bool:
        """È cambiato qualcosa in agenda?"""
        return bool(self.created or self.updated or self.cancelled or self.linked)

    def as_dict(self) -> dict:
        return {
            "created": self.created,
            "updated": self.updated,
            "cancelled": self.cancelled,
            "linked": self.linked,
            "skipped": self.skipped,
            "unmapped_staff": sorted(self.unmapped_staff),
            "errors": self.errors[:20],
            "failed": self.failed,
        }


@dataclass
class Row:
    """Un appuntamento annunciato da Treatwell."""

    id: int
    tw: dict
    remote: dict   # i campi `remote_*`

    @property
    def state(self) -> str:
        return self.remote["remote_state"]

    @property
    def start(self) -> dt.datetime | None:
        return self.remote["remote_start"]

    @property
    def updated_at(self) -> dt.datetime | None:
        return self.remote["remote_updated_at"]


def _older(updated_at, seen_at) -> bool:
    """L'annuncio è di prima di ciò che si sa già? (un secondo di margine: non tutte le letture danno i millesimi).

    Arrivato in ritardo, riportava alle 10 una visita già spostata alle 15 (06-28
    della revisione del 22/12/2026).
    """
    return bool(updated_at and seen_at) and updated_at < seen_at - dt.timedelta(seconds=1)


class _Arrivals:
    """Un giro di arrivi per un collegamento."""

    def __init__(self, conn: TreatwellConnection, cards: list[dict] | None):
        self.conn, self.salon, self.source = conn, conn.salon, conn.ref_source
        self.cards = {card.get("id"): card for card in cards or [] if card.get("id") is not None}
        self.report = ApplyReport()
        # Tornati attivi là, di visite che qui ha annullato il salone: entrano come nuovi.
        self.back: list[Row] = []

    def links(self, **filters):
        return TreatwellAppointment.objects.filter(salon=self.salon, **filters)

    def local(self, kind: str, treatwell_id):
        return mapping.local_for(self.salon, kind, treatwell_id, source=self.source)

    def run(self, appointments: list[dict]) -> ApplyReport:
        rows = self._read(appointments)
        links = {link.treatwell_id: link for link in self.links(treatwell_id__in=rows).select_related("appointment")}
        moves = self._moves(rows, links)
        visits: dict[int | None, set[int]] = {}
        for tw_id, link in links.items():
            if tw_id in moves or not self._nothing_new(link, rows[tw_id]):
                visits.setdefault(link.appointment_id, set()).add(tw_id)
        for tw_id, (appointment_id, _) in moves.items():
            visits.setdefault(appointment_id, set()).add(tw_id)
        for appointment_id, ids in visits.items():
            moved = {tw_id: moves[tw_id][1] for tw_id in ids if tw_id in moves}
            self._safely(min(ids), self._visit, appointment_id, rows, moved)
        taken = {row.id for _, row in moves.values()}
        for row in [row for row in rows.values() if row.id not in links and row.id not in taken] + self.back:
            self._safely(row.id, self._arrived, row)
        return self.report

    def _safely(self, tw_id: int, step, *args) -> None:
        """Una visita alla volta, nella sua transazione: un appuntamento non ferma gli altri.

        Il lock del salone serializza già ogni scrittura in agenda.
        """
        try:
            with transaction.atomic():
                lock_salon(self.salon)
                step(*args)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Treatwell: appuntamento %s non applicato", tw_id)
            self.report.errors.append(f"#{tw_id}: {exc}"[:200])
            self.report.failed.append(tw_id)

    def _read(self, appointments: list[dict]) -> dict[int, Row]:
        """Gli appuntamenti che dicono qualcosa; di due annunci dello stesso vale il più recente."""
        rows: dict[int, Row] = {}
        for tw in appointments or []:
            tw_id, row = as_int(tw.get("id")), None
            try:
                row = Row(tw_id, {**tw, "id": tw_id, "customer_id": as_int(tw.get("customer_id"))}, remote_state(tw))
            except ValueError:   # una data che non esiste
                pass
            # Uno tolto può arrivare senza più la data; uno attivo no.
            if tw_id is None or row is None or not (row.state in GONE_STATES or (row.state in ACTIVE_STATES and row.start)):
                if row is not None and row.state not in ACTIVE_STATES | GONE_STATES | {DRAFT_STATE}:
                    logger.warning("Treatwell: appuntamento %s in uno stato sconosciuto (%s)", tw_id, row.state)
                self.report.skipped += 1
            elif tw_id not in rows or not _older(row.updated_at, rows[tw_id].updated_at):
                rows[tw_id] = row
        return rows

    @cached_property
    def _mapped_services(self) -> set[int]:
        return set(mapping.current(self.salon, mapping.SERVICE, source=self.source))

    @cached_property
    def _on_placeholder(self) -> set[int]:
        """Le visite ancora da fare con il servizio segnaposto."""
        items = AppointmentService.objects.filter(
            appointment__salon=self.salon, appointment__status=Status.CONFIRMED,
            service__name_it=mapping.PLACEHOLDER_SERVICE_NAME,
        )
        return set(items.values_list("appointment_id", flat=True))

    def _nothing_new(self, link: TreatwellAppointment, row: Row) -> bool:
        """È già tutto in agenda? Una rilettura intera sono centinaia di appuntamenti, e quasi tutti lo sono."""
        if link.remote_state != row.state or (row.updated_at and row.updated_at != link.remote_updated_at):
            return False
        if link.remote_pending or any(row.remote[name] not in (None, getattr(link, name)) for name in VALUES):
            return False
        # Un servizio che allora non era abbinato e ora lo è: il segnaposto si sostituisce.
        return link.appointment_id not in self._on_placeholder or link.remote_service_id not in self._mapped_services

    # ---- lo stesso appuntamento con un altro id --------------------------------------

    def _moves(self, rows: dict[int, Row], links: dict) -> dict[int, tuple[int, Row]]:
        """{id sparito: (visita, l'appuntamento che ne ha preso il posto)}.

        Treatwell sposta a un altro giorno togliendo l'appuntamento e creandone uno
        con un id nuovo. Letti come una disdetta e una prenotazione, la visita
        risultava annullata con la caparra «da rimborsare», e ne nasceva un'altra
        senza caparra, nota e prezzo: il salone rimborsava una cliente che viene
        (06-13 della revisione del 22/12/2026). È lo stesso se è della stessa
        cliente per lo stesso servizio.
        """
        new = [row for row in rows.values() if row.id not in links and row.state in ACTIVE_STATES]
        if not new:
            return {}
        gone = {
            tw_id: link for tw_id, link in links.items()
            if link.remote_state in ACTIVE_STATES and rows[tw_id].state in CANCELLED_STATES
            and link.appointment is not None and link.appointment.status == Status.CONFIRMED
            and not _older(rows[tw_id].updated_at, link.remote_updated_at)
        }
        gone |= {link.treatwell_id: link for link in self._just_gone() if link.treatwell_id not in gone}
        clients = mapping.local_ids(
            self.salon, mapping.CUSTOMER, {row.tw["customer_id"] for row in new}, source=self.source
        )

        def same(link, row) -> bool:
            who, before = row.tw["customer_id"], rows.get(link.treatwell_id)
            hers = clients.get(who) == link.appointment.client_id or (before is not None and before.tw["customer_id"] == who)
            return bool(who) and hers and row.remote["remote_service_id"] == known(link)["remote_service_id"]

        def distance(link, row) -> tuple:
            before = rows.get(link.treatwell_id)
            gone_at = before.updated_at if before is not None and before.updated_at else link.remote_updated_at
            apart = abs(row.updated_at - gone_at) if row.updated_at and gone_at else dt.timedelta.max
            return row.remote["remote_staff_id"] != link.remote_staff_id, apart, row.start, row.id

        out = {}
        for link in sorted(gone.values(), key=lambda link: (link.appointment_id, link.item_order, link.id)):
            found = min((row for row in new if same(link, row)), key=lambda row: distance(link, row), default=None)
            if found is not None:
                new.remove(found)
                out[link.treatwell_id] = (link.appointment_id, found)
        return out

    def _just_gone(self) -> list[TreatwellAppointment]:
        """Gli appuntamenti spariti là da poco, di visite che nel frattempo nessun altro appuntamento ha ripreso."""
        links = list(
            self.links(
                **self.conn.owned(), remote_state__in=CANCELLED_STATES, cancelled_by_us=False,
                updated_at__gte=timezone.now() - MOVE_WINDOW,
            )
            .filter(
                Q(appointment__status=Status.CONFIRMED)
                | Q(appointment__status=Status.CANCELLED, appointment__cancel_reason=CANCELLED_THERE)
            )
            .select_related("appointment")
        )
        alive = self.links(appointment__in={link.appointment_id for link in links}, remote_state__in=ACTIVE_STATES)
        kept = set(alive.values_list("appointment_id", "item_order")) if links else set()
        return [link for link in links if (link.appointment_id, link.item_order) not in kept]

    # ---- una visita già collegata ----------------------------------------------------

    def _visit(self, appointment_id: int | None, rows: dict[int, Row], moves: dict[int, Row]) -> None:
        """Porta in agenda quello che è cambiato là negli appuntamenti di una visita."""
        appt = Appointment.objects.select_for_update().filter(pk=appointment_id).first()
        if appt is None:
            self._without_visit(rows)
            return
        pieces: list[Piece] = []
        gone: list[tuple[TreatwellAppointment, Row]] = []
        for link in self.links(appointment=appt, **self.conn.owned()).order_by("item_order", "id"):
            row, was_alive, before = rows.get(link.treatwell_id), link.remote_state in ACTIVE_STATES, known(link)
            if row is not None and _older(row.updated_at, link.remote_updated_at):
                self.report.skipped += 1
                row = None
            if row is not None and row.state in ACTIVE_STATES and not was_alive and self._closed_here(appt):
                self.back.append(row)
                continue
            if row is not None:
                link.remote_state = row.state
                link.remote_updated_at = row.updated_at or link.remote_updated_at
            if link.treatwell_id in moves:
                link.save()
                pieces.append(self._successor(link, moves[link.treatwell_id], before))
            elif link.remote_state in ACTIVE_STATES:
                pieces.append(Piece.read(link, row and row.remote, before=before))
            elif row is not None and was_alive:
                gone.append((link, row))
            elif row is not None:
                # Tolto già da prima, da noi (uno spostamento, una disdetta) o da loro: non è una
                # novità, e non lo è nemmeno per `_just_gone` (niente `save()`, che lo daterebbe a ora).
                self.links(pk=link.pk).update(remote_state=link.remote_state, remote_updated_at=link.remote_updated_at)
        self._came(appt, pieces, gone, moved=bool(moves))

    def _successor(self, link: TreatwellAppointment, row: Row, before: dict) -> Piece:
        """Il legame nuovo al posto di quello sparito. Che resta: un suo annuncio in ritardo si riconosce."""
        new = TreatwellAppointment(
            salon=self.salon, treatwell_id=row.id, appointment_id=link.appointment_id, item_order=link.item_order,
            origin=link.origin, connection=link.connection, asked=link.asked,
            remote_state=row.state, remote_updated_at=row.updated_at, **{name: getattr(link, name) for name in VALUES},
        )
        piece = Piece.read(new, row.remote, before=before)
        piece.news = True
        return piece

    def _closed_here(self, appt: Appointment) -> bool:
        """Annullata o segnata no-show dal salone, non da Treatwell."""
        return appt.status in Appointment.INACTIVE_STATUSES and appt.cancel_reason not in (CANCELLED_THERE, NO_SHOW_THERE)

    def _without_visit(self, rows: dict[int, Row]) -> None:
        """Appuntamenti di una visita cancellata davvero: si tiene solo lo stato."""
        for link in self.links(treatwell_id__in=rows, appointment=None):
            row = rows[link.treatwell_id]
            if not _older(row.updated_at, link.remote_updated_at):
                link.remote_state = row.state
                link.remote_updated_at = row.updated_at or link.remote_updated_at
                link.save()

    def _came(self, appt: Appointment, pieces: list[Piece], gone: list, *, moved: bool) -> None:
        op = self._our_op(appt)
        if pieces and appt.status in Appointment.INACTIVE_STATUSES and not self._closed_here(appt):
            self._restore(appt, pieces[0].link.treatwell_id)
        for link, row in gone:
            link.cancelled_by_us = self._moved_by_us(op, link, row)
            link.save()
        theirs = [(link, row) for link, row in gone if not link.cancelled_by_us]
        if appt.status != Status.CONFIRMED:
            # Dal check-in in poi (e se l'ha annullata il salone) la visita è storia
            # sua: là può cambiare, qui no.
            for piece in pieces:
                piece.save()
            return
        if theirs and not pieces and len(theirs) == len(gone):
            self._close(appt, theirs)
            return
        if theirs:
            self._log(
                appt, "appointment.updated", theirs[0][0].treatwell_id,
                f"Sul gestionale esterno è stato tolto un servizio della visita di {appt.client.full_name}: da controllare",
            )
        told_at = [piece.link.remote_updated_at for piece in pieces if piece.changed()]
        if self._in_doubt(op, told_at):
            # Quello che si vede là può essere una nostra scrittura rimasta a metà: la
            # visita non la segue, e la finisce l'operazione, sugli appuntamenti di adesso.
            for piece in pieces:
                piece.take()
                piece.link.asked = {}
                piece.save()
        else:
            # Fra la nostra modifica non ancora arrivata là e la loro vale l'ultima. A plugin
            # spento la reception sposta su Treatwell alle 9 e la cliente dall'app alle 9:30:
            # vinceva lo spostamento delle 9, e lei arrivava all'ora confermata da noi.
            ours_is_later = op is not None and bool(told_at) and all(told_at) and max(told_at) < op.created_at
            self._follow(appt, pieces, keep_ours=ours_is_later)
        if op is not None or moved:
            self._check_there(appt)

    def _check_there(self, appt: Appointment) -> None:
        """La nostra operazione per questa visita, se c'è, si rifà sugli appuntamenti di adesso."""
        schedule(self.salon.id, appt.id, retry_failed=False)

    # ---- la nostra operazione sulla stessa visita ------------------------------------

    def _our_op(self, appt: Appointment) -> TreatwellOp | None:
        """La modifica fatta qui che là non è ancora arrivata (nessuna, con le scritture spente)."""
        if not (self.conn.writes_enabled and self.conn.paired):
            return None
        statuses = [*TreatwellOp.OPEN_STATUSES, OpStatus.FAILED]
        ops = TreatwellOp.objects.filter(salon=self.salon, appointment=appt, status__in=statuses, **self.conn.owned())
        return ops.order_by("-id").first()

    @staticmethod
    def _tried(op: TreatwellOp) -> list[dict]:
        """I servizi che l'operazione può aver già scritto là senza che se ne sappia l'esito.

        `moved`: con uno spostamento, che passa da un orario provvisorio.
        """
        tried = list((op.result or {}).get("tried") or [])
        if op.status == OpStatus.SENT and op.kind != OpKind.CANCEL:
            mark = {"customer": op.payload.get("customer") or {}, "moved": op.kind == OpKind.MOVE}
            tried += [{**item, **mark} for item in op.payload.get("items") or []]
        return tried

    def _in_doubt(self, op: TreatwellOp | None, told_at: list) -> bool:
        """Quello che è cambiato là può averlo scritto un nostro tentativo di cui non si sa l'esito?"""
        if op is None or not self._tried(op):
            return False
        over = (op.sent_at or op.created_at) + outbound.SENT_TIMEOUT
        return not (told_at and all(told_at) and max(told_at) > over)

    def _moved_by_us(self, op: TreatwellOp | None, link: TreatwellAppointment, row: Row) -> bool:
        """L'ha tolto il nostro spostamento a un altro giorno, che non ha ancora detto com'è andato?"""
        if link.remote_start is None or not self._in_doubt(op, [row.updated_at]):
            return False
        was = day_of(link.remote_start).isoformat()
        return any(
            item.get("moved") and item["order"] == link.item_order and item["date"] != was for item in self._tried(op)
        )

    # ---- gli effetti sulla visita ----------------------------------------------------

    def _log(self, appt: Appointment, event_type: str, treatwell_id: int, summary: str, **extra) -> None:
        log_activity(
            self.salon,
            event_type,
            summary,
            location=appt.location_id,
            payload={"appointment_id": appt.id, "source": "treatwell", "treatwell_id": treatwell_id, **extra},
        )

    def _close(self, appt: Appointment, gone: list) -> None:
        """Là della visita non c'è più niente: annullata, o no-show."""
        tw_id, name = gone[0][0].treatwell_id, appt.client.full_name
        if any(row.state in NO_SHOW_STATES for _, row in gone):
            no_show_elsewhere(appt, reason=NO_SHOW_THERE)
            self._log(appt, "appointment.no_show", tw_id, f"Appuntamento di {name} segnato come no-show sul gestionale esterno")
        else:
            # Una visita con più servizi è annullata solo quando lo sono tutti: uno solo tolto là non cancella gli altri.
            cancelled_elsewhere(appt, reason=CANCELLED_THERE)
            self._log(appt, "appointment.cancelled", tw_id, f"Appuntamento di {name} annullato sul gestionale esterno")
        self.report.cancelled += 1

    def _restore(self, appt: Appointment, treatwell_id: int) -> None:
        """Là è di nuovo attiva: restava annullata qui, e l'app rivendeva l'orario (06-16 della revisione del 22/12/2026)."""
        restored_elsewhere(appt)
        self._log(
            appt, "appointment.restored", treatwell_id,
            f"Appuntamento di {appt.client.full_name} ripristinato sul gestionale esterno",
        )
        self.report.updated += 1

    def _follow(self, appt: Appointment, pieces: list[Piece], *, keep_ours: bool) -> None:
        if not any(piece.changed() for piece in pieces) and appt.id not in self._on_placeholder:
            for piece in pieces:
                piece.save()
            return
        done = Follow(self.conn, appt, pieces, keep_ours=keep_ours).run()
        self.report.unmapped_staff |= done.unmapped_staff
        tw_id, name = pieces[0].link.treatwell_id, appt.client.full_name
        if done.old_start is not None:
            self._log(
                appt, "appointment.moved", tw_id, f"Appuntamento di {name} spostato sul gestionale esterno",
                old_start=done.old_start.isoformat(),
            )
        elif done.changed:
            self._log(appt, "appointment.updated", tw_id, f"Appuntamento di {name} aggiornato sul gestionale esterno")
        if done.changed:
            self.report.updated += 1
        if done.to_check:
            self._log(
                appt, "appointment.updated", tw_id,
                f"La visita di {name} è cambiata sul gestionale esterno, da controllare: {'; '.join(done.to_check)}",
            )

    # ---- appuntamenti mai visti ------------------------------------------------------

    def _arrived(self, row: Row) -> None:
        """Un appuntamento senza visita: una nostra scrittura, una visita che c'è già, o una prenotazione nuova."""
        past = row.start is None or day_of(row.start) < timezone.localdate() - dt.timedelta(days=HISTORY_DAYS)
        if row.state not in ACTIVE_STATES or past:
            self.report.skipped += 1
            return
        if self.links(treatwell_id=row.id, remote_state__in=ACTIVE_STATES).exists():
            return   # entrato nel frattempo dal plugin di un altro computer della stessa sede
        card = customers.card_for(row.tw, self.cards)
        ours = self._written_by_us(row, card)
        if ours is not None:
            self._found(row, *ours)
            return
        operator = self.local(mapping.STAFF, row.remote["remote_staff_id"])
        if operator is None:
            if row.remote["remote_staff_id"] is not None:
                self.report.unmapped_staff.add(row.remote["remote_staff_id"])
            self.report.skipped += 1
            return
        here = self._already_here(row, operator, card)
        if here is not None:
            self._adopt(row, *here, card)
        else:
            self._create(row, operator, card)

    def _link(self, row: Row, appt: Appointment, order: int, *, origin: str, asked: dict | None = None) -> None:
        TreatwellAppointment.objects.update_or_create(
            salon=self.salon,
            treatwell_id=row.id,
            defaults={
                "appointment": appt, "item_order": order, "origin": origin, "connection": self.conn.owner,
                "asked": asked or {}, "cancelled_by_us": False, "remote_pending": {}, **row.remote,
            },
        )

    def _written_by_us(self, row: Row, card: dict) -> tuple[TreatwellOp, dict] | None:
        """L'ha scritto un nostro tentativo di cui non è arrivato l'esito?

        La connessione cade mentre il plugin prenota: al ritorno l'appuntamento
        sembrava una prenotazione nuova, e la visita compariva due volte in agenda
        (06-10 della revisione del 22/12/2026).
        """
        ops = TreatwellOp.objects.select_related("appointment").filter(
            salon=self.salon, status__in=(OpStatus.PENDING, OpStatus.SENT, OpStatus.FAILED), **self.conn.owned()
        )
        for op in ops:
            for item in self._tried(op):
                if item["date"] != row.tw["date"] or not self._same_customer(item.get("customer") or {}, card):
                    continue
                exact = item["time"] == str(row.tw["time"])[:5] and item["staff_id"] == row.remote["remote_staff_id"]
                # Uno spostamento di giorno può averlo lasciato a un'ora provvisoria.
                if exact or (item.get("moved") and item["service_id"] == row.remote["remote_service_id"]):
                    return op, item
        return None

    @staticmethod
    def _same_customer(asked: dict, card: dict) -> bool:
        if asked.get("treatwell_id"):
            return asked["treatwell_id"] == card["id"]
        here, there = phone_key(asked.get("phone") or ""), phone_key(card["phone"])
        if here and there:
            return here == there
        return name_key(asked.get("full_name") or "") == name_key(card["first_name"], card["last_name"])

    def _found(self, row: Row, op: TreatwellOp, item: dict) -> None:
        """La scrittura di cui non si sapeva niente c'è: si lega alla sua visita."""
        appt, order = op.appointment, item["order"]
        if appt is None:
            # La visita qui è stata cancellata: là lo disdice la nostra operazione.
            self.report.skipped += 1
            return
        before = {}
        for old in self.links(appointment=appt, item_order=order, remote_state__in=ACTIVE_STATES, **self.conn.owned()):
            if self._moved_by_us(op, old, row):
                old.remote_state, old.cancelled_by_us = "deleted", True
                old.save()
                before[order] = old
        self._link(row, appt, order, origin=Origin.YOUTY)
        outbound.adopt_treatwell_details(appt.id, [{**row.tw, "order": order}], before)
        left = [other for other in (op.result or {}).get("tried") or [] if other != item]
        op.result = {**(op.result or {}), "tried": left}
        op.save(update_fields=["result", "updated_at"])
        self.report.linked += 1
        self._check_there(appt)

    def _already_here(self, row: Row, operator: Operator, card: dict) -> tuple[Appointment, int] | None:
        """(la visita, il posto del servizio), se quell'appuntamento è già in agenda senza legame.

        Il salone aveva importato le visite da un file, le aveva scritte a mano, o
        ha tolto e rimesso il collegamento: al primo aggancio ogni prenotazione
        futura entrava una seconda volta (06-12 della revisione del 22/12/2026).
        Stessa cliente, stessa operatrice, stesso inizio: è la stessa.
        """
        client = customers.find(self.salon, card, source=self.source)
        visits = (
            Appointment.objects.filter(
                mapping.served(self.conn), salon=self.salon,
                start__lte=row.start, start__gt=row.start - LONGEST_VISIT, items__operator=operator,
            )
            .exclude(status__in=Appointment.INACTIVE_STATUSES)
            .distinct()
            .select_related("client__contact_client")
            .prefetch_related("items")
        )
        for visit in visits:
            at = visit.start
            for order, item in enumerate(visit.items.all()):
                if at == row.start and item.operator_id == operator.id and customers.same_client(visit.client, card, client):
                    taken = self.links(appointment=visit, item_order=order, remote_state__in=ACTIVE_STATES, **self.conn.owned())
                    if not taken.exists():
                        return visit, order
                at += dt.timedelta(minutes=item.duration_min + item.soak_min)
        return None

    def _adopt(self, row: Row, appt: Appointment, order: int, card: dict) -> None:
        """Lega l'appuntamento alla visita che c'è già: qui e là non cambia niente."""
        service = appt.items.select_related("service")[order].service
        there = row.remote["remote_service_id"]
        mine = mapping.treatwell_id_for(service, mapping.SERVICE, source=self.source, prefer=there)
        born_there = appt.created_via in (Appointment.CreatedVia.TREATWELL, Appointment.CreatedVia.IMPORT)
        self._link(
            row, appt, order, origin=Origin.TREATWELL if born_there else Origin.YOUTY,
            # Un servizio diverso (il file dell'import ne aveva un altro) resta com'è, di qua e di là.
            asked={"service_id": mine} if mine not in (None, there) else {},
        )
        customers.remember(self.salon, card, appt.client, source=self.source)
        self.report.linked += 1
        if self._our_op(appt) is not None:
            self._check_there(appt)   # era in coda per essere prenotata là: ci sarebbe finita due volte

    def _create(self, row: Row, operator: Operator, card: dict) -> None:
        service = self.local(mapping.SERVICE, row.remote["remote_service_id"]) or mapping.placeholder_service(self.salon)
        client = customers.find_or_create(self.salon, card, source=self.source)
        appt = Appointment.objects.create(
            salon=self.salon,
            # La sede collegata a Treatwell (senza scelta, la principale come prima).
            location=mapping.location_for(self.conn),
            client=client,
            operator=operator,
            start=row.start,
            status=Status.CONFIRMED,
            created_via=Appointment.CreatedVia.TREATWELL,
            note=NOTE,
        )
        from apps.catalog.services import price_for  # lazy: il listino per sede è del catalogo

        AppointmentService.objects.create(
            appointment=appt,
            service=service,
            operator=operator,
            duration_min=row.remote["remote_duration_min"] or service.duration_min or 60,
            soak_min=0,
            # Il prezzo della sede collegata, come al banco e dall'app: con il listino
            # del salone la piega da 35 € a Nord nasceva a 30 € e la cassa incassava meno.
            # Senza righe di listino per sede è il prezzo di sempre.
            price=price_for(service, appt.location) if service.name_it != mapping.PLACEHOLDER_SERVICE_NAME else 0,
        )
        self._link(row, appt, 0, origin=Origin.TREATWELL)
        self._log(appt, "appointment.created", row.id, f"Prenotazione dal gestionale esterno per {client.full_name}")
        if appt.start > timezone.now():
            # Una visita di stamattina letta adesso non dice che la cliente è tornata.
            archived.booked(
                client, f"{card['first_name']} {card['last_name']}", how="dal gestionale esterno", source="treatwell"
            )
        self.report.created += 1


def apply_changes(conn: TreatwellConnection, appointments: list[dict], cards: list[dict] | None = None) -> dict:
    """Porta in agenda gli appuntamenti cambiati su Treatwell. Idempotente.

    `cards`: le clienti arrivate nello stesso annuncio (`driver.normalize_customer`).
    """
    report = _Arrivals(conn, cards).run(appointments)
    if report.changed:
        # Non a ogni lettura: le riletture ripassano anche ciò che qui c'era già.
        conn.last_change_at = timezone.now()
        conn.save(update_fields=["last_change_at", "updated_at"])
    note_unmapped_staff(conn, report.unmapped_staff)
    return report.as_dict()


def note_unmapped_staff(conn: TreatwellConnection, found=()) -> None:
    """Tiene l'elenco delle operatrici di Treatwell con prenotazioni rimaste fuori, e l'avviso.

    L'avviso spariva alla prima prenotazione di una collega abbinata, e delle
    altre non si accorgeva più nessuno (06-14 della revisione del 22/12/2026):
    resta finché ogni operatrice dell'elenco non è abbinata.
    """
    ids = {*(conn.unmapped_staff or []), *found}
    left = sorted(ids - mapping.local_ids(conn.salon, mapping.STAFF, ids, source=conn.ref_source).keys())
    error = conn.last_error
    if left:
        names = ", ".join(mapping.name_there(conn, mapping.STAFF, staff_id) for staff_id in left)
        error = f"{UNMAPPED_PREFIX} {names}"[:500]
    elif error.startswith(UNMAPPED_PREFIX):
        error = ""
    if (left, error) != (conn.unmapped_staff, conn.last_error):
        conn.unmapped_staff, conn.last_error = left, error
        conn.save(update_fields=["unmapped_staff", "last_error", "updated_at"])
