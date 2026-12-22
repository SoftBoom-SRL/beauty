"""Chi è occupato e quando: impegni per operatrice, chi si prenota, apertura del centro.

Le finestre lavorabili arrivano da `staff.services.shift_windows(operator, date)`
-> list[tuple[int, int]] (minuti), già al netto di pause pranzo e assenze; le
fasce di apertura da `staff.services.opening_windows(salon, date)`. Con la sede
della visita (o della ricerca) entrambe sono quelle di quella sede: i turni
legati a un'altra sede non contano, e valgono gli orari della sede.
"""

import datetime as dt
from collections import defaultdict

from django.db.models import Q
from ninja.errors import HttpError

from common.days import in_days
from common.intervals import merge_intervals

from ..models import Appointment, Pause
from .timegrid import _is_free, day_and_minute


def _busy_map(
    salon,
    day: dt.date,
    exclude_appointment_id: int | None = None,
    ignore_client_id: int | None = None,
    also_exclude=(),
) -> dict:
    """Intervalli occupati per operatrice: {op_id: [(start_min, end_min, hard), ...]}.

    Due livelli per ogni AppointmentService concatenato da `start`:
    - ATTIVO  (offset .. offset+duration_min)          -> hard=True  (blocca sempre)
    - POSA    (fine attivo .. +soak_min), se soak_min>0 -> hard=False (soft)
    Le pause manuali sono sempre hard. Considera solo gli appuntamenti attivi
    (status non cancelled/no_show). Un aggiuntivo (voce senza tempo, vedi
    `addons`) non occupa niente: messo qui come intervallo vuoto, renderebbe
    occupato ogni slot che contiene il suo istante.

    `ignore_client_id`: gli appuntamenti di QUELLA cliente non occupano niente.
    Serve ai gesti dello staff, dove due trattamenti sulla stessa persona nella
    stessa seduta (nail art mentre asciuga la manicure) sono una cosa normale e
    non un conflitto da forzare. Non si passa mai dall'app cliente: là due
    prenotazioni sovrapposte sarebbero un errore, non una scelta.

    `also_exclude`: gli id delle altre visite che si spostano insieme
    (`availability.get_free_slots`, `together`).

    Si legge anche il giorno PRECEDENTE: un appuntamento serale lungo (o con
    posa) può finire dopo mezzanotte, e la coda occupa l'operatrice in questo
    giorno. Gli offset del giorno prima sono negativi rispetto a oggi, quindi
    restano solo gli intervalli che finiscono dopo le 00:00. Vale anche per le
    pause, che possono durare fino a dodici ore: una pausa dalle 23:00 lasciava
    libera tutta la mattina dopo.
    """
    busy: dict[int, list[tuple[int, int, bool]]] = defaultdict(list)

    previous = day - dt.timedelta(days=1)
    appointments = (
        # una visita incassata tolta dall'agenda non occupa più lo slot
        Appointment.objects.filter(
            in_days("start", previous, day), salon=salon, removed_from_agenda_at__isnull=True
        )
        .exclude(status__in=Appointment.INACTIVE_STATUSES)
        .prefetch_related("items")
    )
    if exclude_appointment_id:
        appointments = appointments.exclude(id=exclude_appointment_id)
    if also_exclude:
        appointments = appointments.exclude(id__in=also_exclude)
    if ignore_client_id:
        appointments = appointments.exclude(client_id=ignore_client_id)
    for appointment in appointments:
        start_day, offset = day_and_minute(appointment.start)
        if start_day != day:
            offset -= 1440  # iniziato ieri: oggi conta solo la coda dopo mezzanotte
        for item in appointment.items.all():  # già ordinati per (order, id)
            active_end = offset + item.duration_min
            if item.duration_min and active_end > 0:
                busy[item.operator_id].append((offset, active_end, True))
            if item.soak_min and active_end + item.soak_min > 0:
                busy[item.operator_id].append(
                    (active_end, active_end + item.soak_min, False)
                )
            offset = active_end + item.soak_min

    for pause in Pause.objects.filter(in_days("start", previous, day), salon=salon):
        start_day, start = day_and_minute(pause.start)
        if start_day != day:
            start -= 1440  # iniziata ieri: oggi conta solo la coda dopo mezzanotte
        end = start + pause.duration_min
        if end > 0:
            busy[pause.operator_id].append((start, end, True))

    return busy


