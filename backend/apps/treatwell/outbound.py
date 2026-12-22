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
Un'operazione si può interrompere a metà (rete, scheda chiusa, deploy): l'esito
porta anche ciò che era già fatto, e quello che non si sa resta scritto
sull'operazione (`_leftovers`), così il tentativo dopo guarda prima di scrivere.

Con più sedi collegate (un collegamento per sede) ogni collegamento confronta la
visita con le sue righe e ha la sua coda: verso la venue di Monza si prenotano
solo le visite di Monza (`mapping.serves`), con gli id che le operatrici hanno là.
"""

import datetime as dt
import logging

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.agenda.models import Appointment
from apps.agenda.services.locking import lock_salon
from apps.core.services import log_activity

from . import bridge, mapping
from .driver import LOGIN_CODES, lost_draft
from .models import TreatwellAppointment, TreatwellConnection, TreatwellOp
from .remote import ACTIVE_STATES, remote_state, written

logger = logging.getLogger("youty.treatwell")

# Le visite già passate non si riscrivono: su Treatwell le chiude la reception.
PAST_GRACE = dt.timedelta(hours=2)
MAX_ATTEMPTS = 5
# Un'operazione mandata al plugin che dopo questo tempo non ha un esito non l'avrà
# più: il processo che la seguiva è caduto. Torna in coda, e il tentativo dopo
# cerca su Treatwell quello che questa può aver scritto.
SENT_TIMEOUT = dt.timedelta(minutes=5)
# Il plugin non è entrato nel gestionale o si è scollegato: non è un tentativo
# andato male, e non deve consumarne. Con la sessione scaduta di sera, in un quarto
# d'ora le visite della notte erano tutte «non riuscite», da rilanciare a mano una
# per una (06-21 della revisione del 22/12/2026).
WAITING_CODES = LOGIN_CODES | {"DISCONNECTED"}
WAITING_PAUSE = dt.timedelta(minutes=1)
# Quello che identifica la richiesta fatta a Treatwell per un servizio.
ASKED = ("date", "time", "staff_id", "service_id")

Kind = TreatwellOp.Kind
Status = TreatwellOp.Status


class Blocked(Exception):
    """La visita non si può scrivere su Treatwell finché manca un abbinamento."""


def _writable(conn: TreatwellConnection | None) -> bool:
    return bool(conn and conn.paired and conn.writes_enabled)


# ---- la visita e Treatwell a confronto ---------------------------------------


def desired_items(appt: Appointment, *, source: str = mapping.SOURCE, links=()) -> list[dict]:
    """La visita come appuntamenti di Treatwell, uno per servizio, nell'ordine.

    `service_id` è None per il segnaposto «Prenotazione Treatwell» (la visita
    è arrivata da Treatwell con un servizio non abbinato): lì il servizio resta
    quello di Treatwell e non si confronta. `source`: gli abbinamenti del
    collegamento. `links`: gli appuntamenti che la visita ha già là, che tengono
    il loro id di operatrice e servizio finché vuol dire la stessa cosa.
    """
    items = list(appt.items.select_related("service", "operator").order_by("order", "id"))
    there = {link.item_order: link for link in links}
    out = []
    start = appt.start
    for order, item in enumerate(items):
        link = there.get(order)
        staff_id = mapping.treatwell_id_for(
            item.operator, mapping.STAFF, source=source, prefer=link and link.remote_staff_id
        )
        if staff_id is None:
            raise Blocked(f"Operatrice «{item.operator.full_name}» non abbinata al gestionale esterno")
        if item.service.name_it == mapping.PLACEHOLDER_SERVICE_NAME:
            service_id = None
        else:
            service_id = mapping.treatwell_id_for(
                item.service, mapping.SERVICE, source=source, prefer=link and link.remote_service_id
            )
            if service_id is None:
                raise Blocked(f"Servizio «{item.service.name_it}» non abbinato al gestionale esterno")
        out.append(
            {
                "order": order,
                "staff_id": staff_id,
                "service_id": service_id,
                **written(start),
                "duration_min": item.duration_min + item.soak_min,
            }
        )
        start = start + dt.timedelta(minutes=item.duration_min + item.soak_min)
    return out


def _matches(link: TreatwellAppointment, want: dict) -> bool:
    """L'appuntamento di Treatwell è già come lo vuole la visita?

    La durata non si confronta: Treatwell la decide dal servizio e
    dall'operatrice, e il plugin non può cambiarla. Una durata diversa (scelta a
    mano, una posa, un aggiuntivo da zero minuti) rimetteva in coda lo stesso
    spostamento a ogni giro, senza fine (06-07 della revisione del 22/12/2026).
    Lo stesso vale per le differenze che vanno bene così (`asked`): ciò che gli
    abbiamo già chiesto e ha scritto a modo suo, ciò che la visita non può seguire.
    """
    if link.remote_state not in ACTIVE_STATES or link.remote_start is None:
        return False
    there = {**written(link.remote_start), "staff_id": link.remote_staff_id, "service_id": link.remote_service_id}
    fine = link.asked or {}
    return all(want[key] in (there[key], fine.get(key)) for key in ASKED if want[key] is not None)


def _customer(appt: Appointment, *, source: str = mapping.SOURCE) -> dict:
    client = appt.client
    contact = client.contact_client if not client.phone and client.contact_client_id else None
    return {
        "treatwell_id": mapping.treatwell_id_for(client, mapping.CUSTOMER, source=source),
        "full_name": client.full_name,
        "phone": client.phone or (contact.phone if contact else ""),
        "email": client.email or "",
    }


def _live(links: list[TreatwellAppointment]) -> list[TreatwellAppointment]:
    return [link for link in links if link.remote_state in ACTIVE_STATES]


def _latest(links: list[TreatwellAppointment]) -> list[TreatwellAppointment]:
    """Per ogni servizio l'ultimo appuntamento avuto là: quelli di prima li ha sostituiti uno spostamento di giorno."""
    return list({link.item_order: link for link in sorted(links, key=lambda link: link.id)}.values())


