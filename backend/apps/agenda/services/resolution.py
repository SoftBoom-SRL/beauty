"""Conferma di una prenotazione o di una modifica: chi fa cosa, e se ci sta.

A differenza della ricerca qui si decide per UN orario, e si rifiuta dicendo
perché: idoneità prima della libertà (404 servizio, 400 operatrice non idonea,
poi 409 orario occupato o fuori apertura), perché il banco riprova forzando
solo i 409.
"""

import datetime as dt
from typing import NamedTuple

from ninja.errors import HttpError

from ..models import Appointment
from .addons import addon_operator, check_addon_targets, check_chain, extension_candidates, is_timeless
from .occupancy import (
    _bookable_service,
    _busy_map,
    _busy_maps,
    _cabin_load,
    _ensure_within_opening,
    _operators_qs,
    _shift_windows_memo,
    soak_in_cabin,
)
from .timegrid import _is_free, _overlaps, day_and_minute


NO_ELIGIBLE_OPERATOR_MESSAGE = "Nessuna operatrice abilitata al servizio selezionato"


class ChainStep(NamedTuple):
    """Una voce della catena da assegnare (vedi `_assign_chain`).

    `requested` è l'operatrice indicata, None = la prima libera fra `eligible`;
    la voce impegna `duration_min` di lavoro attivo, poi `soak_min` di posa prima
    della voce successiva. `addon`: un aggiuntivo, senza tempo (vedi `addons`).
    `extends`: un aggiuntivo che allunga, col suo tempo, che senza operatrice
    indicata va a chi fa il servizio a cui si appoggia
    (`addons.extension_candidates`). `cabin_id`: la cabina che la voce occupa
    nella sede della visita (`catalog.services.terms_for`), per il lavoro più
    `cabin_soak` (`occupancy.soak_in_cabin`).
    """

    requested: object
    eligible: list
    duration_min: int
    soak_min: int
    addon: bool = False
    cabin_id: int | None = None
    extends: bool = False
    cabin_soak: int = 0


class ResolvedItem(NamedTuple):
    """Una voce confermata: il servizio, chi lo fa e ciò che si scrive sulla sua riga.

    Per una prenotazione nuova durata, posa e prezzo sono quelli del listino; in
    modifica le righe già sulla visita tengono quelli concordati con la cliente
    (vedi `resolve_items_edit`).
    """

    service: object
    operator: object
    duration_min: int
    soak_min: int
    price: object
    # L'operatrice l'ha scelta chi prenota (True) o il sistema (False); None =
    # non si sa (vedi AppointmentService.operator_requested). In fondo e con un
    # default: chi costruisce la voce per posizione non deve cambiare.
    requested: bool | None = None


def requested_flags(items: list[dict], addon_flags, *, infer: bool = True) -> list:
    """Per ogni voce della richiesta: l'operatrice l'ha scelta chi prenota?

    Sì se la voce porta un `operator_id`, no se è «prima disponibile». Chi
    costruisce le voci per conto del sistema lo dice con `operator_requested`
    nella voce: False per l'assistente vocale, che prenota con le operatrici
    trovate dalla ricerca; None per l'import da un altro gestionale, che non
    lo sa. Un aggiuntivo senza operatrice va a chi fa il servizio a cui si
    appoggia: prende il segno di quello, perché è la stessa scelta. Vale
    anche per l'aggiuntivo che allunga (`addon_adds_time`): chi chiama lo
    passa fra gli aggiuntivi in `addon_flags`.

    `infer=False` (la dashboard): senza `operator_requested` nella voce il segno
    resta None. La reception clicca la colonna dell'operatrice libera anche per
    una prenotazione al telefono, quindi `operator_id` non dice che la cliente
    l'abbia chiesta: dedurlo metteva «Richiesta» su quasi ogni visita nuova.
    """
    flags = []
    parent, has_parent = None, False
    for raw, addon in zip(items, addon_flags):
        if "operator_requested" in raw:
            given = raw["operator_requested"]
            flag = None if given is None else bool(given)
        elif addon and not raw.get("operator_id") and has_parent:
            flag = parent
        elif not infer:
            flag = None
        else:
            flag = bool(raw.get("operator_id"))
        flags.append(flag)
        if not addon:
            parent, has_parent = flag, True
    return flags