def place_taken(appointment: Appointment) -> bool:
    """Vero se all'ora della visita una sua operatrice lavora già su un'altra cliente (o è in pausa).

    Per le visite che tornano nell'agenda dopo che il loro posto si era liberato.
    Turni e orari non contano: quelli non li ha cambiati nessuno.
    """
    day, cursor = day_and_minute(appointment.start)
    busy = _busy_map(
        appointment.salon, day, exclude_appointment_id=appointment.id, ignore_client_id=appointment.client_id
    )
    for item in appointment.items.all():
        end = cursor + item.duration_min
        if item.duration_min and not _is_free([(cursor, end)], busy.get(item.operator_id, ()), cursor, end, allow_soak=True):
            return True
        cursor = end + item.soak_min
    return False


def busy_elsewhere(salon, first_day: dt.date, last_day: dt.date, location_ids, operator_ids) -> dict:
    """Gli impegni delle operatrici nelle sedi che una vista non mostra.

    {(giorno, operatrice): [(inizio, fine, sede), ...]} in ordine d'inizio, in
    minuti da mezzanotte. `location_ids`: le sedi della vista (None = tutte, e
    allora altrove non c'è niente).

    Giulia gira fra Centro e Mare e alle 10:00 ha una cliente al Centro.
    Nell'agenda di Mare quella visita non si vede, e la colonna di Giulia alle
    10:00 era bianca: trascinandoci un'altra cliente il server diceva di no, la
    dashboard la rimandava forzata (come per ogni sovrapposizione che chi è al
    banco vede da sé) e Giulia restava con due clienti alla stessa ora in due
    sedi (09-02 della revisione del 22/12/2026).

    Solo quando e dove, mai chi: la visita resta di quella sede. I servizi uno
    dopo l'altro sono un impegno solo, posa compresa: durante la posa si prende
    un'altra cliente lì, non si cambia sede. Come in `_busy_map` si legge anche
    il giorno prima, per la coda dopo mezzanotte.
    """
    if location_ids is None or not operator_ids:
        return {}
    one_day = dt.timedelta(days=1)
    appointments = (
        Appointment.objects.filter(
            in_days("start", first_day - one_day, last_day),
            salon=salon,
            location__isnull=False,
            removed_from_agenda_at__isnull=True,
            items__operator_id__in=list(operator_ids),
        )
        .exclude(location_id__in=list(location_ids))
        .exclude(status__in=Appointment.INACTIVE_STATUSES)
        .select_related("location")
        .prefetch_related("items")
        .distinct()
    )
    places = {}
    spans: dict[tuple, list[tuple[int, int]]] = defaultdict(list)
    for appointment in appointments:
        places[appointment.location_id] = appointment.location
        day, offset = day_and_minute(appointment.start)
        for item in appointment.items.all():
            end = offset + item.duration_min + item.soak_min
            for on, start_min, end_min in (
                (day, offset, min(end, 1440)),
                (day + one_day, max(offset - 1440, 0), end - 1440),
            ):
                if start_min < end_min and first_day <= on <= last_day and item.operator_id in operator_ids:
                    spans[on, item.operator_id, appointment.location_id].append((start_min, end_min))
            offset = end
    busy = defaultdict(list)
    for (on, operator_id, location_id), intervals in spans.items():
        busy[on, operator_id] += [
            (start_min, end_min, places[location_id]) for start_min, end_min in merge_intervals(intervals)
        ]
    return {key: sorted(found, key=lambda span: span[:2]) for key, found in busy.items()}


class CabinLoad:
    """Quante visite occupano ogni cabina e quando: {cabina: intervalli} + capienza.

    Una cabina da `quantity` postazioni è libera in [start, end) finché, in ogni
    istante, le visite sovrapposte sono meno della capienza. Senza cabine nel
    salone (il caso di sempre) è vuota e dice sempre «libera»; lo stesso per una
    cabina di un'altra sede, che lì non c'è (vedi `_cabin_load`).
    """

    def __init__(self, quantity: dict[int, int], spans: dict[int, list[tuple[int, int]]]):
        self.quantity = quantity
        self.spans = spans

    def free(self, cabin_id: int | None, start: int, end: int) -> bool:
        capacity = self.quantity.get(cabin_id)
        if capacity is None:  # nessuna cabina, o cabina spenta: nessun vincolo
            return True
        overlapping = [(s, e) for s, e in self.spans.get(cabin_id, ()) if s < end and e > start]
        # il punto più carico dell'intervallo è sempre l'inizio di una delle visite
        # sovrapposte (o `start`): basta contare lì
        points = {start, *(s for s, _e in overlapping if s > start)}
        return all(
            sum(1 for s, e in overlapping if s <= point < e) < capacity for point in points
        )


