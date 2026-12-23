"""Automazioni che inviano un modello WhatsApp approvato su Yourang.

Fino a qui un'automazione era solo una regola: youty la mandava a Yourang
(`automation.updated`), ma dall'altra parte nessuno la eseguiva, e il salone
non aveva modo di scegliere quale messaggio partisse. Ora la regola porta il
modello (nome, lingua) e i campi di youty che ne riempiono i valori; il giro
`run` (comando `run_automations`, ogni 5 minuti) trova gli appuntamenti per cui
è il momento e invia il modello con l'API pubblica di Yourang, a nome del
salone (token OAuth della connessione, scope `whatsapp:write`).

Un messaggio per cliente e occasione: lo garantisce `AutomationSend`. Un
appuntamento annullato o spostato prima dell'invio non riceve il promemoria
vecchio, perché lo stato e l'orario si rileggono al momento di inviare.
"""

import datetime as dt
import logging

import httpx
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

from .models import Automation, AutomationSend

logger = logging.getLogger("youty.automations")


# Campi di youty che riempiono i valori di un modello: chiave → (it, en).
# Sono tutti dell'appuntamento o della cliente: gli eventi che inviano sono
# quelli dell'appuntamento (SENDING_EVENTS).
PARAMETER_FIELDS = {
    "first_name": ("Nome cliente", "Client first name"),
    "full_name": ("Nome e cognome cliente", "Client full name"),
    "date": ("Data appuntamento", "Appointment date"),
    "time": ("Ora appuntamento", "Appointment time"),
    "services": ("Servizi", "Services"),
    "operator": ("Operatrice", "Operator"),
    "salon": ("Nome del salone", "Salon name"),
    # La sede della visita (la principale per una visita senza sede): con più
    # sedi «Ti aspettiamo da {{salon}}» non diceva dove andare (rilievo #9).
    "location_name": ("Sede", "Location"),
    "location_address": ("Indirizzo della sede", "Location address"),
}

# I campi della sede si offrono solo ai saloni con più sedi: con una sola il
# costruttore resta quello di prima (un salone che lo vuole scrive l'indirizzo
# nel testo del modello, come ha sempre fatto). Un modello già salvato con
# questi campi continua a riceverli anche se le sedi tornano una.
LOCATION_FIELDS = ("location_name", "location_address")


def offered_fields(salon) -> list[dict]:
    """I campi che il costruttore propone per i valori di un modello (it, en).

    Con quelli della sede se una regola li usa già, anche se la sede è rimasta
    una: senza la loro voce il menu mostrava la prima, «Nome cliente», mentre il
    messaggio portava ancora l'indirizzo.
    """
    from apps.core.services import open_locations  # lazy, come i modelli dell'agenda

    many = open_locations(salon).count() > 1
    used = set().union(*salon.automations.values_list("template_parameters", flat=True))
    return [
        {"value": key, "label_it": it, "label_en": en}
        for key, (it, en) in PARAMETER_FIELDS.items()
        if many or key not in LOCATION_FIELDS or key in used
    ]


# Gli eventi per cui l'invio esiste. Gli altri restano regole senza modello:
# l'API rifiuta un modello su un evento che il giro non saprebbe eseguire,
# così il titolare non vede attiva un'automazione che non manda niente.
SENDING_EVENTS = (
    Automation.Event.APPOINTMENT_CREATED,
    Automation.Event.APPOINTMENT_UPCOMING,
    Automation.Event.VISIT_COMPLETED,
)

# Quanto indietro si recupera un invio che è già l'ora di fare: un giro
# saltato (deploy, riavvio) non perde i messaggi, ma un promemoria non parte
# ore dopo l'appuntamento. Il ringraziamento dopo la visita parte dalla
# visita CHIUSA, e al banco la si chiude spesso a fine giornata.
LOOKBACK = {
    Automation.Event.APPOINTMENT_CREATED: dt.timedelta(hours=2),
    Automation.Event.APPOINTMENT_UPCOMING: dt.timedelta(hours=2),
    Automation.Event.VISIT_COMPLETED: dt.timedelta(hours=24),
}
# Un promemoria per un giorno che deve ancora venire serve anche in ritardo:
# quello delle 10 della vigilia, col server fermo fino all'ora di pranzo, parte
# nel pomeriggio. Di sera no: si aspetta il mattino, se la visita è più tardi.
LATE_REMINDER = dt.timedelta(hours=24)
DAYTIME = (8, 21)  # ore del salone in cui parte un promemoria recuperato così
MAX_ATTEMPTS = 3
# Oltre questo tempo un invio ancora «in invio» è di un processo che non c'è
# più: una chiamata a Yourang dura al massimo qualche decina di secondi.
STALE_SENDING = dt.timedelta(minutes=5)