def _gone(appt: Appointment | None) -> bool:
    """La visita non occupa più l'orario: su Treatwell va disdetta."""
    return appt is None or appt.status == Appointment.Status.CANCELLED or bool(appt.removed_from_agenda_at)


def _still_to_come(appt: Appointment) -> bool:
    return appt.status == Appointment.Status.CONFIRMED and appt.start >= timezone.now() - PAST_GRACE


def plan(
    appt: Appointment | None,
    links: list[TreatwellAppointment],
    *,
    in_scope: bool = True,
    source: str = mapping.SOURCE,
    check: bool = False,
) -> tuple[str, dict] | None:
    """L'operazione che porta Treatwell allo stato della visita, o None se coincidono.

    `in_scope` falso: la visita è di un'altra sede (`mapping.serves`). Là non si
    prenota, e non resta «ferma» per operatrici che non c'entrano; ma se è già
    su Treatwell (scritta prima della scelta della sede, o arrivata da lì) la si
    tiene allineata come sempre, così una disdetta qui non lascia l'orario
    occupato là. Disdire là una visita viva solo perché ha cambiato sede no:
    la decisione resta alla reception.

    `check`: un tentativo di prima può aver scritto là qualcosa di cui non si sa
    (`_leftovers`): anche se tutto sembra a posto si manda il plugin a vedere.
    """
    live = _live(links)
    if _gone(appt):
        if not live and not check:
            return None
        return Kind.CANCEL, {"treatwell_ids": [link.treatwell_id for link in live]}
    # Un no-show non si disdice là: per Treatwell sarebbe una visita annullata dal
    # salone, e la cliente ne riceverebbe l'avviso (06-19). La segna la reception.
    if not _still_to_come(appt):
        return None
    if not live and not in_scope:
        return None
    if not live and appt.created_via == Appointment.CreatedVia.TREATWELL and links:
        # Arrivata da Treatwell e là non più attiva: è Treatwell a decidere. A meno
        # che a disdirla là siamo stati noi: annullata qui per sbaglio e rimessa in
        # agenda, restava confermata qui e libera là (06-15).
        if not any(link.cancelled_by_us for link in _latest(links)):
            return None
    want = desired_items(appt, source=source, links=live)
    if live and not check and _aligned(links, live, want):
        return None
    payload = {
        "items": want,
        "customer": _customer(appt, source=source),
        "notes": (appt.note or "")[:500],
    }
    if not live:
        return Kind.BOOK, payload
    payload["treatwell_ids"] = [link.treatwell_id for link in live]
    return Kind.MOVE, payload


def _aligned(links, live, want: list[dict]) -> bool:
    """La visita e i suoi appuntamenti là coincidono?

    Un servizio tolto su Treatwell resta nella visita, con l'avviso «da
    controllare»: finché il resto coincide non è una differenza nata qui, e non
    lo si rimette là di testa nostra. Se poi la reception cambia la visita, là
    va la visita com'è.
    """
    if len(live) < len(want):
        kept = {link.item_order for link in live}
        dropped = {link.item_order for link in _latest(links) if not link.cancelled_by_us} - kept
        want = [w for w in want if w["order"] not in dropped]
    return len(live) == len(want) and all(_matches(link, w) for link, w in zip(live, want))