def _cabin_load(
    salon,
    day: dt.date,
    exclude_appointment_id: int | None = None,
    ignore_client_id: int | None = None,
    location=None,
    also_exclude=(),
) -> CabinLoad:
    """Le cabine del salone e le visite che le occupano in quel giorno.

    Una voce con cabina occupa la cabina per attivo + posa: la cliente resta lì
    anche mentre l'operatrice è libera (non nell'attesa in più, vedi
    `soak_in_cabin`). Si legge anche il giorno prima, come per
    le operatrici (`_busy_map`, da cui viene anche `also_exclude`).
    `ignore_client_id`: i gesti dello staff ammettono due trattamenti della
    stessa cliente nella stessa cabina.

    Cabine per sede (`Cabin.location`): una cabina senza sede vale ovunque e
    la occupa ogni visita, come sempre. Una cabina con sede vincola solo le
    prenotazioni in quella sede (`location`) e la occupano solo le visite di
    quella sede: con una «Cabina laser» a Milano e una a Monza, la visita di
    Milano rendeva occupato anche il laser di Monza. Una visita (o una ricerca)
    senza sede conta per la sede predefinita, quella su cui prenota l'app.

    Quale cabina occupa la voce di una visita lo dice il listino della sede
    della visita (`catalog.services.terms_for`): la cabina scelta per quella
    sede nei «Prezzi per sede», altrimenti quella del servizio (senza sede,
    quella del servizio, come il prezzo). Con una «Cabina laser» per sede un
    solo servizio «Laser» le vincola tutte e due; prima puntava a una sola, e
    nell'altra sede due laser alla stessa ora passavano.
    """
    from apps.catalog.models import Cabin  # lazy
    from apps.catalog.services import cabin_for  # lazy

    cabins = list(
        Cabin.objects.filter(salon=salon, active=True).values_list("id", "quantity", "location_id")
    )
    home = None
    if any(cabin_location for _id, _qty, cabin_location in cabins):
        # solo se qualche cabina ha una sede: il salone di sempre non paga la query
        from apps.core.services import default_location  # lazy

        fallback = default_location(salon)
        home = fallback.id if fallback is not None else None
    here = getattr(location, "pk", location) or home
    # le cabine che ci sono dove si prenota: quelle di tutte le sedi e quelle di qui
    quantity = {
        cabin_id: qty for cabin_id, qty, cabin_location in cabins if cabin_location in (None, here)
    }
    cabin_location_of = {cabin_id: cabin_location for cabin_id, _qty, cabin_location in cabins}
    if not quantity:
        return CabinLoad({}, {})
    spans: dict[int, list[tuple[int, int]]] = defaultdict(list)
    previous = day - dt.timedelta(days=1)
    appointments = (
        Appointment.objects.filter(
            in_days("start", previous, day), salon=salon, removed_from_agenda_at__isnull=True
        )
        .exclude(status__in=Appointment.INACTIVE_STATUSES)
        # il listino per sede dei servizi, per la cabina di ogni voce (una query)
        .prefetch_related("items__service__location_overrides")
    )
    if exclude_appointment_id:
        appointments = appointments.exclude(id=exclude_appointment_id)
    if also_exclude:
        appointments = appointments.exclude(id__in=also_exclude)
    if ignore_client_id:
        appointments = appointments.exclude(client_id=ignore_client_id)
    for appointment in appointments:
        start_day, offset = day_and_minute(appointment.start)
        if start_day != day:
            offset -= 1440
        visit_location = appointment.location_id or home
        for item in appointment.items.all():
            taken = item.duration_min + soak_in_cabin(item.service, item.soak_min)
            cabin_id = cabin_for(item.service, appointment.location_id)
            counts = cabin_id in quantity and cabin_location_of[cabin_id] in (None, visit_location)
            if counts and taken and offset + taken > 0:
                spans[cabin_id].append((offset, offset + taken))
            offset += item.duration_min + item.soak_min
    return CabinLoad(quantity, spans)


def soak_in_cabin(service, soak_min: int) -> int:
    """Quanto dell'attesa dopo il lavoro la cliente passa in cabina: la posa del listino, non di più.

    Il resto è il buco fra un servizio e il successivo, quello che la dashboard
    mostra in ambra (`gapNotes`): staccata la manicure fra il laser e il colore,
    il suo tempo diventa attesa dopo il laser, e la cabina risultava presa per
    un'ora mentre era vuota (01-08 della revisione del 22/12/2026).
    """
    return min(soak_min or 0, service.soak_min or 0)