class TemplatesUnavailable(Exception):
    """I modelli non si possono leggere: il messaggio è per il titolare."""


# ---- Connessione e modelli ----------------------------------------------------


def _connection(salon):
    from apps.integrations.models import YourangConnection  # lazy: integrations importa automations

    # Anche in ERROR: è l'esito dell'ultima sync oraria, quasi sempre un guasto
    # passeggero (`sync_yourang`), e fermava i promemoria fino a quella dopo.
    # Chi ha scollegato (DISCONNECTED) resta fuori.
    status = YourangConnection.Status
    return YourangConnection.objects.filter(salon=salon, status__in=(status.CONNECTED, status.ERROR)).first()


def can_send(conn) -> bool:
    return conn is not None and "whatsapp:write" in (conn.scope or "").split()


def connection_state(salon) -> str:
    """`ok`, `not_connected`, `needs_reconnect` (collegato prima degli scope
    WhatsApp) o `unavailable` (scope non ancora abilitati su questo server)."""
    if not settings.YOURANG_WHATSAPP_SCOPES:
        return "unavailable"
    conn = _connection(salon)
    if conn is None:
        return "not_connected"
    return "ok" if can_send(conn) else "needs_reconnect"


def available_templates(salon) -> list[dict]:
    """I modelli approvati che l'API sa riempire, come li descrive Yourang."""
    from apps.integrations.client import YourangClient  # lazy

    state = connection_state(salon)
    if state != "ok":
        raise TemplatesUnavailable(state)
    try:
        rows = YourangClient(_connection(salon)).list_whatsapp_templates()
    except (httpx.HTTPError, RuntimeError) as exc:
        logger.warning("Modelli WhatsApp non letti per il salone %s: %s", salon.id, exc)
        raise TemplatesUnavailable("yourang_error") from exc
    return [row for row in rows if row.get("api_sendable", True)]


def apply_template(salon, payload: dict) -> str | None:
    """Controlla il modello scelto e completa `payload`; None se va bene, sennò l'errore.

    Senza modello azzera i campi del modello. Con il modello, lo cerca fra
    quelli approvati: un nome sbagliato o un numero di valori diverso da quello
    del modello partiva comunque e WhatsApp lo rifiutava, cliente per cliente.
    """
    name = str(payload.get("template_name") or "").strip()
    if not name:
        payload.update(
            template_name="", template_language="", template_category="",
            template_parameters=[], message_preview="",
        )
        return None
    if payload.get("event") not in SENDING_EVENTS:
        return "Il messaggio WhatsApp si può inviare solo per gli eventi dell'appuntamento"
    fields = payload.get("template_parameters") or []
    if not isinstance(fields, list) or any(f and f not in PARAMETER_FIELDS for f in fields):
        return "Valori del messaggio non validi"
    language = str(payload.get("template_language") or "").strip()
    try:
        templates = available_templates(salon)
    except TemplatesUnavailable:
        return "Impossibile leggere i modelli WhatsApp da Yourang: riprova tra poco"
    template = next(
        (t for t in templates if t.get("name") == name and t.get("language") == language), None
    )
    if template is None:
        return "Modello WhatsApp non trovato fra quelli approvati su Yourang"
    if not all(fields) or len(fields) != len(template.get("parameters") or []):
        return "Ogni valore del modello deve avere un campo"
    payload.update(
        template_name=name,
        template_language=language,
        template_category=str(template.get("category") or ""),
        template_parameters=fields,
        message_preview=str(template.get("body") or ""),
    )
    return None


# ---- Quando inviare -----------------------------------------------------------


def _signed_offset(automation: Automation) -> dt.timedelta:
    offset = dt.timedelta(**{automation.offset_unit: automation.offset_value})
    return -offset if automation.offset_direction == Automation.OffsetDirection.BEFORE else offset


