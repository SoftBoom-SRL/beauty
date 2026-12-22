from datetime import date, datetime, time
from decimal import Decimal
from typing import Optional

from ninja import Schema
from pydantic import Field

from common.money import MAX_MONEY


# ---- Operatrici ----------------------------------------------------------------


class OperatorIn(Schema):
    # Testi lunghi al massimo quanto la colonna del modello: un ruolo di 121
    # caratteri su PostgreSQL faceva rifiutare la riga, 500 invece di un errore
    # che dice quale campo correggere (bug sospetti del 24/09, voce 21). Colore,
    # ciclo, ordine e costo orario negativo li controlla `validate_operator_payload`
    # (400); il costo orario ha qui il massimo della colonna, numeric(10,2).
    first_name: str = Field(max_length=80)
    last_name: str = Field(max_length=80)
    color: str = "#A5B4FC"
    role_title: str = Field("", max_length=120)
    location_id: Optional[int] = None
    user_id: Optional[int] = None
    service_ids: list[int] = []
    new_client_service_ids: list[int] = Field(
        [], description="Servizi che l'assistente Yourang assegna a lei per le clienti nuove"
    )
    hourly_cost: Decimal = Field(Decimal("0"), le=MAX_MONEY)
    cycle_weeks: int = 1
    employed_from: Optional[date] = Field(
        None, description="Nel team dal (compreso); vuoto = da sempre. Prima non ha turni."
    )
    employed_until: Optional[date] = Field(
        None, description="Nel team fino al (compreso); vuoto = senza fine. Dopo non ha turni."
    )
    active: bool = True
    order: int = 0


class OperatorPatchIn(Schema):
    """PUT /api/staff/{id}: si applicano SOLO i campi presenti nel corpo (C19).

    `location_id`, `user_id`, `employed_from` e `employed_until` accettano
    null (nessuna sede, nessun utente, nessun limite al rapporto di lavoro);
    gli altri campi, se presenti, non possono essere null.

    `move_user`: l'utente di `user_id` può avere già un'altra scheda del salone,
    e la si libera nella stessa operazione; senza, 400.
    """

    first_name: Optional[str] = Field(None, max_length=80)  # come in OperatorIn
    last_name: Optional[str] = Field(None, max_length=80)
    color: Optional[str] = None
    role_title: Optional[str] = Field(None, max_length=120)
    location_id: Optional[int] = None
    user_id: Optional[int] = None
    service_ids: Optional[list[int]] = None
    new_client_service_ids: Optional[list[int]] = None
    hourly_cost: Optional[Decimal] = Field(None, le=MAX_MONEY)
    cycle_weeks: Optional[int] = None
    employed_from: Optional[date] = None
    employed_until: Optional[date] = None
    active: Optional[bool] = None
    order: Optional[int] = None
    move_user: bool = False


class OperatorColorIn(Schema):
    color: str


class OperatorOut(Schema):
    id: int
    first_name: str
    last_name: str
    initials: str
    color: str
    role_title: str
    location_id: Optional[int] = None
    user_id: Optional[int] = None
    service_ids: list[int] = []
    new_client_service_ids: list[int] = Field(
        [], description="Servizi per cui le clienti nuove che prenotano con l'assistente Yourang vanno a lei"
    )
    # null (mai 0) per chi non è titolare e non ha lo scope `team`: è un dato
    # salariale. Vedi `cash_hidden`.
    hourly_cost: Optional[Decimal] = None
    cycle_weeks: int
    employed_from: Optional[date] = Field(None, description="Nel team dal (compreso); null = da sempre")
    employed_until: Optional[date] = Field(None, description="Nel team fino al (compreso); null = senza fine")
    active: bool
    order: int
    # Vero quando qualche dato di cassa/HR della riga è stato nascosto (null)
    # per mancanza di permesso: la dashboard mostra «•••» (C6).
    cash_hidden: bool = False


class OperatorDeleteOut(Schema):
    ok: bool = True
    # Falso = aveva appuntamenti o vendite: archiviata (non attiva), non cancellata.
    deleted: bool


class OperatorStatusOut(OperatorOut):
    """Riga della lista operatrici: anagrafica + stato di oggi + KPI rapide."""

    on_shift: bool
    windows: list[tuple[str, str]]
    absence_type: Optional[str] = None
    out_of_team: Optional[str] = Field(
        None, description="«before» se oggi non è ancora nel team, «after» se non lo è più"
    )
    # null senza il permesso vendite (C6).
    month_revenue: Optional[Decimal] = None
    today_clients: int


class WeeklyShiftOut(Schema):
    id: int
    week_index: int
    weekday: int
    start_min: int
    end_min: int
    break_start_min: Optional[int] = None
    break_end_min: Optional[int] = None
    location_id: Optional[int] = Field(
        None, description="La sede in cui vale la riga; null = in tutte le sedi in cui lavora"
    )


