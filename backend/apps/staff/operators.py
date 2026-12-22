"""Scheda operatrice, pattern di turno e assenze: le regole di scrittura.

Colore, ciclo e ordine arrivano dal client e finiscono grezzi a database: qui
si controllano (400, non 500) e si scrivono solo le colonne presenti nel corpo.
Turni e pulizia dei turni fuori ciclo passano dallo stesso lock sulla riga
dell'operatrice. api.py controlla i permessi e legge con `salon_get`
l'operatrice su cui si lavora (i test sostituiscono quella lettura per simulare
una modifica concorrente del ciclo).
"""

from typing import Optional

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from ninja.errors import HttpError

from apps.accounts.models import Membership
from apps.catalog.models import Service
from apps.core.models import Location
from apps.core.services import log_activity
from common.intervals import merge_intervals
from common.permissions import allowed_location_ids, open_location, require_location
from common.utils import salon_get
from common.validation import MAX_POSITIVE_INT, require_hex_color

from .days import conflict_message, reloaded, visits_off_shift
from .hr import keep_past_shifts
from .models import Absence, Operator, WeeklyShift
from .services import _subtract

# Un ciclo di turni più lungo di un anno non esiste in un salone, e il campo a
# database è PositiveSmallIntegerField: senza tetto (e senza minimo) il valore
# diventava un errore del database (500) invece di un errore della richiesta.
MAX_CYCLE_WEEKS = 52
MAX_OPERATOR_ORDER = MAX_POSITIVE_INT  # limite di PositiveIntegerField


def resolve_user(ctx, user_id: Optional[int]):
    """L'utente staff associato all'operatrice deve appartenere allo stesso team."""
    if not user_id:
        return None
    membership = (
        Membership.objects.filter(salon=ctx.salon, user_id=user_id).select_related("user").first()
    )
    if membership is None:
        raise HttpError(404, "Utente non trovato nel team")
    return membership.user


# Colonne che accettano null nel corpo: nessuna sede, nessun utente collegato,
# nessun limite al rapporto di lavoro.
_NULLABLE_OPERATOR_FIELDS = {"location_id", "user_id", "employed_from", "employed_until"}


def validate_employment(operator: Operator, payload: dict) -> None:
    """La fine del rapporto non può venire prima dell'inizio. In modifica il
    corpo può portarne uno solo: l'altro è quello già salvato."""
    start = payload["employed_from"] if "employed_from" in payload else operator.employed_from
    end = payload["employed_until"] if "employed_until" in payload else operator.employed_until
    if start and end and end < start:
        raise HttpError(400, "La fine del rapporto non può venire prima dell'inizio")


def validate_operator_payload(payload: dict) -> None:
    """Colore, ciclo e ordine arrivano dal client e finiscono grezzi a database.

    Senza questi controlli un ciclo a zero o negativo, o un colore che non è un
    esadecimale, non erano un 400 ma un errore del database: 500, e chi compila
    la scheda non sapeva quale campo rifare. Si controllano i campi presenti:
    in modifica il corpo porta solo quelli cambiati.
    """
    for name, value in payload.items():
        if value is None and name not in _NULLABLE_OPERATOR_FIELDS:
            raise HttpError(400, f"Campo obbligatorio: {name}")
    if "color" in payload:
        require_hex_color(payload["color"].strip())
    if "cycle_weeks" in payload and not (1 <= payload["cycle_weeks"] <= MAX_CYCLE_WEEKS):
        raise HttpError(400, f"Settimane di ciclo non valide (da 1 a {MAX_CYCLE_WEEKS})")
    if "order" in payload and not (0 <= payload["order"] <= MAX_OPERATOR_ORDER):
        raise HttpError(400, "Ordine dell'operatrice non valido")
    if "hourly_cost" in payload and payload["hourly_cost"] < 0:
        raise HttpError(400, "Il costo orario non può essere negativo")


def _operator_location(ctx, operator: Operator, location_id):
    """La sede scritta sulla scheda: una aperta, o nessuna (= tutte).

    La sede che l'operatrice ha già si accetta anche chiusa: la scheda archiviata
    la rimanda com'è insieme agli altri campi, e non deve bloccarsi su quella.
    """
    if not location_id:
        return None
    if operator.pk is not None and location_id == operator.location_id:
        return operator.location
    return open_location(ctx, location_id)