# ---- la coda -------------------------------------------------------------------


def _goal(kind: str, payload: dict) -> tuple:
    """Che cosa si vuole ottenere là: con quali id ci si arriva può cambiare a ogni tentativo."""
    if kind == Kind.CANCEL:
        return kind, sorted(payload.get("treatwell_ids") or [])
    return "visit", payload.get("items") or []


def _leftovers(ops) -> dict:
    """Che cosa possono aver lasciato su Treatwell i tentativi di cui non si sa l'esito.

    `tried`: i servizi chiesti da un tentativo finito nel nulla (il driver li
    cerca là, vedi `Driver._tried`). `drafts`: le bozze di cui non si sa se la
    conferma è passata, o se sono nate (`driver.lost_draft`). Seguono la visita:
    passano all'operazione che sostituisce quella non riuscita, e alla disdetta
    se la visita si annulla.
    """
    out: dict[str, list] = {}
    for op in ops:
        for key in ("tried", "drafts"):
            for value in (op.result or {}).get(key) or []:
                if value not in out.setdefault(key, []):
                    out[key].append(value)
    return {key: values for key, values in out.items() if values}


def _add_tried(op: TreatwellOp) -> None:
    """L'operazione può aver scritto là senza che si sappia: i suoi servizi, e le bozze, vanno cercati."""
    if op.kind == Kind.CANCEL:
        return  # gli id li ha già tutti
    mark = {"customer": op.payload.get("customer") or {}}
    if op.kind == Kind.MOVE:
        mark["moved"] = True
    before, items = op.result or {}, op.payload.get("items") or []
    tried = before.get("tried") or []
    new = [{**item, **mark} for item in items]
    lost = [lost_draft(item, op.sent_at, timezone.now()) for item in items]
    op.result = {
        **before,
        "tried": tried + [item for item in new if item not in tried],
        "drafts": (before.get("drafts") or []) + lost,
    }


def reconcile(appointment_id: int, salon_id: int, *, retry_failed: bool = True) -> TreatwellOp | None:
    """Prepara (o toglie) l'operazione su Treatwell per una visita, per ogni collegamento
    del salone con le scritture accese. Idempotente.

    `retry_failed` falso: un'operazione già «non riuscita» che chiederebbe la
    stessa cosa resta lì, a chi guarda il pannello (è il giro dopo ogni esito e
    il controllo periodico: altrimenti si ritenterebbe all'infinito).

    Ritorna l'operazione del primo collegamento che ne ha una (con un collegamento
    solo, la sua, come prima).
    """
    first = None
    conns = TreatwellConnection.objects.select_related("salon").filter(salon_id=salon_id).order_by("id")
    for conn in conns:
        if _writable(conn):
            op = reconcile_one(conn, appointment_id, retry_failed=retry_failed)
            first = first or op
    return first


def reconcile_one(conn: TreatwellConnection, appointment_id: int, *, retry_failed: bool = True) -> TreatwellOp | None:
    """Come `reconcile`, per un collegamento solo (con le scritture accese)."""
    salon_id = conn.salon_id
    with transaction.atomic():
        lock_salon(conn.salon)
        appt = (
            Appointment.objects.select_related("client__contact_client")
            .filter(pk=appointment_id, salon_id=salon_id)
            .first()
        )
        links = list(
            TreatwellAppointment.objects.filter(salon_id=salon_id, appointment_id=appointment_id, **conn.owned())
            .order_by("item_order", "id")
        )
        # Anche quelle non riuscite: se la visita ora chiede altro sono superate, e
        # quello che possono aver lasciato là passa all'operazione nuova.
        ops = list(
            TreatwellOp.objects.select_for_update()
            .filter(
                salon_id=salon_id,
                appointment_id=appointment_id,
                status__in=[*TreatwellOp.OPEN_STATUSES, Status.FAILED],
                **conn.owned(),
            )
            .order_by("id")
        )
        if any(op.status == Status.SENT for op in ops):
            # Il plugin sta già lavorando su questa visita: si ricontrolla
            # quando arriva l'esito (vedi `apply_result`).
            return None
        left = _leftovers(ops)
        in_scope = appt is None or mapping.serves(conn, appt)
        try:
            planned = plan(appt, links, in_scope=in_scope, source=conn.ref_source, check=bool(left))
        except Blocked as exc:
            return _upsert(conn, appointment_id, ops, None, {}, left, blocked=str(exc))
        if planned is None:
            _supersede(ops)
            return None
        kind, payload = planned
        failed = [op for op in ops if op.status == Status.FAILED]
        if not retry_failed and any(_goal(op.kind, op.payload) == _goal(kind, payload) for op in failed):
            return None
        return _upsert(conn, appointment_id, ops, kind, payload, left)