class OperatorDetailOut(OperatorOut):
    """Dettaglio operatrice: anagrafica + pattern di turno corrente."""

    shifts: list[WeeklyShiftOut]
    first_work_day: Optional[date] = Field(
        None,
        description=(
            "Il giorno del suo primo servizio in agenda (null se non ne ha): la "
            "scheda lo propone come «nel team dal» quando manca"
        ),
    )
    booked_visits: int = Field(
        0,
        description=(
            "Le visite ancora da fare con lei, da oggi in poi: eliminandola o "
            "chiudendo il suo rapporto restano in agenda, da spostare"
        ),
    )
    last_booked_day: Optional[date] = Field(None, description="Il giorno dell'ultima di quelle visite")


class PublicOperatorOut(Schema):
    """Riga pubblica per la scelta dello stilista in prenotazione (no auth)."""

    id: int
    first_name: str
    last_name: str
    initials: str
    color: str
    service_ids: list[int] = []


# ---- Turni -----------------------------------------------------------------


class WeeklyShiftIn(Schema):
    week_index: int = 0
    weekday: int
    start_min: int
    end_min: int
    break_start_min: Optional[int] = None
    break_end_min: Optional[int] = None
    location_id: Optional[int] = Field(
        None,
        description=(
            "La sede in cui vale la riga (null = in tutte le sedi in cui lavora). "
            "Se manca, la riga tiene la sede che avevano le righe di quel giorno"
        ),
    )


class ShiftsReplaceIn(Schema):
    """PUT /api/staff/{id}/shifts: tutto il pattern dei turni.

    Se restano fuori dai turni nuovi visite ancora da fare che stavano in quelli
    di prima, risponde 409 con le visite e non salva; `force: true` salva
    comunque, e le visite restano dove sono (da spostare a mano)."""

    shifts: list[WeeklyShiftIn]
    cycle_weeks: Optional[int] = Field(
        None,
        description=(
            "La lunghezza del ciclo in settimane, quando cambia insieme ai turni: "
            "si scrivono insieme, o niente. Se manca resta quella della scheda"
        ),
    )
    force: bool = False


# ---- Assenze -----------------------------------------------------------------


class AbsenceFields(Schema):
    date_from: date
    date_to: date
    type: str
    note: str = Field("", max_length=255)  # come la colonna del modello (voce 21)
    start_time: Optional[time] = Field(
        None, description="Con `end_time`: assenza a ore (es. permesso 15:00–17:00) ogni giorno del periodo; null = giornata intera"
    )
    end_time: Optional[time] = None


class AbsenceIn(AbsenceFields):
    """POST e PUT di /api/staff/{id}/absences. Se nell'assenza cadono visite ancora da
    fare, da oggi in poi, risponde 409 con le visite e non salva; `force: true` salva
    comunque, e le visite restano dove sono (da spostare a mano). In modifica contano
    solo le visite che l'assenza non copriva già."""

    force: bool = False


class AbsenceOut(AbsenceFields):
    id: int


# ---- Performance e clienti serviti ---------------------------------------------


class PerformanceOut(Schema):
    month: str  # "YYYY-MM"
    revenue: Optional[Decimal] = None  # null senza il permesso vendite (C6)
    # Il totale diviso: righe servizio e righe prodotto (il resto — gift card,
    # pacchetti, tessere — sta solo nel totale). Null senza il permesso vendite.
    services_revenue: Optional[Decimal] = None
    products_revenue: Optional[Decimal] = None
    sales_count: int
    # Servizi svolti nel mese: righe di visita chiuse fatte da lei (anche senza
    # incasso), non gli scontrini di `sales_count`, e senza gli aggiuntivi. Non è
    # un dato di cassa.
    services_count: int = 0
    # Clienti servite nel mese, ognuna una volta sola (visite già cominciate,
    # senza annullate e no-show). Neanche questo è un dato di cassa.
    clients_count: int = 0
    cash_hidden: bool = False
    # Occupazione del mese (stessa regola di Analisi): minuti dei suoi servizi
    # negli stati che occupano / minuti delle sue finestre di turno. Null se
    # nel mese non ha turni.
    booked_min: Optional[int] = None
    shift_min: Optional[int] = None
    occupancy_pct: Optional[float] = Field(
        None, description="Minuti prenotati / minuti di turno del mese, 0–100; null senza turni"
    )


class ServedClientOut(Schema):
    client_id: int
    first_name: str
    last_name: str
    phone: str
    # Visite, ultima visita e spesa sono dati di cassa, come nella scheda
    # cliente: null senza il permesso vendite, con `cash_hidden` (C6).
    visits: Optional[int] = None
    last_visit: Optional[datetime] = None
    total_spent: Optional[Decimal] = None
    cash_hidden: bool = False


