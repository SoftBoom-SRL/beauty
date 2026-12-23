import datetime as dt
from decimal import Decimal
from typing import Optional

from ninja import Field, Schema
from pydantic import field_validator

from apps.core.services import location_opening_week
from common.schemas import SentOnceIn

# Servizi per richiesta. La ricerca di disponibilità prova ogni slot della
# giornata per ogni servizio: senza tetto una sola richiesta con qualche
# centinaio di voci tiene occupato un worker e interroga il database migliaia di
# volte (e in creazione scrive altrettante righe con il lock in mano). Nessuna
# visita vera ne ha più di una decina.
MAX_ITEMS_PER_REQUEST = 12

# Un orario senza fuso non è un istante: interpretarlo a caso significa
# prenotare all'ora sbagliata, e fino a ieri arrivava intatto fino al database
# e faceva esplodere la richiesta con un 500 invece di dire cosa manca.
NAIVE_DATETIME_MESSAGE = (
    "Orario senza fuso orario: usa il formato ISO con offset (es. 2026-09-18T10:00:00+02:00)"
)


# Anni plausibili per un'agenda. Un orario del 9999 passava la validazione e
# poi esplodeva nell'aritmetica (fine = inizio + durata oltre l'anno massimo)
# con un 500 invece di dire che la data non ha senso.
MIN_YEAR = 2000
MAX_YEAR = 2100
YEAR_OUT_OF_RANGE_MESSAGE = f"Data fuori dall'intervallo ammesso ({MIN_YEAR}–{MAX_YEAR})"