def _supersede(ops) -> None:
    for op in ops:
        op.status = Status.SUPERSEDED
        op.save(update_fields=["status", "updated_at"])


def _upsert(conn, appointment_id, ops, kind, payload, left: dict, *, blocked: str = "") -> TreatwellOp:
    op = next((op for op in ops if op.status in TreatwellOp.OPEN_STATUSES), None)
    _supersede([other for other in ops if other is not op])
    if op is None:
        op = TreatwellOp(salon=conn.salon, connection=conn.owner, appointment_id=appointment_id)
    op.result = left
    if blocked:
        op.kind = op.kind or Kind.BOOK
        op.status = Status.BLOCKED
        op.last_error = blocked[:500]
        op.save()
        return op
    if op.pk and op.status == Status.PENDING and _goal(op.kind, op.payload) == _goal(kind, payload):
        # La stessa richiesta: restano i tentativi fatti e l'attesa prima del prossimo.
        op.kind, op.payload = kind, payload
        op.save()
        return op
    op.kind = kind
    op.payload = payload
    op.status = Status.PENDING
    op.last_error = ""
    op.attempts = 0
    # Di quando è la richiesta: se intanto la visita cambia anche là, vale l'ultima (`inbound._came`).
    op.created_at = timezone.now()
    if not left:
        # Con un tentativo dall'esito ignoto si aspetta comunque: può essere ancora in corso là.
        op.next_attempt_at = None
    op.save()
    bridge.notify(conn.salon_id)
    return op


def reconcile_deleted(salon_id: int, links: list[dict]) -> TreatwellOp | None:
    """Una visita cancellata davvero (es. «torna indietro» di una creazione): disdetta su Treatwell.

    `links`: le righe della visita, con `connection_id` (None = primo collegamento):
    ogni venue disdice le sue. Quello che di quella visita era ancora in coda non
    parte più (`_drop_orphans`). Ritorna la prima operazione creata.
    """
    with transaction.atomic():
        _drop_orphans(TreatwellOp.objects.filter(salon_id=salon_id))
    first = None
    by_conn: dict = {}
    for link in links:
        if link["remote_state"] in ACTIVE_STATES:
            by_conn.setdefault(link.get("connection_id"), []).append(link["treatwell_id"])
    for conn_id, live in by_conn.items():
        conns = TreatwellConnection.objects.filter(salon_id=salon_id)
        conn = conns.filter(pk=conn_id).first() if conn_id else conns.filter(ref_source=mapping.SOURCE).first()
        if _writable(conn):
            op = _cancel_there(conn, live)
            first = first or op
    return first


def _cancel_there(conn, treatwell_ids: list[int], left: dict | None = None) -> TreatwellOp:
    op = TreatwellOp.objects.create(
        salon_id=conn.salon_id, connection=conn.owner, kind=Kind.CANCEL,
        payload={"treatwell_ids": treatwell_ids}, result=left or {},
    )
    bridge.notify(conn.salon_id)
    return op


def _drop_orphans(ops) -> None:
    """Prenotazioni e spostamenti di una visita che non c'è più: non partono.

    La reception crea una visita e preme «torna indietro» prima che il plugin
    l'abbia scritta: l'operazione restava in coda senza visita, e il plugin
    prenotava su Treatwell una visita che qui non esiste (06-09 della revisione
    del 22/12/2026). Se un tentativo può già averla scritta, diventa la disdetta.
    """
    orphans = ops.select_for_update().filter(
        appointment=None, kind__in=(Kind.BOOK, Kind.MOVE), status__in=(Status.PENDING, Status.BLOCKED, Status.FAILED)
    )
    for op in orphans:
        if _leftovers([op]):
            op.kind, op.payload = Kind.CANCEL, {"treatwell_ids": []}
            op.status, op.attempts, op.last_error = Status.PENDING, 0, ""
        else:
            op.status = Status.SUPERSEDED
        op.save()


# ---- verso il plugin ------------------------------------------------------------