# ---- Turni del team --------------------------------------------------------------


class RosterOperatorOut(Schema):
    id: int
    first_name: str
    last_name: str
    initials: str
    color: str
    location_id: Optional[int] = None
    cycle_weeks: int
    employed_from: Optional[date] = None
    employed_until: Optional[date] = None


class RosterCellOut(Schema):
    """Un'operatrice in un giorno: finestre di turno («HH:MM», già con pause,
    assenze e orari del centro), la settimana del suo ciclo (0 = la prima) e
    l'assenza di giornata intera che copre il giorno, se c'è (allora le
    finestre sono vuote); le assenze a ore sono in `partial_absences`, e la
    loro fascia è già tolta dalle finestre."""

    operator_id: int
    windows: list[tuple[str, str]]
    week_index: int
    absence: Optional[AbsenceOut] = None
    partial_absences: list[AbsenceOut] = []
    out_of_team: Optional[str] = Field(
        None, description="«before»/«after»: quel giorno non è (ancora, più) nel team, niente turni"
    )
    shift_override: Optional["ShiftOverrideOut"] = Field(
        None, description="L'orario di quel giorno cambiato dall'agenda al posto del pattern (null = vale il pattern)"
    )
    location_ids: list[int] = Field(
        [], description="Le sedi dei suoi turni legati a una sede quel giorno ([] = dove lavora di solito)"
    )


class RosterDayOut(Schema):
    """Un giorno: gli orari del centro (null se non impostati, [] se chiuso; con
    `location_id` quelli della sede) e una cella per operatrice, nell'ordine di
    `operators`."""

    date: date
    opening: Optional[list[tuple[str, str]]] = None
    cells: list[RosterCellOut]


class RosterOut(Schema):
    """I turni del team giorno per giorno (GET /api/staff/roster)."""

    operators: list[RosterOperatorOut]
    days: list[RosterDayOut]


# ---- Orario di un giorno (dall'agenda) ------------------------------------------


class ShiftWindowIn(Schema):
    start_min: int
    end_min: int


class ShiftOverrideIn(Schema):
    """PUT /api/staff/{id}/days/{date}: l'orario di quel giorno al posto del
    pattern. `windows` vuoto = riposo; una pausa è il buco fra due finestre
    (9–13 e 14–19). Con visite ancora da fare fuori dal nuovo orario risponde
    409 (le visite non si toccano); `force: true` salva comunque.
    `location_id`: la sede in cui vale quel giorno (null = in tutte le sue
    sedi); se manca resta quella che aveva, o per un orario nuovo quella dei
    suoi turni legati a una sede (vedi `DayScheduleOut.location_id`)."""

    windows: list[ShiftWindowIn] = []
    note: str = Field("", max_length=255)
    force: bool = False
    location_id: Optional[int] = None


class ShiftOverrideOut(Schema):
    date: date
    windows: list[tuple[str, str]] = Field(description="Finestre «HH:MM» del giorno; vuoto = riposo")
    note: str = ""
    updated_at: datetime
    location_id: Optional[int] = Field(None, description="La sede in cui vale; null = in tutte le sue sedi")


class DayAbsenceIn(Schema):
    """POST /api/staff/{id}/days/{date}/absence: assente tutto quel giorno
    (ferie, malattia…). Con visite ancora da fare quel giorno risponde 409;
    `force: true` la segna comunque e le visite restano da spostare."""

    type: str
    note: str = Field("", max_length=255)
    force: bool = False


class DayVisitOut(Schema):
    appointment_id: int
    start_min: int
    end_min: int
    client_name: str = ""
    location_id: Optional[int] = None


class DayScheduleOut(Schema):
    """Un giorno di un'operatrice: cosa prevede il pattern, l'orario del
    giorno se è stato cambiato, le finestre che valgono davvero (le stesse
    dell'agenda), le assenze e le visite da fare che restano fuori turno."""

    operator_id: int
    date: date
    pattern_windows: list[tuple[str, str]] = Field(
        description="Cosa prevede il pattern settimanale (con gli orari del centro, senza assenze)"
    )
    override: Optional[ShiftOverrideOut] = None
    windows: list[tuple[str, str]] = Field(description="Finestre che valgono davvero quel giorno")
    absence: Optional[AbsenceOut] = None
    partial_absences: list[AbsenceOut] = []
    out_of_team: Optional[str] = None
    opening: Optional[list[tuple[str, str]]] = None
    outside_visits: list[DayVisitOut] = []
    location_id: Optional[int] = Field(
        None,
        description=(
            "La sede dell'orario del giorno, o quella che prenderebbe salvandolo senza dirla "
            "(la sede della vista se ha turni legati a una sede); null = in tutte le sue sedi"
        ),
    )