def _pick_operator(
    requested,
    eligible,
    windows_of,
    busy,
    same_client_busy,
    start: int,
    end: int,
    *,
    force: bool,
    allow_soak: bool,
):
    """Chi fa la voce [start, end): la regola unica di creazione e modifica.

    - operatrice indicata: lei, se libera (o forzando). Lì la stessa cliente non
      occupa (`same_client_busy`) e, se `allow_soak`, si entra nella posa altrui:
      è una scelta dello staff;
    - «prima disponibile»: la prima idonea libera con la mappa COMPLETA, come la
      ricerca. Con `ignore_client_id` la mappa senza la stessa cliente
      rendeva «libera» l'operatrice già impegnata con lei, e la visita nasceva
      sovrapposta su Giulia mentre la bozza diceva «farà Marta». La stessa
      cliente si ignora solo in seconda battuta; e forzando, solo se nessuna è
      libera si ripiega sulla prima idonea: prima si andava sempre sulla prima
      in ordine, occupata o no, con la collega libera accanto.
    None = nessuna libera (409 per il chiamante).
    """
    if requested is not None:
        if force or _is_free(
            windows_of(requested), same_client_busy.get(requested.id, ()), start, end,
            allow_soak=allow_soak,
        ):
            return requested
        return None
    maps = [busy] if same_client_busy is busy else [busy, same_client_busy]
    for current in maps:
        chosen = next(
            (
                op
                for op in eligible
                if _is_free(windows_of(op), current.get(op.id, ()), start, end, allow_soak=False)
            ),
            None,
        )
        if chosen is not None:
            return chosen
    return eligible[0] if force and eligible else None


def _chain_step(
    service, requested, operators, operator_by_id, duration_min: int, soak_min: int, *,
    previous=None, addon: bool = False, any_operator: bool = False, extends: bool = False,
    cabin_id: int | None = None,
) -> ChainStep:
    """La voce di `service` con l'operatrice indicata (`requested`) o le idonee; 400 se non si può.

    `previous` (modifica) è la riga già sulla visita: chi ce l'ha la tiene
    anche se nel frattempo non è più prenotabile o non ha più quel servizio fra
    le competenze. Il controllo vale per chi riceve una voce nuova o cambia mano.
    Anche un aggiuntivo (`addon`) lo deve saper fare chi lo riceve: non occupa
    tempo, ma resta un lavoro.

    `any_operator` (gesti dello staff): l'operatrice scelta A MANO può ricevere
    anche un servizio che di solito non fa — il salone a volte affida una
    cliente a chi non ha quel servizio fra le competenze (Beauty Boutique,
    10/2026). L'assegnazione automatica resta sempre fra le abilitate, e l'app
    cliente non lo passa mai.
    """
    eligible_ids = set(service.operators.values_list("id", flat=True))
    cabin_soak = soak_in_cabin(service, soak_min)
    if requested:
        operator = operator_by_id.get(requested)
        if previous is not None and requested == previous.operator_id:
            # Chi ha già la riga la tiene, anche fuori organico o senza più
            # quel servizio: non è una nuova assegnazione.
            operator = operator or previous.operator
        elif operator is None or (operator.id not in eligible_ids and not any_operator):
            raise HttpError(400, "Operatrice non idonea per il servizio selezionato")
        return ChainStep(operator, [], duration_min, soak_min, addon, cabin_id, extends, cabin_soak)
    eligible = [op for op in operators if op.id in eligible_ids]
    if not eligible:
        raise HttpError(400, NO_ELIGIBLE_OPERATOR_MESSAGE)
    return ChainStep(None, eligible, duration_min, soak_min, addon, cabin_id, extends, cabin_soak)