def claim(salon_id: int, limit: int = 10, *, conn: TreatwellConnection | None = None) -> list[dict]:
    """Le operazioni da mandare al plugin adesso (segnate «inviate»).

    Una per visita alla volta, nell'ordine in cui sono nate; nessuna se le
    scritture sono spente o il plugin è stato scollegato: quelle già in coda
    partivano lo stesso (06-11 della revisione del 22/12/2026).
    `conn`: solo le operazioni di quel collegamento (il plugin di una sede non
    esegue quelle della venue di un'altra); senza, tutte quelle del salone.
    """
    conns = [conn] if conn is not None else TreatwellConnection.objects.filter(salon_id=salon_id)
    conns = [c for c in conns if _writable(c)]
    if not conns:
        return []
    mine = Q()
    for c in conns:
        mine |= Q(**c.owned())
    ops = TreatwellOp.objects.filter(mine, salon_id=salon_id)
    for appointment_id in _release_stale(ops):
        # Mentre era «inviata» la visita può essere cambiata senza che si accodasse niente.
        reconcile(appointment_id, salon_id, retry_failed=False)

    now = timezone.now()
    out = []
    with transaction.atomic():
        _drop_orphans(ops)
        busy = set(
            ops.filter(status=Status.SENT).exclude(appointment_id=None).values_list("appointment_id", flat=True)
        )
        candidates = ops.select_for_update(skip_locked=True).filter(status=Status.PENDING).order_by("id")
        for op in candidates:
            if _all_past(op, now):
                # Il plugin è rimasto spento per giorni: quella visita c'è già stata (06-27).
                _supersede([op])
                continue
            if op.next_attempt_at and op.next_attempt_at > now:
                continue
            if op.appointment_id and op.appointment_id in busy:
                continue
            op.status = Status.SENT
            op.sent_at = now
            op.attempts += 1
            op.save(update_fields=["status", "sent_at", "attempts", "updated_at"])
            busy.add(op.appointment_id)
            out.append(_for_the_plugin(op))
            if len(out) >= limit:
                break
    return out


def _release_stale(ops) -> list[int]:
    """Rimette in coda le «inviate» senza esito; ritorna le visite da ricontrollare.

    Diventavano «non riuscite», anche quelle mai partite, e una disdetta fatta in
    quei minuti si perdeva: la prenotazione restava viva su Treatwell (06-10
    della revisione del 22/12/2026).
    """
    touched = []
    with transaction.atomic():
        stale = ops.select_for_update().filter(status=Status.SENT, sent_at__lt=timezone.now() - SENT_TIMEOUT)
        for op in stale:
            _add_tried(op)
            op.next_attempt_at = None
            if op.attempts < MAX_ATTEMPTS:
                op.status = Status.PENDING
            else:
                _fail(op, "Nessuna risposta dal plugin: controlla sul gestionale esterno prima di riprovare")
            op.save()
            if op.appointment_id:
                touched.append(op.appointment_id)
    return touched


def _all_past(op: TreatwellOp, now) -> bool:
    items = op.payload.get("items") or []
    return op.kind != Kind.CANCEL and bool(items) and all(_start(i) < now - PAST_GRACE for i in items)


def _start(item: dict) -> dt.datetime:
    return timezone.make_aware(dt.datetime.fromisoformat(f"{item['date']}T{item['time']}"))


def _owner(op: TreatwellOp) -> dict:
    return {"connection_id": op.connection_id} if op.connection_id else {"connection__isnull": True}


def _for_the_plugin(op: TreatwellOp) -> dict:
    """L'operazione come la legge il driver (`Driver.execute`)."""
    payload = dict(op.payload)
    left = _leftovers([op])
    who = payload.get("customer")
    if who and not who.get("treatwell_id") and op.appointment_id:
        # La cliente nuova può essere nata là con un'altra sua visita, dopo che
        # questa era già in coda: senza guardare adesso, là nasceva due volte.
        source = op.connection.ref_source if op.connection_id else mapping.SOURCE
        known = mapping.treatwell_id_for(op.appointment.client, mapping.CUSTOMER, source=source)
        payload["customer"] = {**who, "treatwell_id": known}
    days = {item["date"] for item in [*(payload.get("items") or []), *left.get("tried", [])]}
    linked = []
    if days:
        linked = list(
            TreatwellAppointment.objects.filter(
                salon_id=op.salon_id, remote_state__in=ACTIVE_STATES, **_owner(op),
                remote_start__date__gte=min(days), remote_start__date__lte=max(days),
            )
            .exclude(appointment_id=op.appointment_id)
            .values_list("treatwell_id", flat=True)
        )
    return {
        "id": op.id,
        "kind": op.kind,
        "appointment_id": op.appointment_id,
        **payload,
        **left,
        "linked_ids": linked,
        "claimed_at": op.sent_at.isoformat(),
    }