RosterCellOut.model_rebuild()


# ---- Area HR: monte ferie e permessi, riepilogo dell'anno, contratti -------------


class LeaveAllowanceIn(Schema):
    """Il monte annuo: null o 0 = non gestito (nessun residuo mostrato)."""

    vacation_days: Optional[Decimal] = Field(None, ge=0, le=366, decimal_places=1)
    permit_hours: Optional[Decimal] = Field(None, ge=0, le=2000, decimal_places=1)


class LeaveAllowanceOut(Schema):
    year: Optional[int] = Field(None, description="L'anno della riga che vale (null = mai impostato)")
    inherited: bool = Field(False, description="Vero se la riga è di un anno precedente")
    vacation_days: Optional[Decimal] = None
    permit_hours: Optional[Decimal] = None


class VacationSummaryOut(Schema):
    used_days: Decimal
    residual_days: Optional[Decimal] = Field(None, description="Null se il monte ferie non è gestito")
    partial_hours: Decimal = Decimal("0")


class PermitSummaryOut(Schema):
    used_hours: Decimal
    residual_hours: Optional[Decimal] = Field(None, description="Null se il monte permessi non è gestito")


class SickSummaryOut(Schema):
    days: int = Field(description="Giorni di calendario")
    work_days: int = Field(description="Di cui giorni in cui era in turno")
    episodes: int


class AbsenceTypeSummaryOut(Schema):
    type: str
    count: int
    calendar_days: int
    work_days: int
    hours: Decimal


class AbsenceCountOut(Schema):
    """Giorni di turno e ore che un'assenza toglie."""

    work_days: int
    hours: Decimal


class HrAbsenceOut(AbsenceOut, AbsenceCountOut):
    """Un'assenza nello storico dell'anno, con quanto conta.

    I giorni già passati si contano col turno di allora, anche se poi è
    cambiato. `with_shifts_now`: quanto conterebbe col turno di adesso, null se è
    lo stesso; per passare a quello `POST /{id}/absences/{absence_id}/recount`."""

    with_shifts_now: Optional[AbsenceCountOut] = None


class HrSummaryOut(Schema):
    """GET /api/staff/{id}/hr-summary?year=: ferie godute e residue, ore di
    permesso, malattia e formazione dell'anno, con lo storico delle assenze.
    Ferie in giorni di turno, permessi in ore di turno, malattia in giorni di
    calendario. `counted_on_shifts` falso: l'operatrice non ha turni, e i
    giorni si contano sugli orari del centro."""

    operator_id: int
    year: int
    counted_on_shifts: bool
    allowance: LeaveAllowanceOut
    vacation: VacationSummaryOut
    permits: PermitSummaryOut
    sick: SickSummaryOut
    by_type: list[AbsenceTypeSummaryOut]
    history: list[HrAbsenceOut]


class ContractIn(Schema):
    """Un contratto dell'operatrice. Visibile e modificabile solo dal titolare o
    da chi ha il permesso «team» (come il costo orario)."""

    kind: str = Field(
        description="permanent | fixed_term | apprenticeship | part_time | freelance | other"
    )
    start_date: date
    end_date: Optional[date] = None
    weekly_hours: Optional[Decimal] = Field(None, gt=0, le=168, decimal_places=2)
    level: str = Field("", max_length=120)
    ccnl: str = Field("", max_length=120)
    gross_monthly_salary: Optional[Decimal] = Field(None, ge=0, le=MAX_MONEY, decimal_places=2)
    note: str = Field("", max_length=4000)


class ContractPatchIn(Schema):
    """PUT /api/staff/{id}/contracts/{cid}: si applicano SOLO i campi presenti."""

    kind: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    weekly_hours: Optional[Decimal] = Field(None, gt=0, le=168, decimal_places=2)
    level: Optional[str] = Field(None, max_length=120)
    ccnl: Optional[str] = Field(None, max_length=120)
    gross_monthly_salary: Optional[Decimal] = Field(None, ge=0, le=MAX_MONEY, decimal_places=2)
    note: Optional[str] = Field(None, max_length=4000)


class ContractOut(Schema):
    id: int
    operator_id: int
    kind: str
    start_date: date
    end_date: Optional[date] = None
    weekly_hours: Optional[Decimal] = None
    level: str = ""
    ccnl: str = ""
    gross_monthly_salary: Optional[Decimal] = None
    note: str = ""
    document_url: Optional[str] = Field(None, description="URL firmato e a scadenza del documento")
    document_name: str = ""
    created_at: datetime
    updated_at: datetime