def due_at(automation: Automation, appointment) -> dt.datetime:
    """L'istante in cui l'automazione scatta per questo appuntamento."""
    anchor = {
        Automation.Event.APPOINTMENT_CREATED: appointment.created_at,
        Automation.Event.APPOINTMENT_UPCOMING: appointment.start,
        Automation.Event.VISIT_COMPLETED: appointment.end,
    }[automation.event]
    offset = _signed_offset(automation)
    due = anchor + offset
    if not automation.send_time:
        return due
    # «1 giorno prima alle 10»: le 10 del giorno in cui cade l'anticipo (o il
    # ritardo). I giorni si contano sul calendario del salone, ore e minuti
    # sull'orologio. Prima si prendeva la prima volta che erano le 10 dopo «24
    # ore prima»: per ogni visita dalle 10 in poi il promemoria della vigilia
    # partiva il giorno stesso, un'ora prima della visita delle 11, e «1 giorno
    # dopo alle 10» ne saltava uno per ogni visita finita dopo le 10 (05-02
    # della revisione del 22/12/2026).
    by_days = automation.offset_unit == Automation.OffsetUnit.DAYS
    local = timezone.localtime(anchor) + offset if by_days else timezone.localtime(due)
    at = local.replace(
        hour=automation.send_time.hour, minute=automation.send_time.minute, second=0, microsecond=0,
    )
    one_day = dt.timedelta(days=1)
    if automation.event == Automation.Event.APPOINTMENT_UPCOMING and offset <= dt.timedelta(0):
        # Mai a visita cominciata: «1 ora prima alle 10», per una visita alle
        # 9, sono le 10 del giorno prima.
        return at if at < anchor else at - one_day
    # Dopo un evento, mai prima dell'evento stesso; con un ritardo in ore o
    # minuti, mai prima che sia passato.
    earliest = anchor if by_days and offset >= dt.timedelta(0) else due
    return at if at >= earliest else at + one_day


def _still_useful(appointment, due: dt.datetime, now: dt.datetime) -> bool:
    """Un promemoria perso da ore serve ancora? Sì, di giorno, se la visita è di un altro giorno.

    E se era già così quando doveva partire: chi ha prenotato o spostato
    mezz'ora fa per domani lo sa già, e lo riceverebbe insieme alla conferma.
    """
    start_day, due_day = timezone.localdate(appointment.start), timezone.localdate(due)
    first, last = DAYTIME
    return start_day > due_day and appointment.updated_at <= due and first <= timezone.localtime(now).hour < last