# ---- l'esito --------------------------------------------------------------------


def apply_result(conn: TreatwellConnection, msg: dict) -> int | None:
    """L'esito di un'operazione dal plugin. Ritorna la visita da ricontrollare, se c'è:
    mentre il plugin lavorava può essere cambiata ancora.

    `msg`: {"op_id", "claimed_at", "ok", "appointments": [appuntamento di
    Treatwell, con "order"], "cancelled": [id], "replaced": {id: id nuovo},
    "customer_id", "conflict": "..."} e, se non è riuscita, {"error", "code",
    "retry": bool, "drafts": [vedi `_leftovers`], "unsure": bool}. Anche
    un'operazione non riuscita dice che cosa è già successo là (`driver.Progress`).
    """
    # Solo le operazioni di questo collegamento: il plugin di una sede non chiude
    # quelle della venue di un'altra.
    op = TreatwellOp.objects.filter(salon=conn.salon, pk=msg.get("op_id"), **conn.owned()).first()
    if op is None:
        return None
    with transaction.atomic():
        lock_salon(conn.salon)
        op = TreatwellOp.objects.select_for_update().get(pk=op.pk)
        _remember(conn, op, msg)
        claimed = parse_datetime(msg.get("claimed_at") or "")
        if claimed and (op.status != Status.SENT or op.sent_at != claimed):
            # L'esito di una consegna che era stata data per persa: l'operazione è
            # già ripartita. Quello che è successo là ora si sa, e basta.
            return op.appointment_id
        if op.appointment_id is None and op.kind != Kind.CANCEL:
            _undo_orphan(conn, op, msg)
            return None
        if msg.get("ok"):
            _done(conn, op, msg)
        else:
            _not_done(op, msg)
        op.save()
    return op.appointment_id


def _done(conn, op: TreatwellOp, msg: dict) -> None:
    op.status = Status.DONE
    op.done_at = timezone.now()
    op.result = {k: msg.get(k) for k in ("appointments", "cancelled") if msg.get(k)}
    notes = [str(msg.get("conflict") or ""), *_shorter_there(op, msg.get("appointments") or [])]
    op.conflict = "; ".join(note for note in notes if note)[:200]
    op.last_error = ""
    if op.conflict and op.appointment_id:
        log_activity(
            conn.salon,
            "treatwell.conflict",
            f"Sul gestionale esterno: {op.conflict}",
            location=conn.location_id,
            payload={"appointment_id": op.appointment_id, "source": "treatwell"},
        )


def _carry_on(op: TreatwellOp, msg: dict) -> None:
    """Il tentativo si è fermato a metà: il prossimo riparte da quello che c'è là adesso."""
    replaced = {int(k): v for k, v in (msg.get("replaced") or {}).items()}
    removed = {int(i) for i in msg.get("cancelled") or []}
    if op.payload.get("treatwell_ids"):
        ids = [replaced.get(i, i) for i in op.payload["treatwell_ids"] if i in replaced or i not in removed]
        op.payload = {**op.payload, "treatwell_ids": ids}
    if "drafts" in msg:
        op.result = {**(op.result or {}), "drafts": msg["drafts"]}
    if msg.get("unsure"):
        _add_tried(op)


def _not_done(op: TreatwellOp, msg: dict) -> None:
    _carry_on(op, msg)
    error = str(msg.get("error") or "Errore sconosciuto dal plugin")
    if msg.get("code") in WAITING_CODES:
        op.attempts = max(op.attempts - 1, 0)
        op.status = Status.PENDING
        op.next_attempt_at = timezone.now() + WAITING_PAUSE
        op.last_error = error[:500]
    elif msg.get("retry") and op.attempts < MAX_ATTEMPTS:
        op.status = Status.PENDING
        op.next_attempt_at = timezone.now() + dt.timedelta(seconds=30 * 2 ** op.attempts)
        op.last_error = error[:500]
    else:
        _fail(op, error)


def _fail(op: TreatwellOp, error: str) -> None:
    op.status = Status.FAILED
    op.last_error = error[:500]
    conn = op.connection
    if conn is None:
        conn = TreatwellConnection.objects.filter(salon_id=op.salon_id, ref_source=mapping.SOURCE).first()
    log_activity(
        op.salon,
        "treatwell.failed",
        f"Non scritto sul gestionale esterno: {op.last_error}",
        location=conn.location_id if conn else None,
        payload={"appointment_id": op.appointment_id, "source": "treatwell"},
    )


