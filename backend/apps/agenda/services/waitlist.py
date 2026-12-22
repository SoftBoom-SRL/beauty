"""Lista d'attesa: iscrizione dall'app, uscita, e la cliente contattata dal salone.

Gli annunci degli orari liberati per chi è in lista stanno in `freed_slots`.
"""

from ninja.errors import HttpError

from apps.core.services import emit_event, log_activity

from ..models import WaitlistEntry
from .addons import ADDON_ALONE_MESSAGE
from .occupancy import _bookable_service


def mark_contacted(salon, entry: WaitlistEntry, *, actor=None) -> WaitlistEntry:
    entry.status = WaitlistEntry.Status.CONTACTED
    entry.save(update_fields=["status"])
    log_activity(
        salon,
        "waitlist.contacted",
        f"{entry.client.full_name} contattata dalla lista d'attesa",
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