def _candidates(automation: Automation, now: dt.datetime):
    """Appuntamenti per cui l'automazione scatta ora, riletti uno per uno prima di inviare.

    Prima una finestra larga, poi l'ora precisa con `due_at`.
    """
    from apps.agenda.models import Appointment  # lazy
    from apps.agenda.services.messages import confirmed_elsewhere  # lazy

    upcoming = automation.event == Automation.Event.APPOINTMENT_UPCOMING
    on_time = LOOKBACK[automation.event]
    lookback = LATE_REMINDER if upcoming else on_time
    delta = _signed_offset(automation)
    # L'orario fisso (`send_time`) sposta l'invio fino a un giorno prima o dopo;
    # le ore in più coprono la durata della visita e il cambio dell'ora.
    slack = dt.timedelta(days=1, hours=2)
    lo, hi = now - lookback - delta - slack, now - delta + slack
    qs = Appointment.objects.filter(
        salon_id=automation.salon_id, removed_from_agenda_at__isnull=True
    ).select_related("client__contact_client", "operator", "salon", "location")
    if automation.event == Automation.Event.APPOINTMENT_CREATED:
        # Non chi la conferma l'ha già avuta da un altro sistema: importare
        # un'agenda scriveva «nuovo appuntamento» a tutte le clienti.
        qs = (
            qs.filter(created_at__range=(lo, hi))
            .exclude(status__in=Appointment.INACTIVE_STATUSES)
            .exclude(confirmed_elsewhere())
        )
    elif upcoming:
        qs = qs.filter(start__range=(lo, hi), status__in=Appointment.OPEN_STATUSES)
    else:
        qs = qs.filter(
            start__range=(lo - slack, hi), status=Appointment.Status.CLOSED
        ).prefetch_related("items")  # la fine della visita è la somma delle sue voci
    # Mai prima che l'automazione esistesse: crearne una non deve scrivere
    # alle clienti delle ore passate.
    since = max(now - lookback, automation.created_at)

    def ready(appointment) -> bool:
        due = due_at(automation, appointment)
        if not since <= due <= now:
            return False
        # Il promemoria recuperato in ritardo (cron fermo, deploy) non parte più
        # a visita cominciata: «ti aspettiamo alle 10:28» arrivava alle 11, a
        # chi era già in cabina (05-13 della revisione del 22/12/2026).
        if upcoming and due < appointment.start <= now:
            return False
        # Prenotata quando il promemoria doveva già essere partito: lo riceveva
        # insieme alla conferma (n. 5 della revisione del 23/12/2026). Non le
        # visite importate, che la cliente ha preso settimane fa.
        if upcoming and appointment.created_at > due and appointment.created_via != Appointment.CreatedVia.IMPORT:
            return False
        return now - due <= on_time or _still_useful(appointment, due, now)

    waiting = {a.pk: send_key(automation, a) for a in qs if ready(a)}
    # Chi è già stata servita nei giri di prima si salta in blocco.
    handled = set(
        AutomationSend.objects.filter(automation=automation, key__in=waiting.values())
        .exclude(_to_retry())
        .values_list("key", flat=True)
    )
    for pk, key in waiting.items():
        if key in handled:
            continue
        # Riletta adesso, con gli stessi filtri: con quaranta promemoria e
        # Yourang lento il giro dura minuti, e la visita annullata o spostata
        # nel frattempo riceveva lo stesso «ti aspettiamo» (05-12 della
        # revisione del 22/12/2026).
        appointment = qs.filter(pk=pk).first()
        if appointment is not None and ready(appointment):
            yield appointment


def send_key(automation: Automation, appointment) -> str:
    if automation.event == Automation.Event.APPOINTMENT_UPCOMING:
        # L'orario fa parte dell'occasione: spostato l'appuntamento, il
        # promemoria del nuovo orario è un altro messaggio.
        return f"appt:{appointment.id}:{appointment.start:%Y%m%d%H%M}"
    return f"appt:{appointment.id}"


# ---- Chi lo riceve e con che valori ------------------------------------------


def skip_reason(automation: Automation, client) -> str:
    """Perché questa cliente non deve ricevere il messaggio ("" = la riceve).

    Chi non ha un numero suo (la bambina) riceve a quello di chi la
    rappresenta, come conferme e link della caparra: qui si guardava solo il
    suo telefono e il promemoria era «nessun numero WhatsApp» (05-10 della
    revisione del 22/12/2026). Il numero però è dell'altra persona: se lei non
    usa WhatsApp, o ha spento quei messaggi, non li riceve nemmeno per conto di
    un'altra.
    """
    from apps.clients.services import client_facts  # lazy
    from common.conditions import evaluate
    from common.phone import is_real_number, normalize_phone

    if not client.is_active:
        return "cliente archiviata"
    people = [client] if client.phone or client.contact_client is None else [client, client.contact_client]
    phone = normalize_phone(client.contact_phone)
    if not all(p.wa for p in people) or not phone or not is_real_number(phone):
        return "nessun numero WhatsApp"
    if not all(p.whatsapp_reminders for p in people):
        return "messaggi WhatsApp disattivati dalla cliente"
    if automation.template_category == "MARKETING":
        from apps.consents.preferences import channel_allowed  # lazy

        if not all((p.consents or {}).get("marketing") for p in people):
            return "nessun consenso marketing"
        # Il consenso principale c'è, ma la cliente può aver spento WhatsApp
        # per il marketing (apps.consents): senza preferenze registrate il
        # canale segue il consenso principale, come sempre.
        if not all(channel_allowed(p, "whatsapp") for p in people):
            return "marketing su WhatsApp revocato dalla cliente"
    if not evaluate(automation.conditions, client_facts(client)):
        return "condizioni non soddisfatte"
    return ""