def _assign_chain(
    salon,
    day: dt.date,
    first_min: int,
    steps: list[ChainStep],
    *,
    exclude_appointment_id: int | None,
    ignore_client_id: int | None,
    force: bool,
    allow_soak: bool,
    location=None,
) -> list:
    """Chi fa ogni voce della catena che parte al minuto `first_min`: le operatrici, in ordine.

    La parte comune di creazione e modifica. Per ogni voce `_pick_operator`
    sceglie sulla sola finestra ATTIVA; la catena avanza di attivo + posa. 409
    «Orario non più disponibile» se una voce non trova nessuna libera; senza
    `force`, anche se la catena (posa compresa) finisce oltre l'apertura del
    centro (`_ensure_within_opening`). Va chiamata a voci già validate: i 404 e
    i 400 dell'idoneità vengono prima di ogni 409, perché il banco riprova
    forzando solo quelli.

    Un aggiuntivo (`step.addon`) non occupa tempo: nessuna verifica di libertà
    e la catena non avanza. Senza operatrice indicata lo fa chi fa il servizio
    a cui si appoggia, se lo sa fare (`addons.addon_operator`): la nail art
    durante la manicure di Giulia la fa Giulia, senza cercare una collega
    libera a quell'ora. Un aggiuntivo che allunga (`step.extends`) ha il suo
    tempo e si cerca libero come un servizio, ma senza operatrice indicata
    solo fra `addons.extension_candidates`: chi fa il servizio a cui si
    appoggia, se lo sa fare.

    `location`: la sede della visita, per le cabine (`occupancy._cabin_load`),
    i turni e gli orari del centro (quelli di quella sede).
    """
    busy, same_client_busy = _busy_maps(
        salon, day, exclude_appointment_id=exclude_appointment_id, ignore_client_id=ignore_client_id
    )
    cabins = (
        _cabin_load(
            salon, day, exclude_appointment_id=exclude_appointment_id, ignore_client_id=ignore_client_id,
            location=location,
        )
        if not force
        else None
    )
    windows_of = _shift_windows_memo(day, location)
    chosen_operators = []
    timed_operators = []  # chi ha davvero del tempo nella catena: decide il turno
    parent = None
    cursor = first_min
    for step in steps:
        if step.addon:
            chosen_operators.append(step.requested or addon_operator(step.eligible, parent))
            continue
        end = cursor + step.duration_min
        # la cabina resta occupata anche durante la posa; forzando (staff) si incastra
        if cabins is not None and not cabins.free(step.cabin_id, cursor, end + step.cabin_soak):
            raise HttpError(409, "Orario non più disponibile: la cabina è occupata")
        eligible = extension_candidates(step.eligible, parent) if step.extends else step.eligible
        chosen = _pick_operator(
            step.requested, eligible, windows_of, busy, same_client_busy, cursor, end,
            force=force, allow_soak=allow_soak,
        )
        if chosen is None:
            raise HttpError(409, "Orario non più disponibile")
        chosen_operators.append(chosen)
        timed_operators.append(chosen)
        parent = chosen
        cursor = end + step.soak_min
    if not force:
        _ensure_within_opening(
            salon, day, cursor, force=False, start_min=first_min,
            windows=[w for op in set(timed_operators) for w in windows_of(op)], location=location,
        )
    return chosen_operators