def working_at(location) -> list[str]:
    """I nomi delle operatrici in servizio che lavorano in questa sede.

    Quelle della sede e quelle che ci hanno un turno: una riga del pattern, o
    l'orario di un giorno da oggi in poi. Chi è archiviata non conta: tiene la
    sua sede, come la sua storia.
    """
    today = timezone.localdate()
    here = (
        Q(location=location)
        | Q(shifts__location=location)
        | Q(shift_overrides__location=location, shift_overrides__date__gte=today)
    )
    found = Operator.objects.filter(here, salon_id=location.salon_id, active=True).distinct()
    return [operator.full_name for operator in found.order_by("order", "id")]


def save_operator(operator: Operator, ctx, payload: dict, *, free: Optional[Operator] = None) -> Operator:
    """Applica `payload` (i soli campi da scrivere) e salva.

    `free`: la scheda che cede il suo accesso (`user_id`) a questa. Si libera
    nella stessa transazione: con due richieste, se la seconda cadeva il membro
    del team restava senza nessuna scheda (11-19 della revisione del 22/12/2026).

    In creazione arriva il corpo completo. In modifica solo i campi presenti
    nella richiesta (C19): la scheda costruiva la PUT dal modulo letto
    all'apertura e sostituiva tutto, quindi il colore cambiato dall'agenda o
    l'abilitazione a un servizio data dal listino nel frattempo tornavano
    indietro al primo «Salva» (09-09). Per lo stesso motivo in modifica si
    scrivono solo quelle colonne, e i servizi solo se `service_ids` c'è.
    """
    validate_operator_payload(payload)
    validate_employment(operator, payload)
    payload = dict(payload)
    creating = operator.pk is None
    service_ids = payload.pop("service_ids", None)
    new_client_service_ids = payload.pop("new_client_service_ids", None)
    if "color" in payload:
        payload["color"] = payload["color"].strip().upper()
    fields = []
    if "location_id" in payload:
        location_id = payload.pop("location_id")
        operator.location = _operator_location(ctx, operator, location_id)
        fields.append("location")
        if operator.pk is not None:
            reject_shifts_elsewhere(operator, operator.location_id)
    if "user_id" in payload:
        user = resolve_user(ctx, payload.pop("user_id"))
        if user is not None:
            # `Operator.user` è OneToOne: collegare a un'operatrice un utente già
            # legato a un'altra faceva saltare l'insert con un 500 anonimo.
            taken = Operator.objects.filter(user=user).exclude(pk=operator.pk).first()
            if taken is not None and taken != free:
                raise HttpError(400, f"Utente già collegato a {taken.first_name} {taken.last_name}")
        operator.user = user
        fields.append("user")
    for name, value in payload.items():
        setattr(operator, name, value)
        fields.append(name)
    # Riattivata dopo che la sua sede è stata chiusa: in agenda non comparirebbe
    # da nessuna parte. Le si dà prima una sede aperta (o tutte).
    if payload.get("active") and operator.location is not None and operator.location.closed_at is not None:
        raise HttpError(400, f"La sede {operator.location.name} è chiusa: scegli un'altra sede per l'operatrice")

    # Abbassare `cycle_weeks` lasciava a database i turni delle settimane
    # scomparse: `_week_index` non li seleziona più da nessuna data, quindi
    # l'operatrice risultava a riposo per metà delle settimane senza che nulla
    # lo mostrasse. Si cancellano nella stessa transazione del salvataggio.
    orphans = 0
    with transaction.atomic():
        if creating:
            operator.salon = ctx.salon
            operator.save()
        else:
            # Stesso lock di `replace_operator_shifts`: la pulizia dei turni
            # fuori ciclo e una sostituzione dei turni in corsa non si incrociano.
            Operator.objects.select_for_update().filter(pk=operator.pk).first()
            if {"cycle_weeks", "location"}.intersection(fields):
                # Ciclo e sede (con i suoi orari) decidono i giorni di turno:
                # le assenze già passate restano contate com'erano.
                keep_past_shifts(Operator.objects.filter(pk=operator.pk))
            if free is not None:
                free.user = None
                free.save(update_fields=["user"])
                log_activity(
                    ctx.salon,
                    "operator.updated",
                    f"Accesso passato dalla scheda di {free.first_name} a quella di {operator.first_name}",
                    actor=ctx.user,
                    location=free.location_id,
                    payload={"operator_id": free.id},
                )
            if fields:
                operator.save(update_fields=fields)
            if "cycle_weeks" in payload:
                orphans = operator.shifts.filter(week_index__gte=operator.cycle_weeks).delete()[0]
        if service_ids is not None:
            operator.services.set(Service.objects.filter(salon=ctx.salon, id__in=service_ids))
        if new_client_service_ids is not None:
            operator.new_client_services.set(
                Service.objects.filter(salon=ctx.salon, id__in=new_client_service_ids)
            )
    if orphans:
        log_activity(
            ctx.salon,
            "operator.shifts_updated",
            f"Ciclo turni ridotto a {operator.cycle_weeks} settimane: "
            f"{orphans} righe di turno fuori ciclo rimosse",
            actor=ctx.user,
            location=operator.location_id,
            payload={"operator_id": operator.id, "removed_shifts": orphans},
        )
    return operator


