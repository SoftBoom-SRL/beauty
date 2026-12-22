"""Una visita dell'agenda segue quello che è cambiato su Treatwell: orario, operatrici, servizi, durate.

Là ogni servizio è un appuntamento a sé, e la reception li trascina uno alla
volta; qui i servizi di una visita vengono uno dopo l'altro, con le attese come
posa. La visita segue finché può. Quello che qui non si può scrivere
(un'operatrice non abbinata, un servizio passato a un altro giorno) resta a parte,
in `TreatwellAppointment.remote_pending`: fra i `remote_*` sembrerebbe una
differenza nata qui, e il plugin rimetterebbe com'era ciò che la reception ha
appena cambiato là (06-08 della revisione del 22/12/2026). A ogni notizia si
riprova: arrivato l'altro servizio, o fatto l'abbinamento, la visita segue.
"""

import datetime as dt
from dataclasses import dataclass

from apps.agenda.models import Appointment, AppointmentService
from apps.agenda.services.external import changed_elsewhere

from . import mapping
from .models import TreatwellAppointment, TreatwellConnection
from .remote import VALUES, day_of, known, written

TIMES = ("remote_start", "remote_duration_min")


@dataclass
class Piece:
    """Un servizio della visita che su Treatwell c'è."""

    link: TreatwellAppointment
    now: dict   # com'è là adesso (le chiavi di VALUES)
    news: bool   # dice qualcosa che non si sapeva

    @classmethod
    def read(cls, link: TreatwellAppointment, remote: dict | None = None, *, before: dict | None = None) -> "Piece":
        """`remote`: i campi `remote_*` appena arrivati, se ce ne sono; `before`: com'era là per quel che se ne sapeva."""
        before = before or known(link)
        # Un campo che manca nell'annuncio non dice che è cambiato.
        now = {**before, **{name: remote[name] for name in VALUES if remote[name] is not None}} if remote else before
        return cls(link, now, now != before)

    @property
    def order(self) -> int:
        return self.link.item_order

    def changed(self, *names) -> bool:
        return any(self.now[name] != getattr(self.link, name) for name in names or VALUES)

    def take(self, *names) -> None:
        for name in names or VALUES:
            setattr(self.link, name, self.now[name])

    def save(self) -> None:
        left = {name: self.now[name] for name in VALUES if self.changed(name)}
        if "remote_start" in left:
            left["remote_start"] = left["remote_start"].isoformat()
        self.link.remote_pending = left
        self.link.save()


def _values(item: AppointmentService) -> tuple:
    return item.service_id, item.operator_id, item.duration_min, item.soak_min, item.price


