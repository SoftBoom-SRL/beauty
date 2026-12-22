"""Disponibilità: gli orari liberi per una sequenza di servizi, e quelli consigliati.

La ricerca (`get_free_slots`) e la conferma di uno spostamento dall'app
(`slot_assignment`) usano lo stesso piano e la stessa scelta delle operatrici:
l'orario che la cliente vede è quello che la conferma applica.
"""

import datetime as dt
from collections import defaultdict
from typing import NamedTuple

from django.conf import settings
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.services import default_location, open_locations
from common.intervals import merge_intervals

from ..models import Appointment
from .addons import addon_operator, check_addon_targets, check_chain, extension_candidates, is_timeless
from .occupancy import (
    _bookable_service,
    _busy_map,
    _cabin_load,
    _chain_deadline,
    _opening_bands,
    _operators_qs,
    _shift_windows_memo,
    bookable_operator_ids,
    soak_in_cabin,
)
from .timegrid import _is_free, _slot_datetime, day_and_minute


class PlanStep(NamedTuple):
    """Una voce del piano di ricerca (vedi `_slot_plan`).

    `candidates` sono le operatrici fra cui scegliere, `duration_min` e
    `soak_min` il lavoro attivo e la posa della voce; `group` (spostamento di
    una visita) è l'id dell'operatrice non più prenotabile le cui righe passano
    tutte a UNA sola collega, None altrimenti. `addon`: un aggiuntivo, senza
    tempo, che non si cerca libero (vedi `addons`). `extends`: un aggiuntivo
    che allunga, col suo tempo, cercato prima di tutto su chi fa il servizio
    a cui si appoggia (`addons.extension_candidates`). `cabin_id`: la cabina
    della voce nella sede in cui si cerca (`catalog.services.terms_for`), per il
    lavoro più `cabin_soak` (`occupancy.soak_in_cabin`).
    """

    service: object
    candidates: list
    duration_min: int
    soak_min: int
    group: int | None
    addon: bool = False
    extends: bool = False
    cabin_id: int | None = None
    cabin_soak: int = 0


class Companion(NamedTuple):
    """Una visita che si sposta insieme a quella che si cerca (vedi `_companion`).

    `offset`: a quanti minuti dal suo inizio comincia, anche prima; il resto è
    quello con cui `_chain_at` controlla che ci stia, nella sede di lei.
    """

    offset: int
    plan: list
    windows: dict
    bands: list | None
    cabins: object