def reject_shifts_elsewhere(operator: Operator, location_id) -> None:
    """400 se l'operatrice di una sede sola ha turni legati a un'altra sede.

    Con una sede l'operatrice compare solo lì (agenda, prenotazioni): un turno
    di un'altra sede non varrebbe da nessuna parte, ma conterebbe lo stesso
    nelle ore di lavoro. Meglio dirlo che lasciarlo lì senza che si veda.

    Lo stesso per gli orari del giorno da oggi in poi legati a un'altra sede:
    quel giorno l'operatrice spariva da tutte e due le agende (l'orario è
    dell'altra sede, e lì non compariva più perché ora è di questa).
    """
    if location_id is None:
        return
    elsewhere = (
        operator.shifts.exclude(location__isnull=True).exclude(location_id=location_id)
        .select_related("location").first()
    )
    if elsewhere is not None:
        raise HttpError(
            400,
            f"Ha turni legati alla sede {elsewhere.location.name}: cambiali nei turni "
            "prima di assegnarle un'altra sede",
        )
    day = (
        operator.shift_overrides.filter(date__gte=timezone.localdate())
        .exclude(location__isnull=True).exclude(location_id=location_id)
        .select_related("location").order_by("date").first()
    )
    if day is not None:
        raise HttpError(
            400,
            f"Il {day.date:%d/%m/%Y} ha un orario del giorno alla sede {day.location.name}: "
            "cambialo dall'agenda prima di assegnarle un'altra sede",
        )


def shift_locations(operator: Operator, rows, ctx) -> list:
    """La sede di ogni riga di turno (`Location` o None), nell'ordine di `rows`.

    Una riga che porta `location_id` (anche null = tutte le sedi) ha quella; una
    riga che non lo porta (la dashboard di prima, aperta durante
    l'aggiornamento) tiene la sede che avevano le righe di quel giorno, se
    erano tutte della stessa: riscrivendo gli orari non deve perdere la sede.
    La sede deve essere del salone (404) e, se cambia, fra quelle di chi salva
    (403): chi vede solo il Centro riscrive gli orari di un'operatrice che gira
    senza dover vedere Mare, ma non le mette un turno a Mare. Per un'operatrice
    di una sede sola, quella o nessuna (400).
    """
    previous: dict[tuple[int, int], set] = {}
    for shift in operator.shifts.all():
        previous.setdefault((shift.week_index, shift.weekday), set()).add(shift.location_id)
    by_id: dict = {}
    out = []
    for row in rows:
        kept = previous.get((row.week_index, row.weekday), set())
        if "location_id" in row.model_fields_set:
            location_id = row.location_id
            if location_id is not None and location_id not in kept:
                require_location(ctx, location_id)
        else:
            location_id = next(iter(kept)) if len(kept) == 1 else None
        if location_id is None:
            out.append(None)
            continue
        if location_id not in by_id:
            by_id[location_id] = (
                salon_get(Location, ctx, location_id) if location_id in kept else open_location(ctx, location_id)
            )
        if operator.location_id is not None and location_id != operator.location_id:
            raise HttpError(
                400,
                f"{operator.first_name} lavora solo nella sua sede: "
                "un turno di un'altra sede non varrebbe da nessuna parte",
            )
        out.append(by_id[location_id])
    return out


OTHER_LOCATION_SHIFTS = (
    "Alcuni turni valgono in sedi a cui non hai accesso: restano come sono, "
    "può cambiarli chi vede quelle sedi"
)