def resolve_items(
    salon,
    items: list[dict],
    start: dt.datetime,
    *,
    exclude_appointment_id: int | None = None,
    location=None,
    force: bool = False,
    ignore_client_id: int | None = None,
    allow_soak: bool = True,
    any_operator: bool = False,
    infer_requested: bool = True,
    keep_service_ids=(),
) -> list[tuple]:
    """Risolve e valida la sequenza richiesta a partire da `start`.

    force=True (solo staff): salta turno, orari del centro e sovrapposizioni —
    resta solo l'idoneità dell'operatrice al servizio. È la via per lo
    straordinario o per "incastrare" una cliente sopra un'altra.

    Per ogni item individua il servizio e l'operatrice (quella indicata, se
    idonea e libera, altrimenti la prima idonea libera: vedi `_pick_operator`).
    La libertà è verificata sulla sola finestra ATTIVA del servizio; la catena
    avanza di attivo + posa. Con operatrice indicata a mano è ammessa la
    sovrapposizione alla posa altrui solo se `allow_soak` (i gesti dello staff):
    dall'app la conferma era più larga della ricerca, e la cliente che aveva
    scelto la stilista finiva nella posa di un'altra. In auto-assegnazione mai.
    Solleva, idoneità PRIMA della libertà (il banco riprova forzando solo i 409):
    - 404 servizio inesistente, 400 operatrice non idonea o nessuna abilitata,
    - 422 un aggiuntivo da solo o in testa alla catena, o sotto un servizio a cui
      non si applica (`Service.addon_for`, vedi `addons`),
    - 409 "Orario non più disponibile" se lo slot non è libero.

    Ritorna le voci (`ResolvedItem`, col listino di oggi) nell'ordine richiesto.
    La voce di un aggiuntivo nasce senza tempo: durata e posa 0, non quelle
    indicative del listino; quella di un aggiuntivo che allunga
    (`addon_adds_time`) col suo tempo, in coda al servizio (vedi `addons`).

    Il listino è quello della sede (`catalog.services.terms_for`): prezzo e
    durata della voce sono quelli di `location`, o del salone se la sede non ne
    ha di suoi; un servizio che in quella sede non si prenota è un 400.

    `keep_service_ids`: i servizi fuori listino che si prenotano lo stesso,
    perché la cliente li ha già pagati (`deposits.prepaid_off_list`).
    """
    from apps.catalog.services import terms_for  # lazy

    if not items:
        raise HttpError(400, "Nessun servizio selezionato")

    day, first_min = day_and_minute(start)

    operators = list(_operators_qs(salon, location))
    operator_by_id = {op.id: op for op in operators}
    services, prices, steps = [], [], []
    for raw in items:
        service = _bookable_service(salon, raw.get("service_id"), keep_ids=keep_service_ids, location=location)
        terms = terms_for(service, location)
        addon = service.is_addon and not service.addon_adds_time
        steps.append(_chain_step(
            service, raw.get("operator_id"), operators, operator_by_id,
            0 if addon else terms.duration_min, 0 if addon else service.soak_min or 0,
            addon=addon, any_operator=any_operator, extends=service.is_addon and not addon,
            cabin_id=terms.cabin_id,
        ))
        services.append(service)
        prices.append(terms.price)
    check_chain(step.addon or step.extends for step in steps)
    check_addon_targets(services)
    chosen = _assign_chain(
        salon, day, first_min, steps,
        exclude_appointment_id=exclude_appointment_id, ignore_client_id=ignore_client_id,
        force=force, allow_soak=allow_soak, location=location,
    )
    # L'aggiuntivo che allunga va a chi fa il suo servizio
    # (`addons.extension_candidates`): ne prende il segno, come la nail art.
    flags = requested_flags(items, [step.addon or step.extends for step in steps], infer=infer_requested)
    return [
        ResolvedItem(service, operator, step.duration_min, step.soak_min, price, flag)
        for service, price, step, operator, flag in zip(services, prices, steps, chosen, flags)
    ]