def _undo_orphan(conn, op: TreatwellOp, msg: dict) -> None:
    """La visita è stata cancellata mentre il plugin la scriveva: quello che ha scritto si disdice."""
    there = [int(tw["id"]) for tw in msg.get("appointments") or [] if remote_state(tw)["remote_state"] in ACTIVE_STATES]
    left = {}
    if msg.get("ok"):
        op.status, op.done_at = Status.DONE, timezone.now()
    else:
        _carry_on(op, msg)
        left = _leftovers([op])
        there += [i for i in op.payload.get("treatwell_ids") or [] if i not in there]
        op.status = Status.SUPERSEDED
    op.save()
    if there or left:
        _cancel_there(conn, there, left)


def _remember(conn: TreatwellConnection, op: TreatwellOp, msg: dict) -> None:
    """Segna sui legami che cosa è successo davvero là, anche se l'operazione si è fermata a metà."""
    rows = msg.get("appointments") or []
    wanted = {item["order"]: item for item in op.payload.get("items") or []}
    before = {}
    if op.appointment_id:
        before = {
            link.item_order: link
            for link in TreatwellAppointment.objects.filter(
                salon=conn.salon, appointment_id=op.appointment_id, remote_state__in=ACTIVE_STATES, **conn.owned()
            )
        }
    for tw in rows:
        order = int(tw.get("order") or 0)
        want = wanted.get(order) or {}
        TreatwellAppointment.objects.update_or_create(
            salon=conn.salon,
            treatwell_id=int(tw["id"]),
            defaults={
                "appointment_id": op.appointment_id,
                "item_order": order,
                "origin": TreatwellAppointment.Origin.YOUTY,
                "connection": conn.owner,
                "cancelled_by_us": False,
                # Solo a cose fatte: a metà l'orario può essere ancora provvisorio.
                "asked": {k: want[k] for k in ASKED} if msg.get("ok") and want else {},
                "remote_pending": {},
                **remote_state(tw),
            },
        )
    if op.appointment_id:
        adopt_treatwell_details(op.appointment_id, rows, before)
        _remember_customer(op, msg, source=conn.ref_source)
    gone = [int(tw_id) for tw_id in msg.get("cancelled") or []]
    now = timezone.now()
    TreatwellAppointment.objects.filter(salon=conn.salon, treatwell_id__in=gone).update(
        # Con l'ora di adesso: un annuncio di prima, arrivato in ritardo, non lo deve far tornare vivo.
        remote_state="canceled", remote_updated_at=now, cancelled_by_us=True, asked={}, remote_pending={}, updated_at=now,
    )


def _remember_customer(op: TreatwellOp, msg: dict, *, source: str) -> None:
    """La cliente creata (o ritrovata) là si abbina alla scheda qui.

    Mai se quell'id è già di un'altra scheda: la figlia prenotata col numero della
    madre si portava via l'abbinamento, e le prenotazioni della madre finivano a lei.
    """
    ids = [msg.get("customer_id"), *(tw.get("customer_id") for tw in msg.get("appointments") or [])]
    tw_id = next((i for i in ids if i), None)
    client = op.appointment.client
    if tw_id is None or mapping.treatwell_id_for(client, mapping.CUSTOMER, source=source) is not None:
        return
    if mapping.local_for(op.salon, mapping.CUSTOMER, tw_id, source=source) is None:
        mapping.link(op.salon, mapping.CUSTOMER, tw_id, client, source=source)


def adopt_treatwell_details(appointment_id: int, rows: list[dict], before: dict) -> None:
    """Dopo la scrittura su Treatwell la visita prende da lì la durata, se non l'ha scelta il salone.

    Treatwell ha la durata per operatrice (il refill di Alessia dura più di
    quello delle colleghe), il portale una per servizio: al posto di quella di
    listino si tiene quella di Treatwell, che è il tempo che l'operatrice resta
    occupata davvero. Una durata decisa qui resta: la reception allungava la
    manicure a 90 minuti e dopo il giro del plugin tornava a 60, con la
    mezz'ora di nuovo in vendita; un aggiuntivo da zero minuti ne prendeva 30 e
    la visita finiva sopra la successiva; una posa si perdeva (06-07 della
    revisione del 22/12/2026). `before`: gli appuntamenti che la visita aveva
    là, per posto: se la durata era quella di Treatwell, continua a seguirla.
    `update()` e non `save()`: non è una modifica da riportare su Treatwell.
    """
    from apps.agenda.models import AppointmentService  # lazy
    from apps.catalog.services import duration_for  # lazy: il listino per sede è del catalogo

    items = list(
        AppointmentService.objects.filter(appointment_id=appointment_id)
        .select_related("service", "appointment")
        .order_by("order", "id")
    )
    for tw in rows:
        order, minutes = int(tw.get("order") or 0), int(tw.get("duration_min") or 0)
        if order >= len(items) or not minutes:
            continue
        item, link = items[order], before.get(order)
        if item.soak_min or not item.duration_min or item.duration_min == minutes:
            continue
        followed = link is not None and link.remote_duration_min == item.duration_min
        listed = item.duration_min == duration_for(item.service, item.appointment.location_id)
        same = link is not None and (link.remote_staff_id, link.remote_service_id) == (tw.get("staff_id"), tw.get("service_id"))
        if followed or (listed and not same):
            AppointmentService.objects.filter(pk=item.pk).update(duration_min=minutes)