def _hours_elsewhere(rows, mine) -> dict:
    """{(settimana, giorno, sede): finestre} delle righe legate a una sede fuori da `mine`.

    `rows`: coppie (riga, id della sede). Si confrontano le finestre, pause
    tolte, non le righe: 9–13 e 14–19 sono lo stesso orario di 9–19 con la
    pausa 13–14, e la scheda li riscrive nella seconda forma.
    """
    groups: dict = {}
    for row, location_id in rows:
        if location_id is None or location_id in mine:
            continue
        windows, breaks = groups.setdefault((row.week_index, row.weekday, location_id), ([], []))
        windows.append((row.start_min, row.end_min))
        if row.break_start_min is not None and row.break_end_min is not None:
            breaks.append((row.break_start_min, row.break_end_min))
    return {key: _subtract(merge_intervals(windows), breaks) for key, (windows, breaks) in groups.items()}


def keep_shifts_elsewhere(operator: Operator, rows, locations, ctx) -> None:
    """403 se chi vede solo alcune sedi cambia i turni legati a un'altra sede.

    I turni di un'operatrice che gira fra le sedi li riscrive anche chi ne vede
    una sola (la regola di accessi-sedi), ma le righe legate a una sede che
    non vede devono tornare com'erano: spostando il giovedì di Mare al
    Centro, o togliendolo, chi vede solo il Centro faceva sparire Anna
    dall'agenda e dalle prenotazioni di Mare (come la manager di Nord che
    spostava Giulia su Nord, rilievo 17). Le righe senza sede restano sue,
    come prima. `locations`: la sede di ogni riga (`shift_locations`).
    """
    mine = allowed_location_ids(ctx)
    if mine is None:
        return
    before = _hours_elsewhere(((shift, shift.location_id) for shift in operator.shifts.all()), mine)
    after = _hours_elsewhere(zip(rows, [getattr(place, "pk", None) for place in locations]), mine)
    if before != after:
        raise HttpError(403, OTHER_LOCATION_SHIFTS)


def validate_shift_row(operator: Operator, row) -> None:
    if row.weekday not in range(7):
        raise HttpError(400, "Giorno della settimana non valido")
    if not (0 <= row.week_index < (operator.cycle_weeks or 1)):
        raise HttpError(400, "Settimana del ciclo non valida per questa operatrice")
    if not (0 <= row.start_min < row.end_min <= 1440):
        raise HttpError(400, "Orario di turno non valido")
    if (row.break_start_min is None) != (row.break_end_min is None):
        raise HttpError(400, "La pausa richiede sia l'inizio sia la fine")
    if row.break_start_min is not None:
        if not (row.start_min <= row.break_start_min < row.break_end_min <= row.end_min):
            raise HttpError(400, "Orario di pausa non valido")


def reject_overlapping_shifts(rows) -> None:
    """Due righe dello stesso giorno e della stessa settimana non si sovrappongono.

    Righe contigue (9–13 e 13–18) restano ammesse: sono lo stesso turno spezzato.
    Sovrapporle invece non significa nulla — quale delle due pause vale? — e
    faceva sparire la pausa pranzo dalle finestre lavorabili.
    """
    by_day: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for row in rows:
        by_day.setdefault((row.week_index, row.weekday), []).append((row.start_min, row.end_min))
    for spans in by_day.values():
        spans.sort()
        for (_, previous_end), (start, _) in zip(spans, spans[1:]):
            if start < previous_end:
                raise HttpError(400, "Due righe di turno si sovrappongono nello stesso giorno")