def resolve_items_edit(
    salon,
    items: list[dict],
    start: dt.datetime,
    *,
    exclude_appointment_id: int | None = None,
    location=None,
    keep_service_ids=(),
    existing_items=None,
    force: bool = False,
    ignore_client_id: int | None = None,
    any_operator: bool = False,
    infer_requested: bool = True,
    addon_targets: bool = True,
) -> list[tuple]:
    """Come resolve_items ma con durata per-item sovrascrivibile manualmente.

    Per ogni item la durata EFFETTIVA è raw["duration_min"] quando è un int
    positivo, altrimenti la durata già scritta sulla visita (se l'item esisteva)
    o quella di listino. La catena avanza sulla durata effettiva e la libertà
    viene validata su quell'intervallo. Regole di scelta operatrice identiche a
    resolve_items (`_pick_operator`), idoneità prima della libertà:
    - 404 servizio inesistente, 400 operatrice non idonea o nessuna abilitata
      (un servizio nuovo che nessuna sa fare rispondeva 409 anche forzando, e il
      banco cercava invano un buco libero),
    - 409 "Orario non più disponibile" se lo slot non è libero.

    Sulle righe ESISTENTI l'operatrice già assegnata resta ammessa anche se nel
    frattempo è stata disattivata, lavora in un'altra sede o non ha più quel
    servizio fra le competenze: si controlla solo chi riceve una voce nuova o
    cambia mano. Prima bastava una riga della collega uscita per rispondere
    «Operatrice non idonea» — anche forzando — a ogni allungamento o servizio
    aggiunto sul resto della visita.

    `ignore_client_id` (gesti dello staff): la stessa cliente non occupa, come
    in creazione. Allungare un servizio accanto a un altro della stessa seduta
    rispondeva 409 e, ritentato forzando, marcava la visita «forzata».

    Le voci nuove prendono prezzo e durata dal listino della sede
    (`catalog.services.terms_for`, come in creazione); un servizio nuovo che lì
    non si prenota è un 400. Quelle esistenti tengono i loro.

    `keep_service_ids` sono i servizi GIÀ presenti sull'appuntamento: restano
    ammessi anche se nel frattempo sono stati tolti dal listino, altrimenti una
    visita vecchia non sarebbe più modificabile. Un servizio disattivato che non
    c'era prima non si può invece aggiungere.

    `force=True` (solo gesti dello staff): l'operatrice richiesta si tiene anche
    se in quella fascia è occupata, e la catena può sforare la chiusura. Serve
    per allungare un trattamento accanto a un incastro già forzato, che con la
    sola verifica di libertà rispondeva «Orario non più disponibile» a un
    trascinamento che deve solo scrivere.

    `existing_items` è {AppointmentService.id: riga} della visita: quando l'item
    arriva con `id`, prezzo e posa restano quelli CONCORDATI con la cliente. Un
    AppointmentService è uno snapshot del listino del giorno della prenotazione:
    ricrearlo dal listino di oggi significava che allungare di dieci minuti un
    taglio prenotato a 35 lo faceva costare 40, senza che nessuno l'avesse
    deciso. Solo le voci nuove (senza `id`) prendono prezzo e posa dal listino.

    Aggiuntivi (vedi `addons`): una voce nuova di un servizio aggiuntivo, o una
    voce già senza tempo sulla visita, resta a durata e posa 0 qualunque
    `duration_min`/`soak_min` arrivi; lo 0 su un altro servizio è un 422. Come
    in creazione, un aggiuntivo non può restare da solo né in testa (422).
    Una voce nuova di un aggiuntivo che allunga (`addon_adds_time`) ha invece
    il suo tempo: lo 0 che la dashboard manda per le righe degli aggiuntivi
    vale «quella del listino». Una voce NUOVA di un aggiuntivo legato ad alcuni
    servizi (`Service.addon_for`) sotto un altro servizio è un 422; quelle già
    sulla visita restano. `addon_targets=False` (import da un altro
    gestionale): le visite arrivano già concordate, il controllo non si fa.

    Ritorna le voci (`ResolvedItem`) nell'ordine richiesto.
    """
    from apps.catalog.services import cabin_for, terms_for  # lazy

    keep = set(keep_service_ids or ())

    if not items:
        raise HttpError(400, "Nessun servizio selezionato")

    day, first_min = day_and_minute(start)

    operators = list(_operators_qs(salon, location))
    operator_by_id = {op.id: op for op in operators}

    known = existing_items or {}
    agreed, steps, kept_flags = [], [], []
    for raw in items:
        service = _bookable_service(salon, raw.get("service_id"), keep_ids=keep, location=location)
        # la voce è quella già sulla visita solo se l'id combacia E il servizio è
        # lo stesso: altrimenti è un servizio nuovo che ha riciclato un id.
        previous = known.get(raw.get("id"))
        if previous is not None and previous.service_id != service.id:
            previous = None
        # Aggiuntivo: una voce nuova di un servizio aggiuntivo, o una voce che
        # sulla visita è già senza tempo. Le voci esistenti restano come sono
        # state concordate: la nail art prenotata a 15' prima che il salone la
        # segnasse come aggiuntivo non si accorcia da sola alla prima modifica.
        addon = (
            is_timeless(previous.duration_min, previous.soak_min)
            if previous is not None
            else service.is_addon and not service.addon_adds_time
        )
        # Aggiuntivo che allunga, solo per le voci nuove: una volta sulla
        # visita la sua voce ha tempo ed è una voce come le altre.
        extends = previous is None and service.is_addon and service.addon_adds_time
        terms = terms_for(service, location) if previous is None else None
        raw_duration = raw.get("duration_min")
        raw_soak = raw.get("soak_min")
        if extends and raw_duration == 0 and not isinstance(raw_duration, bool):
            # la riga di un aggiuntivo nella dashboard arriva a 0: qui vuol dire
            # «il tempo del listino», non un servizio senza tempo
            raw_duration = raw_soak = None
        if addon:
            # Durata e posa restano 0 qualunque cosa arrivi: il pannello che
            # rimanda la lista intera (allungando un altro servizio) non deve
            # far ricominciare a occupare tempo la nail art.
            duration_min = soak = 0
        else:
            if raw_duration == 0 and not isinstance(raw_duration, bool):
                # Lo 0 l'ammette lo schema solo per gli aggiuntivi: su un altro
                # servizio passava in silenzio (vedi test_edit).
                raise HttpError(422, "Durata non valida: un servizio dura almeno un minuto")
            # durata ATTIVA effettiva: override solo se int positivo, altrimenti lo
            # snapshot della visita e, per le voci nuove, il listino
            default_duration = previous.duration_min if previous is not None else terms.duration_min
            duration_min = (
                raw_duration
                if isinstance(raw_duration, int) and not isinstance(raw_duration, bool) and raw_duration > 0
                else default_duration
            )
            # Posa/attesa: si può scrivere (`soak_min`), perché è il buco fra un
            # servizio e il successivo e lo decide il salone. Se non arriva vale lo
            # snapshot della visita, o il listino per le voci nuove. Il prezzo no:
            # quello resta sempre quello concordato con la cliente.
            default_soak = previous.soak_min if previous is not None else (service.soak_min or 0)
            soak = (
                raw_soak
                if isinstance(raw_soak, int) and not isinstance(raw_soak, bool) and raw_soak >= 0
                else default_soak
            )
        price = previous.price if previous is not None else terms.price
        steps.append(_chain_step(
            service, raw.get("operator_id"), operators, operator_by_id, duration_min, soak,
            previous=previous, addon=addon, any_operator=any_operator, extends=extends,
            # la cabina di oggi nella sede della visita, anche per le voci già sulla visita
            cabin_id=cabin_for(service, location),
        ))
        agreed.append((service, duration_min, soak, price))
        # Una riga già sulla visita tiene il suo segno anche se l'operatrice
        # cambia mano: chi cambia operatrice dal pannello sta sistemando
        # l'agenda, non dice che la cliente l'ha chiesta.
        kept_flags.append((True, previous.operator_requested) if previous is not None else (False, None))
    check_chain(step.addon or step.extends for step in steps)
    if addon_targets:
        check_addon_targets(
            [service for service, *_rest in agreed], checked=[not existed for existed, _kept in kept_flags],
        )
    # Le righe già sulla visita portano il loro segno: un aggiuntivo aggiunto
    # sotto un servizio che c'era prende quello, non uno ricalcolato.
    flag_items = [
        {**raw, "operator_requested": kept} if existed else raw
        for raw, (existed, kept) in zip(items, kept_flags)
    ]
    new_flags = requested_flags(
        flag_items, [step.addon or step.extends for step in steps], infer=infer_requested,
    )

    # Operatrice indicata a mano: può sovrapporsi alla posa altrui (è un gesto
    # dello staff); in auto-assegnazione mai. Anche in modifica la cliente
    # resta in salone fino alla fine della posa (il controllo di chiusura di
    # `_assign_chain`): il vincolo esisteva solo in creazione, e allungando un
    # colore dall'app la visita finiva dopo la serranda abbassata.
    chosen = _assign_chain(
        salon, day, first_min, steps,
        exclude_appointment_id=exclude_appointment_id, ignore_client_id=ignore_client_id,
        force=force, allow_soak=True, location=location,
    )
    return [
        ResolvedItem(service, operator, duration_min, soak, price, kept if existed else fresh)
        for (service, duration_min, soak, price), operator, (existed, kept), fresh in zip(
            agreed, chosen, kept_flags, new_flags
        )
    ]