def _require_aware(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError(NAIVE_DATETIME_MESSAGE)
    if not (MIN_YEAR <= value.year <= MAX_YEAR):
        raise ValueError(YEAR_OUT_OF_RANGE_MESSAGE)
    return value


def aware_start_validator():
    """Validatore condiviso: il campo `start` deve portare il fuso orario."""
    return field_validator("start")(_require_aware)


# ---- Input -----------------------------------------------------------------


class ItemIn(Schema):
    service_id: int
    operator_id: Optional[int] = None  # None = qualsiasi operatrice idonea


class ItemEditIn(Schema):
    id: Optional[int] = None            # existing AppointmentService id (None = new item)
    service_id: int
    operator_id: Optional[int] = None   # None = first eligible free operator
    # None = keep the duration already booked. Con un tetto, come posa e
    # listino: un «600» battuto al posto di «60» passava, forzato dal
    # ritentativo automatico, e bloccava l'agenda dell'operatrice per giorni.
    # Lo 0 è la durata di un aggiuntivo (nail art durante la manicure): chi
    # rimanda la lista intera per allungare un altro servizio lo ricopia così
    # com'è. Su un servizio che non lo è resta un errore (422).
    duration_min: Optional[int] = Field(None, ge=0, le=12 * 60)
    # Attesa DOPO il servizio: la posa di un colore, o semplicemente il buco che
    # il salone vuole lasciare prima del trattamento successivo (la cliente
    # resta lì, l'operatrice nel frattempo è libera — è la stessa cosa per
    # l'agenda). Senza questo campo i servizi di una visita erano per forza
    # attaccati, e chiudere il buco era l'unica scelta possibile.
    # None = quella già sulla visita (o del listino, per le voci nuove).
    soak_min: Optional[int] = Field(None, ge=0, le=12 * 60)


class DepositPaidIn(Schema):
    """Caparra già versata quando si prende l'appuntamento (bonifico o link Nexi, contanti, POS)."""

    amount: Decimal = Field(..., gt=0, max_digits=10, decimal_places=2)
    method: str = Field("transfer", max_length=20)


class AppointmentCreateIn(Schema):
    client_id: int
    items: list[ItemIn] = Field(..., max_length=MAX_ITEMS_PER_REQUEST)
    start: dt.datetime
    flexible: bool = False
    note: str = ""
    location_id: Optional[int] = None
    # Solo staff: inserisce anche fuori turno/orario o sopra un'altra prenotazione
    # (straordinario, "ci incastriamo"). L'appuntamento resta marcato `forced`.
    force: bool = False
    # La cliente ha già versato la caparra (vedi DepositPaidIn): l'appuntamento
    # nasce con la caparra pagata e non parte nessun link di pagamento.
    deposit_paid: Optional[DepositPaidIn] = None

    _start_aware = aware_start_validator()


# La nota che la cliente lascia al salone prenotando (app, assistente vocale).
MAX_CLIENT_NOTE = 500


class ClientAppointmentCreateIn(SentOnceIn):
    items: list[ItemIn] = Field(..., max_length=MAX_ITEMS_PER_REQUEST)
    start: dt.datetime
    # «Note per il salone», facoltativa: finisce in `client_note`, accanto (non
    # dentro) la nota interna dello staff.
    client_note: str = Field("", max_length=MAX_CLIENT_NOTE)
    # La sede scelta nell'app (`/public/locations`). Assente = la predefinita,
    # come prima: l'app di prima dell'aggiornamento non la manda.
    location_id: Optional[int] = None

    _start_aware = aware_start_validator()


class MoveIn(Schema):
    start: dt.datetime
    operator_id: Optional[int] = None
    # Colonna di PARTENZA del gesto in agenda: i servizi di quell'operatrice
    # passano a `operator_id`. Senza, la riassegnazione toccava sempre e solo i
    # servizi dell'operatrice principale, e trascinare in un'altra colonna il
    # gruppo di servizi affidato a una collega spostava quelli sbagliati.
    # Assente = l'operatrice principale, come prima.
    from_operator_id: Optional[int] = None
    force: bool = False

    _start_aware = aware_start_validator()


class MoveStayIn(MoveIn):
    """Come lo spostamento, per la visita e gli altri appuntamenti della sua permanenza."""


class SplitIn(Schema):
    """Stacca un servizio da un appuntamento multi-servizio e lo sposta altrove.

    `item_ids`: più servizi IN FILA da staccare insieme (con i loro
    aggiuntivi), come la parte di una collega trascinata in vista settimana.
    Il primo è `item_id`.
    """

    item_id: int
    item_ids: list[int] = Field(default_factory=list, max_length=MAX_ITEMS_PER_REQUEST)
    start: dt.datetime
    operator_id: Optional[int] = None
    force: bool = False

    _start_aware = aware_start_validator()


class RestoreIn(Schema):
    force: bool = False


class ClientMoveIn(Schema):
    start: dt.datetime

    _start_aware = aware_start_validator()


class ReasonIn(Schema):
    # Il motivo finisce in Appointment.cancel_reason, che è lungo 255: più in là
    # PostgreSQL rifiutava la scrittura e la richiesta moriva con un 500.
    reason: str = Field("", max_length=255)


class CancelIn(ReasonIn):
    # Annullamento chiesto dalla CLIENTE (al telefono, al banco) e registrato
    # dallo staff: valgono le sue regole, come dall'app. Sotto le ore minime la
    # caparra resta al salone e la disdetta conta come tardiva. L'app rifiuta
    # l'annullamento tardivo e manda la cliente dal salone: senza questo il
    # salone annullava sempre come se fosse colpa sua, e la penale non si
    # applicava mai.
    by_client: bool = False


class DepositCashedIn(Schema):
    """Caparra incassata: come è stata pagata (contanti, POS, bonifico) e, se serve, quanto.

    `amount` vuoto = la caparra chiesta dalle regole. Con un importo si registra
    quanto la cliente ha versato davvero, anche su un appuntamento che una
    caparra non la chiedeva.
    """

    method: str = Field("cash", max_length=20)
    amount: Optional[Decimal] = Field(None, gt=0, max_digits=10, decimal_places=2)


class AppointmentUpdateIn(Schema):
    items: Optional[list[ItemEditIn]] = Field(None, max_length=MAX_ITEMS_PER_REQUEST)
    note: Optional[str] = None
    # Come in creazione e spostamento: lo staff può andare oltre le regole.
    # Allungare un trattamento mentre accanto c'è un incastro forzato è un gesto
    # normale al banco, e senza questo l'agenda rispondeva «Orario non più
    # disponibile» a un trascinamento che deve solo scrivere.
    force: bool = False
    # `updated_at` della copia da cui parte chi scrive (AppointmentOut): se nel
    # frattempo la visita è cambiata la modifica risponde 412, anche forzando.
    # Il pannello rimasto aperto rimandava la lista vecchia e disfaceva gli
    # spostamenti e gli stacchi fatti intanto dalla griglia o da un'altra
    # postazione.
    expected_updated_at: Optional[dt.datetime] = None

    @field_validator("expected_updated_at")
    @classmethod
    def _expected_aware(cls, value):
        return value if value is None else _require_aware(value)


class PauseIn(Schema):
    operator_id: int
    start: dt.datetime
    # Una pausa di zero minuti (o negativa) arrivava fino al database e poi
    # occupava un intervallo vuoto che nessuna vista sapeva disegnare.
    duration_min: int = Field(..., ge=5, le=12 * 60)
    note: str = Field("", max_length=255)  # come sulla colonna del modello

    _start_aware = aware_start_validator()


class WaitlistIn(Schema):
    service_id: int
    operator_id: Optional[int] = None
    preference: str = "any"
    exact_days: list[int] = []
    exact_time: Optional[dt.time] = None
    # La sede in cui la cliente vuole venire (`/public/locations`). Assente =
    # qualsiasi sede, come prima: l'app di prima dell'aggiornamento non la manda.
    location_id: Optional[int] = None


# ---- Output ----------------------------------------------------------------


class ClientMiniOut(Schema):
    id: int
    full_name: str
    phone: str
    # In lista nera (clients.blacklist): lo staff la prenota dopo una conferma.
    blacklisted: bool = False


class ItemOut(Schema):
    id: int
    service_id: int
    service_name: str
    operator_id: int
    operator_name: str
    duration_min: int
    soak_min: int = 0
    price: Decimal
    order: int
    cabin_name: str = ""
    # L'operatrice l'ha scelta chi prenota (true) o il sistema con «prima
    # disponibile» (false); null = non si sa (visite di prima, sync, import).
    operator_requested: Optional[bool] = None


class GiftOut(Schema):
    """Gift card «a trattamento» attiva e pagata che copre un servizio dell'appuntamento.

    `kind`: gift (regalo) | prepaid (già pagato dalla cliente) | package (sedute
    di un pacchetto, `package_name`). `sessions_left` su `sessions_total` sono
    le sedute ancora da fare; `session_value` quanto scala la prossima.
    `covers_line`: paga la riga per intero, anche se costa più di quello che la
    carta vale (una seduta, il «servizio omaggio» della fedeltà).
    """

    gift_card_id: int
    code: str
    service_id: int
    service_name: str
    balance: Decimal
    from_name: str = ""
    kind: str = "gift"
    sessions_total: int = 1
    sessions_left: int = 1
    session_value: Decimal = Decimal("0.00")
    covers_line: bool = False
    package_name: str = ""
    expires_at: Optional[dt.datetime] = None


class AppointmentOut(Schema):
    id: int
    client: ClientMiniOut
    operator_id: int
    location_id: Optional[int] = None
    start: dt.datetime
    end: dt.datetime
    status: str
    deposit_status: str
    deposit_amount: Decimal
    # Quanto è già tornato alla cliente e quanto resta detraibile al checkout:
    # con un rimborso parziale i due numeri non coincidono con deposit_amount.
    deposit_refunded_amount: Decimal = Decimal("0.00")
    deposit_credit: Decimal = Decimal("0.00")
    deposit_due_at: Optional[dt.datetime] = None
    deposit_payment_link: str = ""
    total_duration_min: int
    total_price: Decimal
    note: str
    # Nota della cliente per il salone (app, assistente vocale): `note` resta la
    # nota interna dello staff.
    client_note: str = ""
    # «Nuova»: prima del giorno di questa visita la cliente in salone non c'era
    # mai stata (visite chiuse o passaggi al banco, la regola di `client_stats`).
    client_is_new: bool = False
    flexible: bool
    created_via: str
    cancel_reason: str
    cancelled_late: bool
    # Visita incassata tolta dall'agenda (`remove-from-agenda`): quando.
    removed_from_agenda_at: Optional[dt.datetime] = None
    auto_released: bool = False
    forced: bool = False
    # Conto unico: la vendita (di un'altra visita della cliente) che ha incassato anche questa.
    paid_in_sale_id: Optional[int] = None
    items: list[ItemOut]
    gifts: list[GiftOut] = []
    # Versione della visita: va rimandata in `expected_updated_at` del PUT.
    updated_at: Optional[dt.datetime] = None


class AppointmentHitOut(Schema):
    """Un appuntamento trovato dalla ricerca per cliente (`GET /appointments/search`).

    Quanto basta per riconoscerlo in un elenco e aprirlo in agenda: il
    dettaglio completo è `GET /appointments/{id}`.
    """

    id: int
    start: dt.datetime
    end: dt.datetime
    status: str
    client: ClientMiniOut
    operator_id: int
    operator_name: str
    # I servizi della visita, nell'ordine dell'agenda: «Manicure · Pedicure».
    services: list[str]
    # La sede della visita (null = senza sede): la ricerca è su tutte.
    location_id: int | None


class ClientOperatorOut(Schema):
    id: int
    name: str


class ClientServiceOut(Schema):
    service_id: int
    operator_id: int
    name: str
    # Vuoto se il salone non l'ha scritto: l'app in inglese usa allora `name`.
    name_en: str = ""
    duration_min: int
    price: Decimal


class ClientVisitLocationOut(Schema):
    """La sede di una visita come la vede la cliente: dove andare."""

    id: int
    name: str
    address: str = ""
    phone: str = ""


class ClientAppointmentOut(Schema):
    """L'appuntamento come lo vede la cliente nell'app (vedi `_client_appointment_out`).

    Niente nota interna, `forced`, `created_via` né motivo di annullamento: sono
    appunti e dati del salone. Sposta, annulla e prenota dall'app rispondevano
    con la scheda dello staff, e la nota scritta sulla cliente le arrivava nella
    risposta.
    """

    id: int
    start: dt.datetime
    end: dt.datetime
    status: str
    operator: ClientOperatorOut
    services: list[ClientServiceOut]
    total_price: Decimal
    deposit_status: str
    deposit_amount: Decimal
    deposit_due_at: Optional[dt.datetime] = None
    deposit_payment_link: str = ""
    auto_released: bool = False
    gifts: list[GiftOut] = []
    # La sede della visita (la principale per una visita senza sede), solo se
    # le sedi prenotabili online sono più di una: è allora che la web app la
    # mostra e la usa per «Indicazioni» e per il calendario. Con una sede sola
    # resta null e le schermate sono quelle di prima.
    location: Optional[ClientVisitLocationOut] = None
    # Dopo la prenotazione e lo spostamento: la conferma le arriva su WhatsApp.
    # Falso se i promemoria li ha spenti, se non usa WhatsApp, in un salone
    # dimostrativo o se la consegna dei messaggi non è accesa.
    confirmation_on_whatsapp: bool = False


class SplitOut(Schema):
    original: AppointmentOut
    created: AppointmentOut


class AssignmentOut(Schema):
    service_id: int
    operator_id: int


class PublicLocationOut(Schema):
    """Una sede in cui si prenota dall'app: nome, indirizzo, telefono e orari pubblici."""

    id: int
    name: str
    address: str = ""
    phone: str = ""
    is_default: bool = False
    # La Home della web app mostrava sempre gli orari del salone, anche per
    # una sede con orari suoi (Mare aperto la domenica, il Centro no): la
    # cliente leggeva «Dom chiuso» per la sede in cui aveva la visita.
    opening_hours_week: Optional[dict] = Field(
        None,
        description=(
            "Orari di apertura propri della sede, nel formato di `opening_hours_week` "
            "del branding pubblico ({\"0\": [[\"09:00\",\"13:00\"]], …}, 0 = lunedì); "
            "null = quelli del salone"
        ),
    )

    @staticmethod
    def resolve_opening_hours_week(obj):
        return location_opening_week(obj)


class SlotOut(Schema):
    start: str  # ISO 8601
    assignment: list[AssignmentOut]
    # Vero se l'orario non lascia buchi invendibili prima/dopo (adiacente a una
    # prenotazione o a un bordo del turno, oppure lascia spazio per un altro
    # servizio). La disponibilità cliente in modalità ottimizzata mostra solo questi.
    recommended: bool = True


class PauseOut(Schema):
    id: int
    operator_id: int
    operator_name: str
    start: dt.datetime
    duration_min: int
    note: str


class WaitlistOut(Schema):
    id: int
    client_id: int
    client_name: str
    service_id: int
    service_name: str
    service_name_en: str = ""
    operator_id: Optional[int] = None
    operator_name: Optional[str] = None
    preference: str
    exact_days: list[int]
    exact_time: Optional[dt.time] = None
    status: str
    # quando il salone l'ha contattata; null per chi aspetta
    contacted_at: Optional[dt.datetime] = None
    created_at: dt.datetime
    # null = qualsiasi sede (le iscrizioni di prima, o di un salone con una sede)
    location_id: Optional[int] = None
    location_name: Optional[str] = None


class MarginOut(Schema):
    revenue: Decimal
    supplier_cost: Decimal
    product_cost: Decimal
    labor_cost: Decimal
    margin: Decimal
    margin_pct: Decimal


class UndoIn(Schema):
    # Nessun id = l'ultima azione annullabile di chi sta chiedendo.
    entry_id: Optional[int] = None


class UndoOut(Schema):
    """Un gesto ancora annullabile, come lo mostra il tasto «torna indietro»."""

    id: int
    kind: str
    label: str
    created_at: dt.datetime
    expires_at: dt.datetime


class UndoResultOut(Schema):
    ok: bool = True
    label: str
    # Giorno da mostrare in agenda dopo l'annullamento: il gesto può aver
    # riportato l'appuntamento su un'altra data.
    date: Optional[str] = None
    appointment_ids: list[int] = []


# ---- Import da un altro gestionale (visite già mappate lato client, JSON) ----


class ImportItemIn(Schema):
    """Un servizio della visita importata: listino e operatrice sono già quelli del salone.

    Durata e prezzo NON hanno un tetto qui, come le righe dell'import clienti:
    un solo valore fuori misura farebbe fallire con un 422 l'intero blocco,
    senza dire quale riga. Li controlla `import_visits`, riga per riga.
    """

    service_id: int
    operator_id: int
    # Quella del file: lo stesso servizio dura di più o di meno da una cliente
    # all'altra, e il listino ne conosce una sola.
    duration_min: int
    price: Optional[Decimal] = None  # None = prezzo di listino


class ImportVisitIn(Schema):
    """Una visita del file: la cliente come è scritta lì, l'orario e i suoi servizi in fila."""

    first_name: str = ""
    last_name: str = ""
    phone: str = ""
    email: str = ""
    start: dt.datetime
    note: str = ""
    items: list[ImportItemIn] = Field(..., min_length=1, max_length=MAX_ITEMS_PER_REQUEST)

    _start_aware = aware_start_validator()


# Tetto per richiesta: ogni visita rivalida turni e sovrapposizioni con il lock
# del salone in mano. La modale del gestionale spezza già l'import in blocchi.
IMPORT_MAX_VISITS = 500


class AppointmentImportIn(Schema):
    visits: list[ImportVisitIn] = Field(max_length=IMPORT_MAX_VISITS)
    location_id: Optional[int] = None


class ImportRowIssueOut(Schema):
    row: int  # indice della visita dentro il blocco inviato
    reason: str
    client_id: Optional[int] = None  # la scheda coinvolta, quando ce n'è una


class AppointmentImportOut(Schema):
    """Esito dell'import: `duplicates` sono le visite che in agenda c'erano già."""

    created: int
    duplicates: int
    skipped: int
    clients_created: int
    errors: list[ImportRowIssueOut] = []
    warnings: list[ImportRowIssueOut] = []


class DayMoneyOut(Schema):
    """I soldi di un giorno dell'agenda (scheda sulla testata del giorno).

    `expected` = valore delle visite del giorno a prezzo d'agenda (no-show
    esclusi); `done` = quello delle visite concluse; `cash_in` = denaro entrato
    davvero quel giorno in tutto il salone, con la regola della cassa
    (`/api/sales/today-summary`); `to_collect` = quanto manca per le visite del
    giorno: le non chiuse meno la caparra già in cassa, più i saldi rimasti sui
    loro conti. `visits` e `closed` = quante visite, e quante concluse.
    """

    date: dt.date
    expected: Decimal
    done: Decimal
    cash_in: Decimal
    to_collect: Decimal
    visits: int
    closed: int


class AppointmentHistoryOut(Schema):
    """Una riga dello storico della visita (`GET /appointments/{id}/history`).

    È la riga del registro attività: `type` come nel feed dal vivo
    (`appointment.created`, `appointment.moved`, `deposit.paid`,
    `appointment.undone`, …), `summary` la frase già pronta, `actor_name` chi
    (vuoto per l'app, l'assistente e gli automatismi), `source` da dove è
    arrivata se non dalla dashboard (`treatwell`, `yourang`).
    """

    id: int
    type: str
    summary: str
    actor_name: str = ""
    created_at: dt.datetime
    source: str = ""


class MoveStayOut(Schema):
    """La visita spostata e gli id degli altri appuntamenti della permanenza spostati con lei."""

    appointment: AppointmentOut
    moved_ids: list[int]