def _shorter_there(op: TreatwellOp, rows: list[dict]) -> list[str]:
    """I servizi che là durano meno che qui: il tempo in più, su Treatwell, è ancora in vendita."""
    if not op.appointment_id:
        return []
    items = list(op.appointment.items.select_related("service").order_by("order", "id"))
    out = []
    for tw in rows:
        order, minutes = int(tw.get("order") or 0), int(tw.get("duration_min") or 0)
        if order < len(items) and minutes and items[order].duration_min > minutes:
            out.append(
                f"{items[order].service.name_it} dura {minutes} minuti invece di {items[order].duration_min}: "
                "il tempo in più là resta prenotabile"
            )
    return out


# ---- dalla dashboard, e il recupero di ciò che manca ------------------------------


def retry(op: TreatwellOp) -> None:
    """Rimette in coda un'operazione non riuscita o ferma (dalla dashboard)."""
    if op.status not in (Status.FAILED, Status.BLOCKED):
        return
    if op.appointment_id:
        # La sostituisce una nuova, che eredita ciò che questa può aver lasciato là.
        reconcile(op.appointment_id, op.salon_id)
    elif op.kind == Kind.CANCEL:
        op.status = Status.PENDING
        op.attempts = 0
        op.next_attempt_at = None
        op.save(update_fields=["status", "attempts", "next_attempt_at", "updated_at"])
        bridge.notify(op.salon_id)


def unwritten(conn: TreatwellConnection) -> list[int]:
    """Le visite future e confermate della sede che su Treatwell non ci sono.

    Né loro né una uguale (stessa cliente, stessa operatrice, stessa ora): sono i
    doppioni nati in agenda quando le prenotazioni di là non si riconoscevano
    (06-12 della revisione del 22/12/2026), e l'orario là è già occupato una volta.
    """
    there = TreatwellAppointment.objects.filter(
        appointment__client=OuterRef("client"), appointment__operator=OuterRef("operator"),
        appointment__start=OuterRef("start"), appointment__status=Appointment.Status.CONFIRMED,
        salon_id=conn.salon_id, remote_state__in=ACTIVE_STATES, **conn.owned(),
    )
    visits = Appointment.objects.filter(
        mapping.served(conn), ~Exists(there), salon_id=conn.salon_id,
        status=Appointment.Status.CONFIRMED, start__gte=timezone.now(),
    )
    return list(visits.order_by("start", "id").values_list("id", flat=True))


def touched_since(conn: TreatwellConnection, since: dt.datetime) -> list[int]:
    """Le visite ancora da fare cambiate qui da `since` in poi.

    Per il controllo periodico: l'avviso dopo il salvataggio può andare perso (un
    errore del database, il processo riavviato, l'interruttore delle scritture
    appena acceso e non ancora visto da un altro processo), e niente lo
    recuperava. Mai prima dell'accensione: durante la prova il salone annulla
    visite per finta, e su Treatwell sono clienti vere.
    """
    if conn.writes_since is None:
        return []
    visits = Appointment.objects.filter(
        salon_id=conn.salon_id, updated_at__gte=max(since, conn.writes_since), start__gte=timezone.now() - PAST_GRACE
    )
    return list(visits.order_by("start", "id").values_list("id", flat=True))


def failed_visits(conn: TreatwellConnection) -> list[int]:
    """Le visite con un'operazione non riuscita, da ritentare (chi preme «riallinea»)."""
    ops = TreatwellOp.objects.filter(salon_id=conn.salon_id, status=Status.FAILED, **conn.owned())
    for op in ops.filter(appointment=None, kind=Kind.CANCEL):
        retry(op)
    return list(ops.exclude(appointment=None).order_by("appointment_id").values_list("appointment_id", flat=True).distinct())