def _validate_segments(
    salon,
    start: dt.datetime,
    segments: list[tuple],
    *,
    exclude_appointment_id: int | None = None,
    ignore_client_id: int | None = None,
    cabins: list[tuple] | None = None,
    location=None,
) -> None:
    """Valida una sequenza già assegnata: segments = [(active_min, soak_min, operator)].

    Usata per lo spostamento (durate = snapshot attivo/posa degli item). Essendo
    un'azione MANUALE dello staff, ogni finestra attiva è validata con
    allow_soak=True: può sovrapporsi alla posa altrui, mai al lavoro attivo/pausa.
    Solleva 409 se un segmento non è dentro turno o collide con un intervallo
    bloccante. La catena avanza di attivo + posa.

    In chiusura si verifica anche che la catena, posa compresa, stia dentro gli
    orari del centro — la fascia in cui comincia, o il turno se il salone non ha
    orari (vedi `_chain_deadline`): il vincolo viveva solo nella creazione, e
    spostando la stessa visita dall'app cliente la posa finiva a serranda
    abbassata.

    `cabins` (`occupancy.cabins_at`, una coppia per segmento): la cabina del
    servizio nella sede della visita deve essere libera per il lavoro e per la
    posa che la cliente ci passa. `location` è la sede della
    visita: una cabina di un'altra sede non conta (`occupancy._cabin_load`), e
    turni e orari del centro sono quelli di lì.
    """
    day, first_min = day_and_minute(start)
    cursor = first_min
    load = (
        _cabin_load(
            salon, day, exclude_appointment_id=exclude_appointment_id, ignore_client_id=ignore_client_id,
            location=location,
        )
        if cabins
        else None
    )
    busy = _busy_map(
        salon,
        day,
        exclude_appointment_id=exclude_appointment_id,
        ignore_client_id=ignore_client_id,
    )
    windows_of = _shift_windows_memo(day, location)
    for index, (active_min, soak_min, operator) in enumerate(segments):
        end = cursor + active_min
        if load is not None and active_min:
            cabin_id, stay = cabins[index]
            if not load.free(cabin_id, cursor, end + stay):
                raise HttpError(409, "Orario non più disponibile: la cabina è occupata")
        # Un aggiuntivo (senza lavoro attivo) non occupa nessuno: niente da
        # verificare. Visto come un istante cadrebbe «fuori turno» quando la
        # posa del colore a cui si appoggia finisce dopo l'ultima finestra, e
        # spostare la visita risponderebbe 409.
        if active_min and not _is_free(
            windows_of(operator), busy.get(operator.id, ()), cursor, end,
            allow_soak=True,
        ):
            raise HttpError(409, "Orario non più disponibile")
        cursor = end + (soak_min or 0)
    _ensure_within_opening(
        salon, day, cursor, force=False, start_min=first_min,
        windows=[w for op in {op for active, soak, op in segments if active or soak} for w in windows_of(op)],
        location=location,
    )


def _reject_soak_overlap(appointment: Appointment, start: dt.datetime, segments: list[tuple]) -> None:
    """409 se un lavoro attivo della catena cade nella posa di un'altra cliente.

    Complemento di `_validate_segments` (che per lo staff la ammette) per le
    richieste dell'app: segments = [(active_min, soak_min, operator)]. Un
    aggiuntivo, senza lavoro attivo, non cade nella posa di nessuno.
    """
    day, cursor = day_and_minute(start)
    busy = _busy_map(appointment.salon, day, exclude_appointment_id=appointment.id)
    for active_min, soak_min, operator in segments:
        end = cursor + active_min
        soaks = [(s, e) for s, e, hard in busy.get(operator.id, ()) if not hard]
        if active_min and _overlaps(soaks, cursor, end):
            raise HttpError(409, "Orario non più disponibile")
        cursor = end + (soak_min or 0)