def parameter_values(automation: Automation, appointment) -> list[str]:
    from apps.agenda.services.messages import visit_location  # lazy, come i modelli dell'agenda

    client = appointment.client
    english = client.lang == "en"
    start = timezone.localtime(appointment.start)
    items = appointment.items.select_related("service").order_by("order")
    services = ", ".join(
        dict.fromkeys(
            (item.service.name_en if english and item.service.name_en else item.service.name_it)
            for item in items
        )
    )
    values = {
        "first_name": client.first_name,
        "full_name": f"{client.first_name} {client.last_name}".strip(),
        "date": f"{start:%d/%m/%Y}",
        "time": f"{start:%H:%M}",
        "services": services,
        "operator": appointment.operator.first_name,
        "salon": appointment.salon.name,
    }
    if {"location_name", "location_address"} & set(automation.template_parameters):
        place = visit_location(appointment)
        values["location_name"] = place.name if place else ""
        values["location_address"] = place.address if place else ""
    # WhatsApp rifiuta un valore vuoto: un trattino è meglio di nessun messaggio.
    return [values.get(field) or "-" for field in automation.template_parameters]


# ---- Il giro -----------------------------------------------------------------


def _to_retry() -> Q:
    """Gli invii da riprendere, finché restano tentativi: falliti, o rimasti «in invio».

    Un deploy che fermava il container fra la presa in carico e la risposta di
    Yourang lasciava la riga «in invio» per sempre, e quel promemoria non
    partiva più (05-11 della revisione del 22/12/2026). Riprenderla è innocuo:
    la chiave di idempotenza è la stessa, e se il messaggio era già partito
    Yourang non ne manda un secondo.
    """
    status = AutomationSend.Status
    stale = Q(status=status.SENDING, updated_at__lt=timezone.now() - STALE_SENDING)
    return Q(attempts__lt=MAX_ATTEMPTS) & (Q(status=status.FAILED) | stale)


def _claim(automation: Automation, appointment, key: str) -> AutomationSend | None:
    """La riga di questo invio, presa in carico; None se è già fatto o di un altro giro.

    Il tentativo si conta qui, non a invio finito: un processo che muore ogni
    volta sullo stesso messaggio non lo ritenta all'infinito.
    """
    try:
        # Il savepoint tiene in piedi la transazione intorno quando la riga c'è già.
        with transaction.atomic():
            return AutomationSend.objects.create(
                automation=automation, client=appointment.client, appointment=appointment, key=key,
                attempts=1,
            )
    except IntegrityError:
        pass
    # Ritento: la prende chi la riporta «in invio», gli altri giri non la trovano più.
    rows = AutomationSend.objects.filter(automation=automation, key=key)
    claimed = rows.filter(_to_retry()).update(
        status=AutomationSend.Status.SENDING, attempts=F("attempts") + 1, updated_at=timezone.now()
    )
    return rows.get() if claimed else None


# Un 4xx non cambia ritentando (modello rifiutato, numero non valido), tranne
# il limite di frequenza e l'accesso: un token appena sostituito da un
# ricollegamento risponde 401, e al giro dopo quello nuovo funziona.
_RETRY_STATUSES = (401, 403, 429)


def _error_text(exc: Exception) -> tuple[str, bool]:
    """(testo dell'errore, si può ritentare?)."""
    if isinstance(exc, httpx.HTTPStatusError):
        response = exc.response
        try:
            error = response.json().get("error")
        except (ValueError, AttributeError):
            error = None
        # Le API di Yourang danno un oggetto con il motivo, il servizio dei
        # token (standard OAuth) solo una parola: leggerla come oggetto era un
        # errore interno, e chiudeva il messaggio al primo tentativo.
        details = error.get("details") if isinstance(error, dict) else None
        reason = details.get("reason") if isinstance(details, dict) else error if isinstance(error, str) else None
        status = response.status_code
        return reason or f"HTTP {status}", status >= 500 or status in _RETRY_STATUSES
    return str(exc) or exc.__class__.__name__, True


def _log_failure(automation: Automation, appointment, error: str) -> None:
    """Un messaggio che non partirà più: il salone lo legge nel registro attività."""
    from apps.core.services import log_activity  # lazy

    log_activity(
        automation.salon,
        "automation.send_failed",
        f"WhatsApp non inviato ({automation.name}) a {appointment.client.first_name}: {error}"[:255],
        location=appointment.location_id,
        payload={"automation_id": automation.id, "appointment_id": appointment.id},
    )