class Follow:
    """Un giro: la visita, i suoi appuntamenti là, e che cosa resta da controllare.

    `keep_ours`: quello che è cambiato anche qui, dopo di là, resta com'è qui; lo
    porta là la nostra operazione in coda.
    """

    def __init__(self, conn: TreatwellConnection, appt: Appointment, pieces: list[Piece], *, keep_ours: bool = False):
        self.conn, self.appt, self.pieces, self.keep_ours = conn, appt, pieces, keep_ours
        self.items = list(appt.items.select_related("service", "operator"))
        self.start = appt.start
        # I servizi il cui orario di là va d'accordo con quello di qui, anche se è diverso (`asked`).
        self.agreed: set[int] = set()
        self.old_start: dt.datetime | None = None   # l'orario di prima, se la visita si è spostata
        self.changed = False
        self.to_check: list[str] = []
        self.unmapped_staff: set[int] = set()

    def run(self) -> "Follow":
        before = [_values(item) for item in self.items]
        was = self._starts()
        here = [piece for piece in self.pieces if piece.order < len(self.items)]
        for piece in self.pieces:
            if piece.order >= len(self.items):
                self._note(piece, "un servizio là non ha più il suo qui")
        self.agreed = {piece.order for piece in here if self._agree(piece.link, was[piece.order])}
        lengths = [(item.duration_min, item.soak_min) for item in self.items]
        for piece in here:
            item = self.items[piece.order]
            lengths[piece.order] = self._length(item, piece)
            self._staff(item, piece)
            self._service(item, piece)
        self._times(here, was, lengths)
        now = self._starts()
        for piece in here:
            piece.link.asked = self._accepted(self.items[piece.order], piece, now[piece.order])
        if self.start != self.appt.start or before != [_values(item) for item in self.items]:
            self.changed = True
            self.old_start = self.appt.start if self.start != self.appt.start else None
            changed_elsewhere(self.appt, start=self.start, items=self.items)
        for piece in self.pieces:
            piece.save()
        return self

    def _starts(self) -> list[dt.datetime]:
        """Quando comincia qui ogni servizio: uno dopo l'altro."""
        out, at = [], self.start
        for item in self.items:
            out.append(at)
            at += dt.timedelta(minutes=item.duration_min + item.soak_min)
        return out

    def _note(self, piece: Piece, text: str) -> None:
        if piece.news and text not in self.to_check:   # ciò che si sapeva già è già stato detto
            self.to_check.append(text)

    def _local(self, kind: str, treatwell_id):
        return mapping.local_for(self.conn.salon, kind, treatwell_id, source=self.conn.ref_source)

    def _same(self, kind: str, treatwell_id, local_id) -> bool:
        return getattr(self._local(kind, treatwell_id), "id", None) == local_id

    def _ours(self, item: AppointmentService, piece: Piece, kind: str) -> bool:
        """Con `keep_ours`: chi (o che cosa) c'è qui non è più quello di là, quindi l'abbiamo cambiato noi."""
        if not self.keep_ours:
            return False
        if kind == mapping.STAFF:
            return not self._same(kind, piece.link.remote_staff_id, item.operator_id)
        waiting = item.service.name_it == mapping.PLACEHOLDER_SERVICE_NAME
        return not waiting and not self._same(kind, piece.link.remote_service_id, item.service_id)

    @staticmethod
    def _agree(link: TreatwellAppointment, at: dt.datetime) -> bool:
        asked = link.asked or {}
        return link.remote_start == at or all(asked.get(key) == value for key, value in written(at).items())

    def _accepted(self, item: AppointmentService, piece: Piece, at: dt.datetime) -> dict:
        """Le differenze con Treatwell che vanno bene così (`asked`): il plugin non le corregge."""
        link, before = piece.link, piece.link.asked or {}
        out = written(at) if piece.order in self.agreed and link.remote_start != at else {}
        for key, kind, there, here in (
            ("staff_id", mapping.STAFF, link.remote_staff_id, item.operator_id),
            ("service_id", mapping.SERVICE, link.remote_service_id, item.service_id),
        ):
            if before.get(key) not in (None, there) and self._same(kind, before[key], here):
                out[key] = before[key]
        return out

    # ---- chi, che cosa, per quanto ---------------------------------------------------

    def _staff(self, item: AppointmentService, piece: Piece) -> None:
        if not piece.changed("remote_staff_id"):
            return
        if not self._ours(item, piece, mapping.STAFF):
            staff_id = piece.now["remote_staff_id"]
            operator = self._local(mapping.STAFF, staff_id)
            if operator is None:
                self.unmapped_staff.add(staff_id)
                self._note(piece, f"ora è con {mapping.name_there(self.conn, mapping.STAFF, staff_id)}, che qui non è abbinata")
                return
            item.operator = operator
        piece.take("remote_staff_id")

    def _service(self, item: AppointmentService, piece: Piece) -> None:
        """Il servizio di là, col prezzo della sede. Un segnaposto si sostituisce appena il suo servizio è abbinato."""
        waiting = item.service.name_it == mapping.PLACEHOLDER_SERVICE_NAME
        if not piece.changed("remote_service_id") and not waiting:
            return
        if not self._ours(item, piece, mapping.SERVICE):
            service_id = piece.now["remote_service_id"]
            service = self._local(mapping.SERVICE, service_id)
            if service is None and not waiting:
                self._note(piece, f"ora è «{mapping.name_there(self.conn, mapping.SERVICE, service_id)}», che qui non è abbinato")
                return
            if service is not None and service.id != item.service_id:
                from apps.catalog.services import price_for  # lazy: il listino per sede è del catalogo

                item.service = service
                if not (waiting and item.price):   # un prezzo scritto a mano sul segnaposto resta
                    item.price = price_for(service, self.appt.location)
        piece.take("remote_service_id")

    def _length(self, item: AppointmentService, piece: Piece) -> tuple[int, int]:
        """(lavoro, posa) del servizio, con la durata di là se è cambiata e se la visita la segue.

        La segue se l'hanno cambiata proprio là, se finora la seguiva, o se qui
        c'è quella di listino. Una durata scelta dal salone resta quando là
        cambiano solo l'operatrice o il servizio (vedi `outbound.adopt_treatwell_details`).
        """
        work, soak = item.duration_min, item.soak_min
        minutes, before = piece.now["remote_duration_min"], piece.link.remote_duration_min
        if not minutes or not work or not piece.changed("remote_duration_min"):
            return work, soak
        if self._ours(item, piece, mapping.STAFF) or self._ours(item, piece, mapping.SERVICE):
            return work, soak   # è il tempo di chi (o di ciò) che qui non c'è più
        from apps.catalog.services import duration_for  # lazy: il listino per sede è del catalogo

        resized_there = not piece.changed("remote_staff_id", "remote_service_id")
        listed = work == duration_for(item.service, self.appt.location_id)
        if not (resized_there or listed or before in (work, work + soak)):
            return work, soak
        if before == work and not piece.changed("remote_service_id"):
            return minutes, soak   # là la posa (o l'attesa prima del servizio dopo) non è contata
        if soak >= minutes or piece.changed("remote_service_id"):
            soak = 0   # la posa era dell'altro servizio, o non ci sta più
        return minutes - soak, soak

    # ---- gli orari -------------------------------------------------------------------

    def _times(self, here: list[Piece], was: list[dt.datetime], lengths: list) -> None:
        """L'orario della visita e le durate, da quelli di là."""
        timed = [piece for piece in here if piece.now["remote_start"]]
        if not any(piece.changed(*TIMES) for piece in timed):
            return
        if self.keep_ours and any(piece.order not in self.agreed for piece in timed):
            for piece in timed:
                piece.take(*TIMES)
            return
        moved = {piece.order for piece in timed if piece.changed("remote_start")}
        starts = {p.order: p.now["remote_start"] if p.order in moved else was[p.order] for p in timed}
        begin, lengths, exact = self._in_a_row(starts, lengths)
        if not exact:
            for piece in timed:
                self._note(piece, "là i servizi non sono più uno dopo l'altro")
        if begin is None:
            return
        self.start = begin
        for item, (work, soak) in zip(self.items, lengths):
            item.duration_min, item.soak_min = work, soak
        for piece in timed:
            piece.take(*TIMES)
        self.agreed |= moved

    @staticmethod
    def _in_a_row(starts: dict[int, dt.datetime], lengths: list) -> tuple[dt.datetime | None, list, bool]:
        """(inizio della visita, durate, vero se ogni servizio comincia proprio quando comincia là).

        Il tempo fra un servizio e l'altro è posa di quello prima, come quando se
        ne stacca uno in mezzo (`split_appointment`). Se là si sovrappongono
        (cambiando giorno, Treatwell li mette tutti alla stessa ora) qui vengono
        in fila dal primo: restando all'orario di prima, quello occupato là si
        rivendeva. Inizio None: sono in giorni diversi, o in un altro ordine.
        """
        times = [starts[order] for order in sorted(starts)]
        if times != sorted(times) or day_of(times[0]) != day_of(times[-1]):
            return None, lengths, False
        lengths, first, exact = list(lengths), min(starts), True
        begin = at = times[0] - dt.timedelta(minutes=sum(work + soak for work, soak in lengths[:first]))
        for order in range(len(lengths)):
            if order > first and order in starts:
                work, soak = lengths[order - 1]
                wait = int((starts[order] - at).total_seconds() // 60)
                exact = exact and soak + wait >= 0
                wait = max(wait, -soak)
                lengths[order - 1] = work, soak + wait
                at += dt.timedelta(minutes=wait)
            at += dt.timedelta(minutes=sum(lengths[order]))
        return begin, lengths, exact