def cabins_free(salon, spans: dict, **load) -> bool:
    """Le cabine hanno posto negli intervalli dati? spans = {cabina: [(inizio, fine), …]}.

    `load`: la visita e la cliente da non contare e la sede, come in `_cabin_load`.
    """
    for cabin_id, intervals in spans.items():
        for start, end in intervals:
            day, first = day_and_minute(start)
            last = first + int((end - start).total_seconds() // 60)
            if not _cabin_load(salon, day, **load).free(cabin_id, first, last):
                return False
    return True


def cabins_at(steps, location) -> list[tuple]:
    """Per ogni voce (servizio, attivo, posa) di una visita: (cabina, minuti che ci resta dopo il lavoro).

    Per i controlli su una visita già fatta (spostamento, stacco): la cabina è
    quella che il servizio occupa oggi nella sede della visita, come in
    prenotazione (`catalog.services.terms_for`); None = nessuna.
    """
    from apps.catalog.services import cabin_for  # lazy

    return [(cabin_for(service, location), soak_in_cabin(service, soak)) for service, _active, soak in steps]


def cabin_spans(start: dt.datetime, steps, location) -> dict:
    """Quando la visita occupa le cabine: {cabina: [(inizio, fine), …]}. `steps` come in `cabins_at`."""
    spans: dict = defaultdict(list)
    cursor = start
    for (_service, active, soak), (cabin_id, stay) in zip(steps, cabins_at(steps, location)):
        if cabin_id and active + stay:
            spans[cabin_id].append((cursor, cursor + dt.timedelta(minutes=active + stay)))
        cursor += dt.timedelta(minutes=active + soak)
    return {cabin_id: merge_intervals(intervals) for cabin_id, intervals in spans.items()}


def _busy_maps(
    salon,
    day: dt.date,
    *,
    exclude_appointment_id: int | None = None,
    ignore_client_id: int | None = None,
) -> tuple[dict, dict]:
    """Le due mappe degli impegni della conferma: (tutti, senza la stessa cliente).

    Senza `ignore_client_id` la seconda È la prima, lo stesso oggetto:
    `resolution._pick_operator` lo riconosce e non riprova la stessa mappa.
    """
    busy = _busy_map(salon, day, exclude_appointment_id=exclude_appointment_id)
    same_client_busy = (
        _busy_map(
            salon, day,
            exclude_appointment_id=exclude_appointment_id,
            ignore_client_id=ignore_client_id,
        )
        if ignore_client_id
        else busy
    )
    return busy, same_client_busy


def _shift_windows_memo(day: dt.date, location=None):
    """`windows_of(operatrice)`: le sue finestre di turno del giorno, lette una volta sola.

    `shift_windows` si importa a ogni chiamata, come ovunque: i test la
    sostituiscono in `apps.staff.services`. `location`: la sede della visita,
    dove valgono solo i turni di lì (e quelli senza sede).
    """
    from apps.staff.services import shift_windows  # lazy

    cache: dict[int, list] = {}

    def windows_of(operator):
        if operator.id not in cache:
            cache[operator.id] = (
                shift_windows(operator, day) if location is None else shift_windows(operator, day, location)
            )
        return cache[operator.id]

    return windows_of


def _operators_qs(salon, location=None):
    from apps.staff.models import Operator  # lazy

    qs = (
        Operator.objects.filter(salon=salon, active=True)
        .select_related("salon__settings")
        .prefetch_related("shifts", "absences", "shift_overrides")
    )
    if location is not None:
        # Operatrici della sede richiesta + quelle senza sede assegnata.
        qs = qs.filter(Q(location__isnull=True) | Q(location=location))
    return qs.order_by("order", "id")


def bookable_operator_ids(salon, location=None) -> set[int]:
    """Id delle operatrici prenotabili su quella sede: attive, della sede o senza sede.

    È lo stesso insieme su cui cercano disponibilità e conferma: una riga di
    un'operatrice fuori da qui (disattivata, o che lavora in un'altra sede) va
    riassegnata per spostare la visita.
    """
    return set(_operators_qs(salon, location).values_list("id", flat=True))


def ensure_works_at(operator, location) -> None:
    """409 (che lo staff può forzare) se chi riceve la visita lavora in un'altra sede.

    In prenotazione e in modifica non la si trova nemmeno (`_operators_qs`), ma
    spostando o staccando si poteva dare a Marta, di Mare, una visita del
    Centro senza che niente lo dicesse: la visita restava al Centro, e nell'agenda
    di Mare Marta risultava libera a quell'ora (01-10 della revisione del
    22/12/2026). Vale solo per chi la riceve adesso: chi ce l'ha già la tiene. Una
    visita senza sede può andare a chiunque, come in prenotazione.
    """
    if location is not None and operator.location_id not in (None, location.id):
        raise HttpError(409, f"{operator.first_name} lavora in un'altra sede: {operator.location.name}")


UNAVAILABLE_AT_LOCATION_MESSAGE = "Servizio non disponibile in questa sede"


def _bookable_service(salon, service_id, *, keep_ids=(), location=None):
    """Servizio del salone, attivo. 404 se non esiste o è stato disattivato.

    `keep_ids` elenca i servizi già presenti su una visita esistente: quelli
    restano validi anche se il listino li ha ritirati, altrimenti spostare un
    appuntamento diventerebbe impossibile il giorno in cui si toglie un servizio.
    Quando prenota lo staff ci sono anche quelli che la cliente ha già pagato
    (`deposits.prepaid_off_list`).

    Con una sede (`location`) il servizio porta con sé il listino di quella sede
    (`catalog.services.terms_for` lo legge senza altre query), e se lì non si
    prenota è un 400 — salvo, come sopra, per i servizi già sulla visita. Senza
    sede il listino del salone, come sempre.
    """
    from apps.catalog.models import Service  # lazy
    from apps.catalog.services import available_at, overrides_for_location  # lazy

    services = Service.objects.filter(id=service_id, salon=salon)
    if location is not None:
        services = services.prefetch_related(overrides_for_location(location))
    service = services.first()
    if service is None:
        raise HttpError(404, "Servizio non trovato")
    keep = set(keep_ids or ())
    if not service.active and service.id not in keep:
        raise HttpError(404, "Servizio non più disponibile")
    if location is not None and service.id not in keep and not available_at(service, location):
        raise HttpError(400, UNAVAILABLE_AT_LOCATION_MESSAGE)
    return service


def _opening_bands(salon, day: dt.date, location=None):
    """Fasce di apertura del giorno, fuse quando si toccano; None se non configurate.

    Due righe contigue (9–13 e 13–19) sono un'apertura sola: la cliente che
    comincia alle 12:30 non esce alle 13. `location`: gli orari di quella sede
    (i suoi, o quelli del salone).
    """
    from apps.staff.services import opening_windows  # lazy

    bounds = opening_windows(salon, day) if location is None else opening_windows(salon, day, location)
    if bounds is None:
        return None
    return merge_intervals(bounds)


def _chain_deadline(bands, start_min: int | None, windows) -> tuple[int, str] | None:
    """Minuto entro cui la catena (posa compresa) deve finire, col messaggio del 409.

    - orari configurati: la fine della FASCIA in cui la catena comincia. Con
      orari spezzati (9–13 e 15–19) un colore delle 12:30 con un'ora di posa si
      prenotava, e la cliente restava col colore in testa a serranda abbassata
      fino alle 14. Senza `start_min` (o fuori da ogni fascia) vale l'ultima
      chiusura della giornata, come prima;
    - orari non configurati: decide il turno, e la posa non va oltre la fine
      dell'ultima finestra delle operatrici della catena (`windows`): prima
      finiva a turno chiuso, senza nessuno che la togliesse;
    - giorno di chiusura, o nessuna finestra nota: nessun limite (decide il
      turno, che quel giorno non c'è).
    """
    if bands is None:
        ends = [end for _start, end in windows or ()]
        if not ends:
            return None
        return max(ends), "Il servizio finirebbe dopo la fine del turno"
    if not bands:
        return None
    message = "Il servizio finirebbe dopo la chiusura del centro"
    if start_min is not None:
        band = next((b for b in bands if b[0] <= start_min < b[1]), None)
        if band is not None:
            return band[1], message
    return max(close for _open, close in bands), message


def _ensure_within_opening(
    salon,
    day: dt.date,
    end_min: int,
    *,
    force: bool,
    start_min: int | None = None,
    windows=None,
    location=None,
) -> None:
    """La catena, POSA COMPRESA, deve finire entro la chiusura del centro.

    La libertà dell'operatrice si verifica sulla sola finestra attiva, perché
    durante la posa è libera di lavorare su un'altra cliente. La CLIENTE però
    resta in salone: senza questo controllo si poteva prenotare un colore la cui
    posa finiva mezz'ora dopo la serranda abbassata. Lo staff può forzare.

    `start_min` (inizio della catena) e `windows` (finestre delle sue
    operatrici) stringono il limite come in `_chain_deadline`: la fascia in cui
    si comincia, o il turno se il salone non ha orari. Chi non li passa ottiene
    il controllo di prima, sull'ultima chiusura della giornata. `location`: la
    chiusura è quella della sede della visita.
    """
    if force:
        return
    deadline = _chain_deadline(_opening_bands(salon, day, location), start_min, windows)
    if deadline is not None and end_min > deadline[0]:
        raise HttpError(409, deadline[1])