def _slot_plan(
    salon, items: list[dict], operators, *, moving: bool, keep_service_ids=(), any_operator: bool = False,
    location=None,
):
    """Piano della ricerca: per ogni voce un `PlanStep` (servizio, candidate, attivo, posa, gruppo).

    None se una voce non ha nessuna operatrice possibile: allora non c'è orario.

    `moving` = si cerca dove spostare una visita esistente, e `items` sono le sue
    righe. Solo allora:
    - la riga resta a chi ce l'ha anche se nel frattempo ha perso quel servizio
      fra le competenze: lo spostamento non la riassegna e non la ricontrolla, e
      pretendere l'idoneità di oggi lasciava le clienti senza un solo orario in
      nessun giorno (il titolare toglie «Colore» a una junior e le visite già
      fissate con lei non si spostano più);
    - una riga di un'operatrice non più prenotabile (disattivata, o che lavora
      in un'altra sede) si cerca fra le altre idonee, e TUTTE le righe di
      quell'operatrice formano un gruppo che passa a UNA sola collega: è quello
      che la conferma sa applicare (`move_appointment` riassegna una colonna).
    Per una prenotazione NUOVA l'operatrice indicata e non prenotabile non si
    sostituisce in silenzio: la ricerca proponeva orari di un'altra e la
    conferma rispondeva «Operatrice non idonea» a ogni tentativo (la stilista
    dell'altra sede scelta dall'app).

    Aggiuntivi: per una prenotazione nuova sono i servizi `is_addon`, a durata
    e posa 0, e come alla conferma non possono stare da soli né in testa (422);
    spostando una visita sono le sue voci senza tempo.

    `any_operator` (ricerca del banco): l'operatrice indicata a mano si cerca
    anche se il servizio non è fra le sue competenze, come la conferma
    (`resolution._chain_step`) gliel'assegna.

    `location`: la durata di una voce nuova e la cabina di ogni voce sono quelle
    del listino della sede (`catalog.services.terms_for`), come alla conferma;
    un servizio che lì non si prenota è un 400. Gli aggiuntivi che allungano (`addon_adds_time`) hanno
    il loro tempo e restano in coda al servizio (`extends`).
    """
    from apps.catalog.services import cabin_for, duration_for  # lazy

    operator_by_id = {op.id: op for op in operators}
    keep = set(keep_service_ids or ())
    plan: list[PlanStep] = []
    unavailable = False
    for raw in items:
        service = _bookable_service(salon, raw.get("service_id"), keep_ids=keep, location=location)
        eligible_ids = set(service.operators.values_list("id", flat=True))
        requested = raw.get("operator_id")
        eligible = [op for op in operators if op.id in eligible_ids]
        group = None
        if requested and requested in operator_by_id:
            operator = operator_by_id[requested]
            candidates = [operator] if operator.id in eligible_ids or moving or any_operator else []
        elif requested and moving:
            # L'operatrice della visita non è più in organico (o lavora in
            # un'altra sede): si cerca fra le altre idonee invece di non
            # proporre niente, altrimenti quando un'operatrice lasciava il
            # salone le sue clienti non trovavano più un orario per spostarsi.
            candidates = eligible
            group = requested
        elif requested:
            candidates = []
        else:
            candidates = eligible
            only = raw.get("only_operator_ids")
            if only:
                # Una regola del salone restringe chi può prenderla (le clienti
                # nuove dell'assistente Yourang: `integrations.voice`). Fuori
                # dalle idonee non si allarga: chi la chiede ha già scelto fra loro.
                candidates = [op for op in eligible if op.id in set(only)]
        if not candidates:
            unavailable = True  # nessuna operatrice idonea: mai disponibile
        raw_duration = raw.get("duration_min")
        extends = False
        if raw_duration is not None:
            # Le righe di una visita da spostare: durata e posa scritte, anche
            # 0. Con `durata or listino` lo 0 di un aggiuntivo tornava la sua
            # durata indicativa, e la nail art occupava di nuovo un quarto d'ora.
            duration, soak = int(raw_duration), int(raw.get("soak_min") or 0)
            addon = is_timeless(duration, soak)
        elif service.is_addon and not service.addon_adds_time:
            addon, duration, soak = True, 0, 0
        else:
            addon, duration = False, int(duration_for(service, location))
            extends = service.is_addon  # un aggiuntivo che allunga: col suo tempo
            soak = raw.get("soak_min")
            soak = int(service.soak_min or 0) if soak is None else int(soak)
        plan.append(PlanStep(
            service, candidates, duration, soak, group, addon, extends, cabin_for(service, location),
            soak_in_cabin(service, soak),
        ))
    if not moving:
        # Prima dell'esito «nessun orario»: chi chiede la sola nail art deve
        # sapere perché, non vedere una giornata vuota. Lo stesso per un
        # aggiuntivo sotto un servizio a cui non si applica.
        check_chain(step.addon or step.extends for step in plan)
        check_addon_targets([step.service for step in plan])
    return None if unavailable else plan


