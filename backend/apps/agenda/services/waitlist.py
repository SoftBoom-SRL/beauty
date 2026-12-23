"""Lista d'attesa: iscrizione dall'app, uscita, e la cliente contattata dal salone.

Gli annunci degli orari liberati per chi è in lista stanno in `freed_slots`.
"""

import datetime as dt

from django.db.models import Exists, OuterRef, Q, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.services import default_location, emit_event, log_activity

from ..models import Appointment, AppointmentService, WaitlistEntry
from .addons import ADDON_ALONE_MESSAGE
from .occupancy import _bookable_service

# Per quanto chi è stata contattata resta nell'elenco della reception: il tempo di
# richiamare per dire di sì. Il pannello lo scrive in fondo («due settimane»).
CONTACTED_DAYS = 14


def still_waiting(salon, *statuses):
    """Le iscrizioni in quegli stati di chi il posto non l'ha ancora preso.

    Prenotato il taglio che aspettava, Anna restava in elenco al banco e a lei
    si continuavano a proporre i posti liberati (01-03 della revisione del
    22/12/2026). Si guarda l'agenda invece di segnare l'iscrizione: la visita
    nasce al banco, dall'app, dall'assistente, da Yourang o da Treatwell, e se
    viene annullata (o tolta con «Indietro») Anna torna in lista da sola.

    Il posto preso è uno di quelli che l'annuncio le avrebbe proposto
    (`freed_slots._emit_freed_slot`): quel servizio, con l'operatrice e nella
    sede che ha chiesto. Conta solo una visita nata DOPO l'iscrizione: chi ha
    già il taglio del 20 e si mette in lista spera in un posto prima. Il servizio
    staccato in una visita a parte è ancora quello di prima (`booked_at`): Anna
    spariva dalla lista perché la reception le aveva spostato la manicure (n. 4
    della revisione del 23/12/2026).
    """
    main = default_location(salon)  # la sede di una visita senza sede, come in `messages.visit_location`
    taken = (
        AppointmentService.objects.exclude(appointment__status=Appointment.Status.CANCELLED)
        .annotate(
            place=Coalesce("appointment__location_id", Value(main.id if main else 0)),
            booked=Coalesce("appointment__booked_at", "appointment__created_at"),
        )
        .filter(
            appointment__client_id=OuterRef("client_id"),
            booked__gte=OuterRef("created_at"),
            service_id=OuterRef("service_id"),
            # operatrice o sede non chieste: vanno bene quelle della visita
            operator_id=Coalesce(OuterRef("operator_id"), "operator_id"),
            place=Coalesce(OuterRef("location_id"), "place"),
        )
    )
    return WaitlistEntry.objects.filter(~Exists(taken), salon=salon, status__in=statuses)


def desk_list(salon):
    """L'elenco della reception: chi aspetta, e chi è stata contattata da poco.

    Segnata «Contattata», Noemi non c'era più alla riapertura della lista: se
    richiamava per confermare non la si poteva proporre da lì, e a un clic
    sbagliato non c'era rimedio (09-14 della revisione del 22/12/2026).
    """
    status = WaitlistEntry.Status
    recent = timezone.now() - dt.timedelta(days=CONTACTED_DAYS)
    return still_waiting(salon, status.ACTIVE, status.CONTACTED).filter(
        Q(status=status.ACTIVE) | Q(contacted_at__gte=recent)
    )


def mark_contacted(salon, entry: WaitlistEntry, *, actor=None) -> WaitlistEntry:
    entry.status = WaitlistEntry.Status.CONTACTED
    entry.contacted_at = timezone.now()
    entry.save(update_fields=["status", "contacted_at"])
    log_activity(
        salon,
        "waitlist.contacted",
        f"{entry.client.full_name} contattata dalla lista d'attesa",
        actor=actor,
        location=entry.location_id,
        payload={"entry_id": entry.id},
    )
    return entry


def mark_waiting(salon, entry: WaitlistEntry, *, actor=None) -> WaitlistEntry:
    """La cliente contattata torna in attesa, e a ricevere gli annunci dei posti liberati:
    quello proposto non le andava bene, o si era segnata la persona sbagliata."""
    if entry.status == WaitlistEntry.Status.ACTIVE:
        return entry
    entry.status = WaitlistEntry.Status.ACTIVE
    entry.contacted_at = None
    entry.save(update_fields=["status", "contacted_at"])
    log_activity(
        salon,
        "waitlist.waiting",
        f"{entry.client.full_name} di nuovo in lista d'attesa",
        actor=actor,
        location=entry.location_id,
        payload={"entry_id": entry.id},
    )
    return entry


def join_waitlist(
    salon, client, service, operator, *, preference: str, exact_days: list, exact_time, location=None
) -> WaitlistEntry:
    """Iscrive la cliente (dall'app) per quel servizio; 400 se preferenza o giorni non vanno.

    Non per un aggiuntivo (422): da solo non si prenota, e lo slot che gli
    annunceremmo non lo potrebbe prendere. `location`: la sede scelta (già
    controllata con `availability.booking_location`); None = qualsiasi sede.
    Un servizio che in quella sede non si prenota è il 400 della prenotazione
    dalla web app (`occupancy._bookable_service`): l'iscrizione nasceva lo
    stesso e non riceveva mai un posto.
    """
    if service.is_addon:
        raise HttpError(422, ADDON_ALONE_MESSAGE)
    if location is not None:
        _bookable_service(salon, service.id, location=location)
    if preference not in WaitlistEntry.Preference.values:
        raise HttpError(400, "Preferenza non valida")
    if any(not isinstance(d, int) or d < 0 or d > 6 for d in exact_days):
        raise HttpError(400, "Giorni non validi (attesi 0=lunedì … 6=domenica)")

    entry = WaitlistEntry.objects.create(
        salon=salon,
        client=client,
        service=service,
        operator=operator,
        preference=preference,
        exact_days=exact_days,
        exact_time=exact_time,
        location=location,
    )
    log_activity(
        salon,
        "waitlist.created",
        f"{client.full_name} in lista d'attesa per {service.name_it}",
        location=entry.location_id,
        payload={"entry_id": entry.id},
    )
    return entry


def leave_waitlist(salon, client, entry: WaitlistEntry) -> None:
    entry_id = entry.id  # dopo il delete l'istanza non ha più id
    service_name = entry.service.name_it
    entry.delete()
    # L'iscrizione spariva senza lasciare traccia: l'operatrice che aveva appena
    # visto la cliente in lista non capiva più perché non ci fosse.
    log_activity(
        salon,
        "waitlist.deleted",
        f"{client.full_name} si è tolta dalla lista d'attesa per {service_name}",
        location=entry.location_id,
        payload={"entry_id": entry_id, "client_id": client.id},
    )
    emit_event(
        salon,
        "waitlist.deleted",
        {"entry_id": entry_id, "client_id": client.id, "service_name": service_name},
    )
