"""Servizi staff: disponibilità dell'operatrice (turni, pause, assenze, orari del salone).

`shift_windows` è LA funzione consumata dall'agenda (`apps.agenda.services.availability.get_free_slots`)
per sapere quando un'operatrice è lavorabile in una data: la firma non va cambiata
(la sede, `location`, è un argomento facoltativo in più: senza, il risultato è
quello di sempre). Agenda e insights la importano da qui e i test la patchano
qui. I KPI dell'operatrice (incassi, clienti) stanno in stats.py.

Turni e orari per sede: una riga di turno (`WeeklyShift.location`) o l'orario
di un giorno (`ShiftOverride.location`) possono valere in una sede sola, e una
sede può avere orari di apertura suoi (`SalonSettings.location_opening_hours`).
Senza niente di tutto questo ogni funzione dà le finestre di prima.
"""

from datetime import date as date_cls, time, timedelta

from django.utils import timezone

from common.intervals import merge_intervals


def shift_override_on(operator, on_date: date_cls):
    """L'orario del giorno (`ShiftOverride`) che sostituisce il pattern, o None.

    `.all()` + filtro in Python come per le assenze: con
    `prefetch_related("shift_overrides")` a monte la vista settimana non fa una
    query per operatrice e giorno.
    """
    for override in operator.shift_overrides.all():
        if override.date == on_date:
            return override
    return None


def override_out(override) -> dict | None:
    """L'orario del giorno com'è nelle risposte (ShiftOverrideOut): finestre «HH:MM»."""
    if override is None:
        return None
    return {
        "date": override.date,
        "windows": [(min_to_hm(int(a)), min_to_hm(int(b))) for a, b in override.windows or []],
        "note": override.note,
        "updated_at": override.updated_at,
        "location_id": override.location_id,
    }


def _absences_on(operator, on_date: date_cls) -> list:
    # `.all()` + filtro in Python: così un `prefetch_related("absences")` a monte
    # (vista mese: 40 giorni × N operatrici) evita una query per chiamata.
    absences = [a for a in operator.absences.all() if a.date_from <= on_date <= a.date_to]
    absences.sort(key=lambda a: (a.date_from, a.start_time or time.min))
    return absences


def _current_absence(operator, on_date: date_cls):
    """L'assenza di giornata intera che copre il giorno, o None. Quelle a ore
    (`partial_absences`) non spengono la giornata: tolgono solo la loro fascia."""
    full = [a for a in _absences_on(operator, on_date) if not a.is_partial]
    return full[0] if full else None


def partial_absences(operator, on_date: date_cls) -> list:
    """Le assenze a ore (permesso dalle 15 alle 17) che cadono nel giorno."""
    return [a for a in _absences_on(operator, on_date) if a.is_partial]


def _time_to_min(value) -> int:
    return value.hour * 60 + value.minute


def _hm_to_min(value: str) -> int:
    hours, minutes = str(value).split(":")
    return int(hours) * 60 + int(minutes)


def min_to_hm(minutes: int) -> str:
    """Minuti da mezzanotte → «HH:MM» (le finestre di turno nelle risposte)."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def location_key(location) -> int | None:
    """L'id della sede: si passa la sede, il suo id o None (nessuna sede)."""
    return getattr(location, "pk", location)


def opening_week(salon, location=None) -> dict:
    """Gli orari della settimana che valgono in quella sede, {} se non impostati.

    Quelli propri della sede (`SalonSettings.location_opening_hours`, Impostazioni
    → Sedi) se il titolare li ha dati, altrimenti quelli del salone
    (`opening_hours_week`). Senza sede, quelli del salone come sempre. Se Mare
    apre la domenica e il Centro no, con orari unici o la domenica era chiusa
    ovunque (e i turni della domenica di Mare sparivano) o era aperta ovunque.
    """
    salon_settings = getattr(salon, "settings", None)
    location_id = location_key(location)
    if location_id is not None:
        own = (getattr(salon_settings, "location_opening_hours", None) or {}).get(str(location_id))
        if own:
            return own
    return getattr(salon_settings, "opening_hours_week", None) or {}