def _send(client_api, automation: Automation, appointment, send: AutomationSend) -> None:
    from apps.integrations.client import TokenError  # lazy: integrations importa automations
    from common.phone import normalize_phone

    reason = skip_reason(automation, appointment.client)
    if reason:
        send.status, send.error = AutomationSend.Status.SKIPPED, reason
        send.save(update_fields=["status", "error", "updated_at"])
        return
    try:
        client_api.send_whatsapp_template(
            normalize_phone(appointment.client.contact_phone),
            automation.template_name,
            automation.template_language,
            parameter_values(automation, appointment),
            idempotency_key=f"youty-automation-send-{send.pk}",
        )
    except TokenError:
        raise  # la richiesta non è mai partita: non è questo messaggio ad aver fallito
    except (httpx.HTTPError, RuntimeError) as exc:
        error, retry = _error_text(exc)
        send.status, send.error = AutomationSend.Status.FAILED, error[:300]
        if not retry:
            send.attempts = MAX_ATTEMPTS
        send.save(update_fields=["status", "error", "attempts", "updated_at"])
        if send.attempts >= MAX_ATTEMPTS:
            _log_failure(automation, appointment, error)
        return
    send.status, send.error = AutomationSend.Status.SENT, ""
    send.save(update_fields=["status", "error", "updated_at"])


def _put_off(automation: Automation, appointment, send: AutomationSend, reason: str) -> None:
    """Yourang non dà un token valido: il messaggio torna in attesa, senza contare il tentativo.

    Con tre tentativi in un quarto d'ora un guasto del servizio dei token
    bruciava tutti i promemoria del mattino. Al giro dopo si riprova, finché il
    messaggio ha senso (LOOKBACK). Il salone lo legge una volta sola.
    """
    from apps.core.services import log_activity  # lazy

    if not send.error:
        log_activity(
            automation.salon,
            "automation.send_failed",
            f"WhatsApp in attesa ({automation.name}): {reason}"[:255],
            location=appointment.location_id,
            payload={"automation_id": automation.id, "appointment_id": appointment.id},
        )
    send.status, send.error = AutomationSend.Status.FAILED, reason[:300]
    send.attempts -= 1
    send.save(update_fields=["status", "error", "attempts", "updated_at"])


def run(now: dt.datetime | None = None) -> dict:
    """Invia i messaggi di cui è l'ora, per tutte le automazioni attive con un modello."""
    from apps.integrations.client import TokenError, YourangClient  # lazy

    now = now or timezone.now()
    counts = {"sent": 0, "failed": 0, "skipped": 0}
    # Un salone dimostrativo non scrive a nessuno: le sue clienti sono
    # inventate, ma chi prova la demo può collegare Yourang e scrivere il suo
    # numero, o quello di un'altra persona, su una scheda (core.services.emit_event).
    automations = (
        Automation.objects.filter(active=True, event__in=SENDING_EVENTS, salon__is_demo=False)
        .exclude(template_name="")
        .select_related("salon")
    )
    for automation in automations:
        conn = _connection(automation.salon)
        if not can_send(conn):
            continue
        with YourangClient(conn) as client_api:
            for appointment in _candidates(automation, now):
                send = _claim(automation, appointment, send_key(automation, appointment))
                if send is None:
                    continue
                try:
                    _send(client_api, automation, appointment, send)
                except TokenError as exc:
                    logger.warning("Automazione %s rimandata: %s", automation.id, exc)
                    _put_off(automation, appointment, send, str(exc))
                    counts["failed"] += 1
                    break  # senza accesso non partirebbe nemmeno il resto del giro
                except Exception:  # noqa: BLE001 - una cliente non deve fermare il giro
                    logger.exception("Invio automazione %s non riuscito", automation.id)
                    AutomationSend.objects.filter(pk=send.pk).update(
                        status=AutomationSend.Status.FAILED, attempts=MAX_ATTEMPTS,
                        error="errore interno",
                    )
                    _log_failure(automation, appointment, "errore interno")
                    counts["failed"] += 1
                    continue
                counts[send.status] += 1
    return counts