def _chain_at(plan, windows, busy, tick: int, bands, cabins=None):
    """Assegnazione della catena che parte al minuto `tick`, o None se non ci sta.

    Ritorna (assignment, segments): `segments` sono (operatrice, inizio, fine)
    con la POSA della voce compresa, per il calcolo dei buchi. Un aggiuntivo
    non ha segmento e non si cerca libero: va a chi fa il servizio a cui si
    appoggia, se lo sa fare, come alla conferma (`addons.addon_operator`).

    `cabins` (`occupancy.CabinLoad`): un servizio con cabina vuole anche la
    cabina libera per il lavoro e la posa, oltre all'operatrice.
    """
    # Le voci sono sequenziali: dove cade ciascuna dipende solo da `tick`.
    positions = []
    cursor = tick
    for step in plan:
        positions.append((cursor, cursor + step.duration_min))
        # il prossimo servizio parte dopo lavoro attivo + posa di questo
        cursor += step.duration_min + step.soak_min

    def free(op, index):
        if plan[index].addon:
            return True  # non occupa tempo: non c'è niente da trovare libero
        start, end = positions[index]
        cabin_id = plan[index].cabin_id
        if cabins is not None and cabin_id and not cabins.free(cabin_id, start, end + plan[index].cabin_soak):
            return False
        # disponibilità automatica: la posa altrui conta come occupata
        # (allow_soak=False), quindi uno slot non viene MAI offerto se
        # cadrebbe nella finestra di posa di un altro appuntamento.
        return _is_free(windows.get(op.id, []), busy.get(op.id, ()), start, end, allow_soak=False)

    by_group: dict = {}
    assignment = []
    segments = []
    parent = None  # chi fa l'ultimo servizio con tempo: l'aggiuntivo si appoggia lì
    for index, step in enumerate(plan):
        if step.group is not None:
            if step.group not in by_group:
                members = [i for i, other in enumerate(plan) if other.group == step.group]
                by_group[step.group] = next(
                    (
                        op
                        for op in step.candidates
                        if all(op in plan[i].candidates and free(op, i) for i in members)
                    ),
                    None,
                )
            chosen = by_group[step.group]
        elif step.addon:
            chosen = addon_operator(step.candidates, parent)
        else:
            candidates = extension_candidates(step.candidates, parent) if step.extends else step.candidates
            chosen = next((op for op in candidates if free(op, index)), None)
        if chosen is None:
            return None
        assignment.append({"service_id": step.service.id, "operator_id": chosen.id})
        if step.addon:
            continue
        start, end = positions[index]
        segments.append((chosen, start, end + step.soak_min))
        parent = chosen

    # La cliente resta in salone anche durante la posa finale: uno slot che la
    # porta oltre la chiusura veniva offerto e poi rifiutato alla conferma.
    chain_windows = [w for op in {s[0] for s in segments} for w in windows.get(op.id, [])]
    deadline = _chain_deadline(bands, tick, chain_windows)
    if deadline is not None and cursor > deadline[0]:
        return None
    return assignment, segments


def _search_context(
    salon, day: dt.date, items: list[dict], location, *, exclude_appointment_id, keep_service_ids,
    any_operator: bool = False, also_exclude=(),
):
    """(piano, finestre di turno, impegni, cabine) per cercare in quel giorno; None se una voce non ha operatrici.

    È lo stesso per la ricerca (`get_free_slots`) e per un orario solo
    (`slot_assignment`): la conferma applica proprio quello che la ricerca ha
    proposto.
    """
    from apps.staff.services import shift_windows  # lazy

    operators = list(_operators_qs(salon, location))
    plan = _slot_plan(
        salon, items, operators,
        moving=exclude_appointment_id is not None, keep_service_ids=keep_service_ids,
        any_operator=any_operator, location=location,
    )
    if plan is None:
        return None
    # Le finestre della sede in cui si cerca: un'operatrice che gira fra le
    # sedi qui ha solo i turni di qui (e quelli senza sede), con gli orari di qui.
    if location is None:
        windows = {op.id: shift_windows(op, day) for op in operators}
    else:
        windows = {op.id: shift_windows(op, day, location) for op in operators}
    busy = _busy_map(salon, day, exclude_appointment_id=exclude_appointment_id, also_exclude=also_exclude)
    cabins = _cabin_load(
        salon, day, exclude_appointment_id=exclude_appointment_id, location=location, also_exclude=also_exclude,
    )
    return plan, windows, busy, cabins