def opening_windows(salon, date: date_cls, location=None) -> list[tuple[int, int]] | None:
    """Fasce di apertura per quella data, o None se gli orari non sono configurati.

    Fonte: SalonSettings.opening_hours_week ({"0": [["09:00","13:00"], …]}, 0 = lunedì),
    o gli orari propri della sede `location` se ne ha (`opening_week`).
    Lista vuota = giorno di chiusura.
    """
    week = opening_week(salon, location)
    if not week:
        return None
    ranges = week.get(str(date.weekday()), []) or []
    return [(_hm_to_min(a), _hm_to_min(b)) for a, b in ranges]


def _intersect(windows: list[tuple[int, int]], bounds: list[tuple[int, int]]) -> list[tuple[int, int]]:
    result = []
    for w_start, w_end in windows:
        for b_start, b_end in bounds:
            start, end = max(w_start, b_start), min(w_end, b_end)
            if start < end:
                result.append((start, end))
    result.sort()
    return result


def _week_index(date: date_cls, cycle_weeks: int) -> int:
    """Indice della settimana dentro il ciclo dei turni.

    Si contano le settimane trascorse, non il numero di settimana ISO: ISO
    riparte da 1 ogni anno, e negli anni da 53 settimane (2026 lo è) la 53ª e la
    1ª successiva ricadono sullo stesso indice. Da quel capodanno in poi un
    ciclo di due settimane resta invertito per sempre. L'ordinale 1 cade di
    lunedì, quindi il conto cambia esattamente al cambio di settimana.
    """
    return ((date.toordinal() - 1) // 7) % max(cycle_weeks, 1)


def _subtract(windows: list[tuple[int, int]], cuts: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Toglie dalle finestre gli intervalli `cuts` (le pause).

    Le pause vanno sottratte DOPO la fusione, non ritagliate riga per riga: con
    due righe che si sovrappongono (9–18 con pausa 13–14 e una seconda riga
    12–15) la fusione ricuciva i due tronconi e la pausa pranzo spariva, così
    l'agenda proponeva appuntamenti mentre l'operatrice era a tavola.
    """
    if not cuts:
        return windows
    result: list[tuple[int, int]] = []
    for start, end in windows:
        pieces = [(start, end)]
        for cut_start, cut_end in cuts:
            remaining: list[tuple[int, int]] = []
            for piece_start, piece_end in pieces:
                if cut_end <= piece_start or cut_start >= piece_end:
                    remaining.append((piece_start, piece_end))
                    continue
                if piece_start < cut_start:
                    remaining.append((piece_start, cut_start))
                if cut_end < piece_end:
                    remaining.append((cut_end, piece_end))
            pieces = remaining
        result.extend(pieces)
    result.sort()
    return result


def out_of_team(operator, date: date_cls) -> str | None:
    """«before» se in quel giorno l'operatrice non è ancora nel team, «after» se
    non lo è più (`employed_from` / `employed_until`, estremi compresi), None
    se lo è. Prima e dopo non ha turni: vedi `shift_windows`."""
    if operator.employed_from and date < operator.employed_from:
        return "before"
    if operator.employed_until and date > operator.employed_until:
        return "after"
    return None


def _pattern_windows(operator, date: date_cls, *, use_override: bool = True, location=None) -> dict:
    """{sede: (finestre, pause)} che il turno prevede quel giorno, prima delle assenze.

    Con un orario del giorno (`ShiftOverride`) valgono le sue finestre, già
    con i buchi delle pause; senza (o con `use_override=False`, per dire che
    cosa prevederebbe il pattern), le righe del pattern del ciclo.

    La chiave è la sede di cui contano gli orari di apertura. Con `location`
    (la sede in cui si cerca) contano solo le righe di quella sede e quelle
    senza sede, tutte con gli orari di lì; un orario del giorno di un'altra
    sede vuol dire che quel giorno qui non c'è. Senza `location` contano tutte
    le righe, ciascuna con gli orari della sua sede (o di quella
    dell'operatrice): è il suo lavoro di quel giorno, ovunque lo faccia. Senza
    sedi sulle righe la chiave è una sola, e il conto è quello di sempre.
    """
    here = location_key(location)
    # la sede di una riga senza sede: dove si cerca, o la sede dell'operatrice
    home = here if here is not None else operator.location_id
    override = shift_override_on(operator, date) if use_override else None
    if override is not None:
        if here is not None and override.location_id not in (None, here):
            return {home: ([], [])}  # quel giorno lavora in un'altra sede
        windows = [(int(start), int(end)) for start, end in override.windows or [] if int(start) < int(end)]
        place = home if here is not None else (override.location_id or home)
        return {place: (windows, [])}

    cycle_weeks = operator.cycle_weeks or 1
    week_index = _week_index(date, cycle_weeks)
    weekday = date.weekday()  # 0 = lunedì

    groups: dict = {}
    for shift in operator.shifts.all():
        if shift.week_index != week_index or shift.weekday != weekday:
            continue
        if here is not None and shift.location_id not in (None, here):
            continue  # una riga di un'altra sede: qui non vale
        place = home if here is not None else (shift.location_id or home)
        windows, breaks = groups.setdefault(place, ([], []))
        start, end = shift.start_min, shift.end_min
        windows.append((start, end))
        if shift.break_start_min is not None and shift.break_end_min is not None:
            break_start = max(shift.break_start_min, start)
            break_end = min(shift.break_end_min, end)
            if break_start < break_end:
                breaks.append((break_start, break_end))
    # Anche senza righe una chiave sola, come prima: stesso conto, stesse letture.
    return groups or {home: ([], [])}


def _working_windows(
    operator, date: date_cls, *, absences: bool, use_override: bool = True, location=None
) -> list[tuple[int, int]]:
    if out_of_team(operator, date):
        return []
    if absences and _current_absence(operator, date) is not None:
        return []
    groups = _pattern_windows(operator, date, use_override=use_override, location=location)
    cuts: list[tuple[int, int]] = []
    if absences:
        # I permessi a ore si tolgono come le pause, dopo la fusione dei turni.
        for absence in partial_absences(operator, date):
            cuts.append((_time_to_min(absence.start_time), _time_to_min(absence.end_time)))
    result: list[tuple[int, int]] = []
    for place, (windows, breaks) in groups.items():
        # Prima si fondono le righe contigue (9–13 e 13–18 sono lo stesso turno
        # diviso in due: separate, un servizio che attraversa le 13 non entrerebbe
        # per intero in nessuna delle due), POI si tolgono le pause: al contrario la
        # fusione richiudeva il buco appena ritagliato (vedi `_subtract`).
        part = _subtract(merge_intervals(windows), breaks + cuts)
        bounds = opening_windows(operator.salon, date, place)
        if bounds is not None:
            part = merge_intervals(_intersect(part, bounds))
        result.extend(part)
    # Una sede sola (il caso di sempre): le finestre sono già quelle giuste.
    return result if len(groups) == 1 else merge_intervals(result)


def planned_windows(operator, date: date_cls, location=None) -> list[tuple[int, int]]:
    """Le finestre che il turno prevedeva quel giorno, SENZA togliere le assenze.

    Serve a contare ferie e permessi (riepilogo HR): un giorno di ferie pesa se
    quel giorno avrebbe lavorato, e un permesso dalle 15 alle 17 pesa per le ore
    che toglie davvero al turno. Per tutto il resto vale `shift_windows`.
    `location` come in `shift_windows`.
    """
    return _working_windows(operator, date, absences=False, location=location)


def shift_windows(operator, date: date_cls, location=None) -> list[tuple[int, int]]:
    """Finestre lavorabili (minuti da mezzanotte) per l'operatrice in quella data.

    week_index = settimane trascorse % `operator.cycle_weeks`; per ciascuna riga
    di turno del weekday corrispondente si ritaglia l'eventuale pausa (che può
    spezzare la finestra in due). Ritorna [] se la data è coperta da un'`Absence`
    di giornata intera o se l'operatrice non ha turno per quel weekday/week_index;
    un'assenza a ore toglie solo la sua fascia, come una pausa.

    Se il salone ha configurato gli orari di apertura (Impostazioni), le finestre
    vengono intersecate con le fasce del giorno: fuori orario — o nei giorni di
    chiusura — non si prenota, qualunque sia il turno. Senza orari configurati
    contano solo i turni.

    Fuori dal rapporto di lavoro (`out_of_team`) non ci sono turni: prima
    dell'arrivo e dopo l'uscita il pattern non vale. Contandolo, le statistiche
    di riempimento del passato mettevano al denominatore i turni di chi non
    c'era ancora, e l'agenda la proponeva in date in cui non lavora.

    Un orario del giorno (`ShiftOverride`, cambiato dall'agenda «solo per
    oggi») prende il posto delle righe del pattern per quella data: finestre
    sue, o nessuna se è un riposo. Assenze, orari del centro e rapporto di
    lavoro valgono sopra come sempre. Senza orari del giorno il risultato è
    quello di prima, identico: agenda, disponibilità e statistiche leggono
    tutte da qui, e restano d'accordo.

    `location` (la sede, o il suo id) è la sede in cui la si cerca: lì valgono
    le righe di quella sede e quelle senza sede, con gli orari di apertura
    della sede (i suoi, o quelli del salone). Anna, «Tutte le sedi», lunedì-
    mercoledì al Centro e giovedì-sabato a Mare: a Mare il lunedì non c'è.
    Senza `location` contano tutte le sue righe, ciascuna con gli orari della
    sua sede: è il suo lavoro del giorno (statistiche, HR). Senza turni legati
    a una sede e senza orari di sede il risultato è lo stesso con e senza.
    """
    return _working_windows(operator, date, absences=True, location=location)


def roster(salon, operators, start: date_cls, days: int, location=None) -> list[dict]:
    """Il calendario dei turni di `operators` per `days` giorni da `start`.

    Per ogni giorno gli orari del centro (`opening`: None se non impostati, []
    se chiuso) e per ogni operatrice le finestre di turno (`shift_windows`:
    ciclo, pause, assenze e orari del centro), la settimana del suo ciclo e
    l'assenza che copre il giorno (`partial_absences`: quelle a ore, già tolte
    dalle finestre), `out_of_team` («before»/«after») per i
    giorni fuori dal rapporto di lavoro e `shift_override`, l'orario del giorno
    cambiato dall'agenda al posto del pattern (None se vale il pattern). Serve a «Turni del team», dove si guarda se
    i turni coprono l'apertura, e al calendario della scheda: prima ognuna si
    controllava a parte, e un buco del sabato pomeriggio si scopriva in agenda.
    `operators` deve avere turni e assenze già letti (prefetch).

    Con `location` (la sede della vista) finestre e orari del centro sono
    quelli di quella sede (`shift_windows`); `location_ids` dice in quali sedi
    lavora quel giorno, per i turni legati a una sede ([] = nessuna in
    particolare, cioè dove lavora di solito).
    """
    out = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        opening = opening_windows(salon, day, location)
        cells = []
        for operator in operators:
            absence = _current_absence(operator, day)
            cells.append(
                {
                    "operator_id": operator.id,
                    "windows": [
                        (min_to_hm(a), min_to_hm(b)) for a, b in shift_windows(operator, day, location)
                    ],
                    "location_ids": day_location_ids(operator, day, location),
                    "week_index": _week_index(day, operator.cycle_weeks or 1),
                    "absence": absence,
                    "partial_absences": partial_absences(operator, day),
                    "out_of_team": out_of_team(operator, day),
                    "shift_override": override_out(shift_override_on(operator, day)),
                }
            )
        out.append(
            {
                "date": day,
                "opening": None if opening is None else [(min_to_hm(a), min_to_hm(b)) for a, b in opening],
                "cells": cells,
            }
        )
    return out


def day_location_ids(operator, date: date_cls, location=None) -> list[int]:
    """Le sedi in cui lavora quel giorno secondo i turni legati a una sede, in ordine.

    Solo le righe (o l'orario del giorno) con una sede: [] se quel giorno non
    ce n'è, cioè lavora dove lavora di solito. Con `location` solo quella, se
    quel giorno ha un turno lì. Serve a «Turni del team» per dire dove.
    """
    here = location_key(location)
    override = shift_override_on(operator, date)
    if override is not None:
        ids = [override.location_id] if override.location_id and override.windows else []
    else:
        week_index = _week_index(date, operator.cycle_weeks or 1)
        ids = sorted({
            shift.location_id
            for shift in operator.shifts.all()
            if shift.location_id and shift.week_index == week_index and shift.weekday == date.weekday()
        })
    return [i for i in ids if here is None or i == here]


def today_status(operator, on_date: date_cls | None = None, location=None) -> dict:
    """Stato dell'operatrice per la giornata: finestre di turno, on_shift,
    assenza e `out_of_team` («before»/«after» fuori dal rapporto di lavoro).
    `location`: la sede della vista, come in `shift_windows`."""
    on_date = on_date or timezone.localdate()
    absence = _current_absence(operator, on_date)
    windows = shift_windows(operator, on_date) if location is None else shift_windows(operator, on_date, location)
    return {
        "windows": windows,
        "on_shift": bool(windows),
        "absence_type": absence.type if absence else None,
        "out_of_team": out_of_team(operator, on_date),
    }