def replace_operator_shifts(operator: Operator, rows, ctx, *, cycle_weeks: int | None = None, force: bool = False):
    """Sostituisce tutto il pattern di turno. Ritorna (operatrice riletta sotto
    lock, righe create, visite rimaste fuori).

    `ctx` (chi salva) serve alla sede delle righe (`shift_locations`) e ai
    turni delle sedi che non vede (`keep_shifts_elsewhere`).

    `cycle_weeks`: la lunghezza del ciclo, quando cambia insieme ai turni. La
    scheda la scriveva prima, con una richiesta a parte: se poi i turni venivano
    rifiutati restava il ciclo nuovo col pattern vecchio, e nelle settimane
    aggiunte l'operatrice non lavorava mai.

    Senza `force`, se visite ancora da fare restano fuori dai turni nuovi
    risponde 409 e non scrive niente, come per l'orario di un giorno
    (`days.set_day_override`): togliendo il sabato dal pattern i sabati già
    prenotati restavano in agenda, e chi salvava leggeva solo «Turni salvati»
    (07-06 della revisione del 22/12/2026).
    """
    if cycle_weeks is not None:
        validate_operator_payload({"cycle_weeks": cycle_weeks})
    with transaction.atomic():
        # Cancella-e-ricrea sotto lock sulla riga dell'operatrice: su PostgreSQL
        # il DELETE del secondo di due salvataggi simultanei non vedeva le righe
        # appena inserite dal primo, e restavano entrambe le serie sovrapposte —
        # proprio ciò che `reject_overlapping_shifts` vieta (18-14). Le righe si
        # validano sull'operatrice riletta sotto lock: il ciclo ridotto nel
        # frattempo non lascia turni fuori ciclo.
        operator = Operator.objects.select_for_update().get(pk=operator.pk)
        before = reloaded(operator)
        if cycle_weeks is not None:
            operator.cycle_weeks = cycle_weeks
        for row in rows:
            validate_shift_row(operator, row)
        reject_overlapping_shifts(rows)
        locations = shift_locations(operator, rows, ctx)
        keep_shifts_elsewhere(operator, rows, locations, ctx)
        keep_past_shifts(Operator.objects.filter(pk=operator.pk))
        if cycle_weeks is not None:
            operator.save(update_fields=["cycle_weeks"])
        operator.shifts.all().delete()
        shifts = WeeklyShift.objects.bulk_create(
            [
                WeeklyShift(
                    operator=operator,
                    week_index=row.week_index,
                    weekday=row.weekday,
                    start_min=row.start_min,
                    end_min=row.end_min,
                    break_start_min=row.break_start_min,
                    break_end_min=row.break_end_min,
                    location=location,
                )
                for row, location in zip(rows, locations)
            ]
        )
        left = visits_off_shift(before, reloaded(operator))
        if left and not force:
            # L'eccezione dentro `atomic` annulla anche le righe appena scritte.
            raise HttpError(409, conflict_message(left, allowed_location_ids(ctx), dates=True))
    return operator, shifts, left


def validate_absence(data) -> None:
    """Tipo fra quelli del modello, intervallo non rovesciato e, per
    un'assenza a ore, entrambi gli orari con l'inizio prima della fine (400
    altrimenti)."""
    if data.type not in Absence.Type.values:
        raise HttpError(400, "Tipo di assenza non valido")
    if data.date_from > data.date_to:
        raise HttpError(400, "L'intervallo di assenza non è valido")
    if (data.start_time is None) != (data.end_time is None):
        raise HttpError(400, "Per un'assenza a ore servono sia l'ora di inizio sia quella di fine")
    if data.start_time is not None and data.start_time >= data.end_time:
        raise HttpError(400, "L'ora di fine dell'assenza deve venire dopo quella di inizio")


def absence_or_404(operator: Operator, absence_id: int) -> Absence:
    """L'assenza di QUESTA operatrice, o 404."""
    absence = operator.absences.filter(pk=absence_id).first()
    if absence is None:
        raise HttpError(404, "Assenza non trovata")
    return absence


def delete_operator(operator: Operator) -> bool:
    """Elimina l'operatrice; True se cancellata davvero, False se archiviata.

    Senza storico (nessun appuntamento, nessuna riga di vendita, nessun
    contratto né monte ferie: una scheda creata per sbaglio, una collega mai
    partita) si cancella, turni e assenze compresi. Con lo storico no: le visite la proteggono (PROTECT) e sulle
    vendite resterebbe «senza operatrice», perdendo incassi e provvigioni. Allora
    si archivia (`active=False`): sparisce da agenda, prenotazioni e team, e
    resta solo fra le non attive con il suo storico (Beauty Boutique, 10/2026).
    """
    with transaction.atomic():
        # Anche contratti e monte ferie/permessi sono storico: una nuova assunta
        # con il contratto in PDF e il monte impostato, ma ancora senza visite,
        # spariva con tutto (CASCADE) e il documento restava orfano su disco.
        has_history = (
            operator.appointments.exists()
            or operator.appointment_items.exists()
            or operator.sale_lines.exists()
            or operator.contracts.exists()
            or operator.leave_allowances.exists()
        )
        if has_history:
            operator.active = False
            operator.save(update_fields=["active"])
            return False
        operator.delete()
        return True