def _companion(appointment, offset: int, day: dt.date, moving_ids) -> Companion:
    """La visita che si sposta insieme, per controllare che ci stia in quel giorno.

    Si cerca con le SUE operatrici, anche una che nel frattempo non si prenota
    più: lo spostamento della permanenza (`stay.move_stay`) non gliele cambia.
    """
    items, keep_service_ids = _visit_plan(appointment)
    operators = {item.operator_id: item.operator for item in appointment.items.select_related("operator")}
    location = appointment.location
    windows_of = _shift_windows_memo(day, location)
    return Companion(
        offset,
        _slot_plan(
            appointment.salon, items, list(operators.values()), moving=True, keep_service_ids=keep_service_ids,
            location=location,
        ),
        {operator_id: windows_of(operator) for operator_id, operator in operators.items()},
        _opening_bands(appointment.salon, day, location),
        _cabin_load(appointment.salon, day, location=location, also_exclude=moving_ids),
    )


def get_free_slots(
    salon,
    date: dt.date,
    items: list[dict],
    location=None,
    *,
    exclude_appointment_id: int | None = None,
    keep_service_ids=(),
    any_operator: bool = False,
    together=(),
) -> list[dict]:
    """Slot liberi per una sequenza di servizi.

    items = [{"service_id": int, "operator_id": int | None,
              "duration_min": int | None, "soak_min": int | None}]
    operator_id None = qualsiasi idonea; con `only_operator_ids` (facoltativo)
    solo quelle idonee fra le indicate. `duration_min`/`soak_min` servono per
    lo spostamento di un appuntamento già preso: valgono le durate scritte sulla
    visita, non quelle del listino di oggi. Cercando col listino aggiornato si
    proponevano orari che la conferma rifiutava — la visita dura ancora quello
    che durava quando è stata prenotata.
    exclude_appointment_id: la ricerca serve a SPOSTARE quell'appuntamento, e
    `items` sono le sue righe: non conta come occupato (altrimenti il suo
    stesso orario non verrebbe mai riproposto) e le operatrici delle righe si
    trattano come in `_slot_plan`.
    keep_service_ids: servizi ammessi anche se disattivati, perché già sulla
    visita o già pagati dalla cliente (`deposits.prepaid_off_list`).
    any_operator: ricerca del banco, vedi `_slot_plan`.
    together: le altre visite che si spostano con quella, [(visita, minuti dal
    suo inizio)] (`stay.moving_together`). Nemmeno loro contano come occupate, e
    un orario vale solo se alla stessa distanza ci stanno tutte: si proponevano
    le 10:00 in cui i piedi delle 11:00 finivano sopra un'altra cliente, e non le
    10:30 occupate solo da loro (09-07 della revisione del 22/12/2026).

    Griglia dall'intervallo fasce orarie del salone (SalonSettings.slot_interval_min,
    default settings.AGENDA_SLOT_STEP_MIN). Un orario t è valido se i servizi
    si concatenano in sequenza da t e per ciascuno esiste un'operatrice idonea
    (in `service.operators`) libera per l'intera finestra: dentro le proprie
    shift_windows, senza sovrapposizioni con appuntamenti attivi né pause.
    I servizi sono sequenziali (mai sovrapposti tra loro), quindi la scelta
    greedy per singolo servizio è completa: non serve backtracking.

    Ritorna [{"start": iso, "assignment": [{"service_id", "operator_id"}]}].
    """
    if not items:
        raise HttpError(400, "Nessun servizio selezionato")

    salon_settings = getattr(salon, "settings", None)
    step = getattr(salon_settings, "slot_interval_min", None) or settings.AGENDA_SLOT_STEP_MIN
    context = _search_context(
        salon, date, items, location,
        exclude_appointment_id=exclude_appointment_id, keep_service_ids=keep_service_ids,
        any_operator=any_operator, also_exclude=[visit.pk for visit, _offset in together],
    )
    if context is None:
        return []
    plan, windows, busy, cabins = context
    moving_ids = [exclude_appointment_id, *(visit.pk for visit, _offset in together)]
    companions = [_companion(visit, offset, date, moving_ids) for visit, offset in together]
    # anche i turni di chi fa le altre visite: i buchi si contano nella loro agenda
    shifts = {op_id: own for c in companions for op_id, own in c.windows.items()} | windows
    min_useful = _min_useful_minutes(salon, step)

    # Le finestre di chi lavora davvero: quelle di chi può fare un aggiuntivo
    # non decidono dove cercare, l'aggiuntivo non prende tempo.
    all_windows = [
        w for entry in plan if not entry.addon for op in entry.candidates for w in windows.get(op.id, [])
    ]
    if not all_windows:
        return []
    grid_start = min(w[0] for w in all_windows)
    grid_end = max(w[1] for w in all_windows)
    first_tick = ((grid_start + step - 1) // step) * step  # allinea alla griglia

    now = timezone.now()
    bands = _opening_bands(salon, date, location)
    slots = []
    for tick in range(first_tick, grid_end, step):
        chain = _chain_at(plan, windows, busy, tick, bands, cabins)
        if chain is None:
            continue
        assignment, segments = chain
        others = [_chain_at(c.plan, c.windows, busy, tick + c.offset, c.bands, c.cabins) for c in companions]
        if any(other is None for other in others):
            continue
        segments = segments + [segment for _who, more in others for segment in more]
        start_dt = _slot_datetime(date, tick)
        if start_dt is None:  # ora inesistente (passaggio all'ora legale)
            continue
        if start_dt < now:  # niente slot nel passato
            continue
        slots.append({
            "start": start_dt.isoformat(),
            "assignment": assignment,
            "recommended": _slot_is_recommended(segments, shifts, busy, min_useful),
        })
    return slots


def slot_assignment(
    salon,
    start: dt.datetime,
    items: list[dict],
    location=None,
    *,
    exclude_appointment_id: int | None = None,
    keep_service_ids=(),
) -> list[dict] | None:
    """L'assegnazione che `get_free_slots` propone per quell'orario, o None.

    Stesso piano e stessa scelta della ricerca, calcolati per un solo orario: è
    ciò che permette alla conferma di applicare esattamente quello che la
    cliente ha visto (lo spostamento di una visita la cui operatrice non c'è
    più). Il passato non si scarta qui: lo rifiuta chi scrive.
    """
    if not items:
        raise HttpError(400, "Nessun servizio selezionato")
    day, minute = day_and_minute(start)
    context = _search_context(
        salon, day, items, location,
        exclude_appointment_id=exclude_appointment_id, keep_service_ids=keep_service_ids,
    )
    if context is None:
        return None
    plan, windows, busy, cabins = context
    chain = _chain_at(plan, windows, busy, minute, _opening_bands(salon, day, location), cabins)
    return chain[0] if chain else None


def _min_useful_minutes(salon, step: int) -> int:
    """Il buco più piccolo ancora vendibile: la durata del servizio attivo più corto.

    Gli aggiuntivi non contano: non si prenotano da soli, quindi la nail art da
    dieci minuti non riempie nessun buco da dieci minuti.
    """
    from django.db.models import Min

    from apps.catalog.models import Service  # lazy

    shortest = (
        Service.objects.filter(salon=salon, active=True, is_addon=False)
        .aggregate(m=Min("duration_min"))["m"]
    )
    return max(int(shortest or 0), step)


def _gap_edges(windows, busy, start: int, end: int) -> tuple[int, int]:
    """Minuti liberi fra [start, end) e il blocco (o bordo turno) più vicino, prima e dopo.

    Conta come blocco anche la POSA (intervalli soft): la disponibilità
    automatica non la vende mai, quindi per chi prenota è tempo occupato. Contata
    come spazio libero, l'orario attaccato alla fine della posa di un'altra
    cliente risultava lasciare un buco e spariva dai consigliati, mentre quello
    che lasciava davvero un quarto d'ora morto veniva consigliato.
    La finestra è quella in cui [start, end) comincia: la posa finale può
    uscire dal turno (l'operatrice non serve), e allora dopo non c'è buco.
    """
    window = next(((ws, we) for ws, we in windows if ws <= start < we), None)
    if window is None:
        return 0, 0
    blocks = [(s, e) for s, e, _hard in busy]
    prev_end = max([window[0]] + [e for s, e in blocks if e <= start])
    next_start = min([window[1]] + [s for s, e in blocks if s >= end])
    return start - prev_end, next_start - end


def _slot_is_recommended(segments, windows, busy, min_useful: int) -> bool:
    """Uno slot è consigliato se non crea buchi invendibili in NESSUNA agenda.

    Un buco è invendibile quando è più corto del servizio più breve a listino:
    nessuna cliente lo prenoterà. Gli orari adiacenti a una prenotazione o al
    bordo del turno (buco = 0), o che lasciano spazio per almeno un altro
    servizio, sono quelli che tengono l'agenda compatta. È il criterio che
    l'app cliente usa in modalità ottimizzata; la dashboard li evidenzia.

    Si guardano i bordi di OGNI operatrice coinvolta, non solo il primo e
    l'ultimo servizio della catena: con una visita divisa fra due operatrici,
    il ritaglio che il primo servizio lasciava nella giornata di chi lo esegue
    non veniva mai contato, e proprio gli orari che spezzettano l'agenda
    finivano fra i consigliati. I segmenti della catena stessa contano come
    occupati, altrimenti l'uno sembrerebbe lasciare un buco dove c'è l'altro.
    Ogni segmento arriva con la SUA posa compresa: la posa di un colore seguita
    dalla piega della stessa operatrice non è un buco (con la posa esclusa
    colore+piega non aveva mai un orario consigliato), e un colore la cui posa
    finisce esattamente quando arriva la cliente dopo non lascia niente.
    """
    if not segments:
        return True

    def wasted(gap):
        return 0 < gap < min_useful

    spans_by_op: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for operator, start, end in segments:
        spans_by_op[operator.id].append((start, end))

    for op_id, spans in spans_by_op.items():
        runs = merge_intervals(spans)
        occupied = list(busy.get(op_id, ())) + [(s, e, True) for s, e in runs]
        op_windows = windows.get(op_id, [])
        for start, end in runs:
            others = [b for b in occupied if not (b[0] == start and b[1] == end and b[2])]
            gap_before, gap_after = _gap_edges(op_windows, others, start, end)
            if wasted(gap_before) or wasted(gap_after):
                return False
    return True


def smart_slots(salon, slots: list[dict]) -> list[dict]:
    """Slot da proporre alle clienti: solo i consigliati se il salone è in modalità
    ottimizzata (SalonSettings.agenda_fill = max_revenue); tutti se nessuno lo è."""
    salon_settings = getattr(salon, "settings", None)
    fill = getattr(salon_settings, "agenda_fill", "max_revenue") or "max_revenue"
    if fill != "max_revenue":
        return slots
    recommended = [s for s in slots if s.get("recommended", True)]
    return recommended or slots


def _visit_plan(appointment) -> tuple[list[dict], list[int]]:
    """Le righe della visita come piano di ricerca, e i servizi da ammettere comunque.

    Lo spostamento parte dalla visita com'è: operatrici, durate e pose sono
    quelle scritte sull'appuntamento, non quelle del listino di oggi. Con le
    durate del listino si proponevano orari che la conferma rifiutava — la
    visita dura ancora quello che durava quando è stata prenotata — e con altre
    operatrici succedeva lo stesso. I servizi già sulla visita restano validi
    anche se nel frattempo sono usciti dal listino.
    """
    parsed = [
        {
            "service_id": item.service_id,
            "operator_id": item.operator_id,
            "duration_min": item.duration_min,
            "soak_min": item.soak_min,
        }
        for item in appointment.items.all().order_by("order", "id")
    ]
    return parsed, [item["service_id"] for item in parsed]


def _client_move_location(salon, appointment):
    """Sede su cui si cerca e si conferma lo spostamento dall'app: quella della visita."""
    return appointment.location or default_location(salon)


def booking_location(salon, location_id=None):
    """La sede su cui un canale delle clienti (web app, assistente) cerca e prenota.

    Senza `location_id` è la predefinita (`default_location`), come prima che
    si potesse scegliere: un salone con una sede sola, o la web app rimasta
    aperta durante l'aggiornamento, non vedono differenze. Ricerca e conferma
    devono ricevere la stessa sede, altrimenti l'app propone orari che poi
    rifiuta con un 409 (09-03). La sede di un altro salone, o una che non
    esiste più, è un 404: prenotare altrove in silenzio sarebbe peggio.
    """
    if location_id is None:
        return default_location(salon)
    location = open_locations(salon).filter(pk=location_id).first()
    if location is None:
        raise HttpError(404, "Sede non trovata")
    # Solo le sedi che l'app propone (`online_locations`): la predefinita e
    # quelle rese prenotabili online dal titolare. Una sede che il titolare non
    # ha aperto alle clienti non riceve visite dall'app.
    if not location.bookable_online and location != default_location(salon):
        raise HttpError(400, "Questa sede non si prenota online: contatta il salone")
    return location


def _unbookable_operator_ids(salon, parsed: list[dict], location) -> list[int]:
    """Operatrici delle righe che su quella sede non si prenotano più, in ordine di catena."""
    bookable = bookable_operator_ids(salon, location)
    missing: list[int] = []
    for item in parsed:
        op_id = item["operator_id"]
        if op_id not in bookable and op_id not in missing:
            missing.append(op_id)
    return missing


# La ricerca riassegna le righe di un'operatrice non più prenotabile a una
# collega, e la conferma sa riassegnare UNA colonna per spostamento: con due
# operatrici uscite nella stessa visita l'app non può spostarla da sola.
CLIENT_MOVE_NEEDS_SALON_MESSAGE = "Per spostare questa visita contatta il salone"


def _client_move_reassignment(salon, appointment, start):
    """(operatrice, colonna di partenza) da passare allo spostamento dall'app.

    Se tutte le operatrici della visita si prenotano ancora, nessuna: lo
    spostamento le tiene. Se una non si prenota più (disattivata, o di un'altra
    sede), la ricerca ha proposto per quell'orario una collega al suo posto, e
    la conferma deve applicare esattamente quella: prima teneva l'operatrice
    uscita e validava sui SUOI turni — 409 «orario appena preso» a ripetizione
    sugli orari della collega, o la visita spostata ma ancora a chi non lavora
    più lì, senza nessuno che l'avesse in colonna.
    """
    if appointment.status not in Appointment.OPEN_STATUSES or start < timezone.now():
        # visita chiusa o annullata, orario passato: li rifiuta lo spostamento
        # stesso, con il suo 400
        return None, None
    parsed, keep_service_ids = _visit_plan(appointment)
    location = _client_move_location(salon, appointment)
    missing = _unbookable_operator_ids(salon, parsed, location)
    if not missing:
        return None, None
    if len(missing) > 1:
        raise HttpError(400, CLIENT_MOVE_NEEDS_SALON_MESSAGE)
    assignment = slot_assignment(
        salon, start, parsed, location,
        exclude_appointment_id=appointment.id, keep_service_ids=keep_service_ids,
    )
    if assignment is None:
        raise HttpError(409, "Orario non più disponibile")
    replacement_id = next(
        chosen["operator_id"]
        for item, chosen in zip(parsed, assignment)
        if item["operator_id"] == missing[0]
    )
    from apps.staff.models import Operator  # lazy

    by_id = Operator.objects.in_bulk([replacement_id, missing[0]])
    return by_id[replacement_id], by_id[missing[0]]
