"""Rotte della web app cliente (`/client/...`) e la disponibilità pubblica (`/public/...`).

Le rotte dell'app rispondono con la scheda della CLIENTE (`_client_appointment_out`):
con quella dello staff le arrivavano la nota interna scritta su di lei
(«cliente morosa…»), `forced`, `created_via` e il motivo di annullamento.

Sede: ricerca e prenotazione prendono `location_id` facoltativo (la sede
scelta dalla cliente, `/public/locations`); senza, la predefinita come prima.
Lo spostamento resta sulla sede della visita.
"""

from django.conf import settings
from django.utils import timezone
from ninja import Router
from ninja.errors import HttpError

from apps.core.services import get_salon_by_slug, online_locations
from common import ratelimit
from common.auth import client_auth
from common.schemas import OkOut
from common.utils import salon_get

from ..models import Appointment, WaitlistEntry
from ..presenters import _client_appointment_out, _waitlist_out, client_main_place, gift_index
from ..schemas import (
    ClientAppointmentCreateIn,
    ClientAppointmentOut,
    ClientMoveIn,
    PublicLocationOut,
    SlotOut,
    WaitlistIn,
    WaitlistOut,
)
# `appointments` è anche il nome dei queryset e `availability` quello di una
# vista: i due moduli dei servizi si importano col suffisso.
from ..services import app_booking, deposit_holds, messages, transitions, waitlist
from ..services import appointments as appointment_services
from ..services import availability as availability_services
from .params import _parse_day, _parse_items_param

router = Router()


def _confirmed(ctx, appointment) -> dict:
    """La visita appena prenotata o spostata, e se la conferma parte su WhatsApp."""
    return {
        **_client_appointment_out(
            appointment, gift_index(ctx.salon, [ctx.client.id]), client_main_place(ctx.salon)
        ),
        "confirmation_on_whatsapp": messages.reach_the_client(ctx.salon, ctx.client),
    }


@router.get("/client/appointments", auth=client_auth)
def client_appointments(request):
    """Appuntamenti del cliente: futuri (attivi) e passati, in forma compatta.

    Con più sedi prenotabili online ogni visita porta `location` (la sua sede,
    la principale se non ne ha); con una sola `location` è null."""
    ctx = request.auth
    now = timezone.now()
    deposit_holds.process_deposit_holds(ctx.salon)
    appointments = list(
        Appointment.objects.filter(salon=ctx.salon, client=ctx.client)
        .select_related("operator", "location")
        .prefetch_related("items__service")
        .order_by("start")
    )
    gifts = gift_index(ctx.salon, [ctx.client.id])
    main = client_main_place(ctx.salon)
    upcoming = [
        _client_appointment_out(a, gifts, main)
        for a in appointments
        if a.start >= now and a.status in Appointment.OPEN_STATUSES
    ]
    past = [
        _client_appointment_out(a, gifts, main)
        for a in reversed(appointments)
        if a.start < now or a.status not in Appointment.OPEN_STATUSES
    ]
    return {"upcoming": upcoming, "past": past}


@router.get("/client/availability", auth=client_auth, response=list[SlotOut])
def client_availability(
    request, date: str, items: str = "", exclude_appointment_id: int = None, location_id: int = None
):
    """Disponibilità per il cliente. `exclude_appointment_id` (solo un proprio
    appuntamento) serve allo spostamento: l'appuntamento che si sta spostando
    non deve contare come occupato, e il piano viene dalla visita stessa
    (`items` si ignora).

    `location_id`: la sede scelta (vedi `/public/locations`); senza, la
    predefinita. Nello spostamento si ignora: si cerca sulla sede della visita."""
    ctx = request.auth
    exclude = None
    keep_service_ids = ()
    if exclude_appointment_id:
        moving = salon_get(Appointment, ctx, exclude_appointment_id, client=ctx.client)
        exclude = moving.id
        parsed, keep_service_ids = availability_services._visit_plan(moving)
        # Si cerca sulla sede dove la visita è già fissata.
        location = availability_services._client_move_location(ctx.salon, moving)
        if len(availability_services._unbookable_operator_ids(ctx.salon, parsed, location)) > 1:
            raise HttpError(400, availability_services.CLIENT_MOVE_NEEDS_SALON_MESSAGE)
    else:
        parsed = _parse_items_param(items)
        location = availability_services.booking_location(ctx.salon, location_id)
    slots = availability_services.get_free_slots(
        ctx.salon,
        _parse_day(date),
        parsed,
        location,
        exclude_appointment_id=exclude,
        keep_service_ids=keep_service_ids,
    )
    return availability_services.smart_slots(ctx.salon, slots)


# Richieste di disponibilità pubbliche per IP e per ora: una ricerca costa
# decine di interrogazioni al database, e l'endpoint è senza autenticazione.
PUBLIC_AVAILABILITY_MAX_PER_WINDOW = 120
PUBLIC_AVAILABILITY_WINDOW_SECONDS = 3600


@router.get("/public/availability", response=list[SlotOut])
def public_availability(request, salon: str, date: str, items: str, location_id: int = None):
    """Disponibilità pubblica (no auth): solo orari liberi, salone per slug.

    `location_id`: la sede scelta (vedi `/public/locations`); senza, la predefinita."""
    parsed = _parse_items_param(items)
    s = get_salon_by_slug(salon)
    ratelimit.enforce_public(
        request, s, "avail", PUBLIC_AVAILABILITY_MAX_PER_WINDOW, PUBLIC_AVAILABILITY_WINDOW_SECONDS
    )
    # Stessa sede della prenotazione: cercando su tutte e prenotando sulla
    # predefinita, l'app mostrava orari che poi rifiutava con un 409.
    location = availability_services.booking_location(s, location_id)
    return availability_services.smart_slots(
        s,
        availability_services.get_free_slots(s, _parse_day(date), parsed, location),
    )


# Le sedi pubbliche: due query leggere, ma senza autenticazione come listino,
# operatrici e orari, e come loro con un tetto per IP (rilievo #22). La web app
# le legge a ogni apertura di Home, Prenotazioni e prenotazione: 120 ogni 5
# minuti, come le operatrici pubbliche.
PUBLIC_LOCATIONS_MAX_PER_WINDOW = 120
PUBLIC_LOCATIONS_WINDOW_SECONDS = 300


@router.get("/public/locations", response=list[PublicLocationOut])
def public_locations(request, salon: str):
    """Sedi del salone in cui si prenota dall'app (no auth): la predefinita per prima.

    Sono la predefinita e le sedi che il titolare ha reso prenotabili online
    (`bookable_online`, spento di serie). Con più di una la web app chiede
    «Scegli la sede» e passa `location_id` a operatrici, disponibilità e
    prenotazione; con una sola il passo non c'è e si prenota nella predefinita.
    Nome, indirizzo e telefono sono quelli che il salone mostra già al pubblico;
    `opening_hours_week` sono gli orari propri della sede (null = quelli del
    salone, nel branding pubblico), che la Home della web app mostra.
    """
    s = get_salon_by_slug(salon)
    ratelimit.enforce_public(
        request, s, "locations", PUBLIC_LOCATIONS_MAX_PER_WINDOW, PUBLIC_LOCATIONS_WINDOW_SECONDS
    )
    return online_locations(s)


@router.post("/client/appointments", auth=client_auth, response=ClientAppointmentOut)
def client_create_appointment(request, data: ClientAppointmentCreateIn):
    """Prenotazione dall'app: mai nel passato, solo servizi attivi, sulla sede
    scelta dalla cliente (`location_id`; senza, la predefinita del salone),
    mai nella posa di un'altra cliente nemmeno con la stilista scelta.

    `client_note` (facoltativa, al massimo 500 caratteri) è la nota della
    cliente per il salone: lo staff la vede accanto alla sua nota interna.
    Una cliente in lista nera riceve 403 «Per prenotare contatta il salone».

    `request_key` (facoltativa): la stessa richiesta con la stessa chiave non
    prenota due volte, ritorna la visita già creata (con la nota dell'ultimo
    invio); 409 se la visita intanto è stata annullata o se il resto del corpo è
    un altro."""
    ctx = request.auth
    from apps.clients.blacklist import ensure_can_self_book  # lazy

    ensure_can_self_book(ctx.client)
    return _confirmed(ctx, app_booking.book_from_app(ctx.salon, ctx.client, data))


@router.post(
    "/client/appointments/{int:appointment_id}/move", auth=client_auth, response=ClientAppointmentOut
)
def client_move_appointment(request, appointment_id: int, data: ClientMoveIn):
    ctx = request.auth
    appointment = salon_get(Appointment, ctx, appointment_id, client=ctx.client)
    if not transitions.client_notice_ok(appointment):
        raise HttpError(
            400,
            "Spostamento non consentito a meno di "
            f"{settings.CLIENT_MOVE_CANCEL_MIN_HOURS} ore dall'appuntamento: "
            "contatta il salone",
        )
    operator, from_operator = availability_services._client_move_reassignment(
        ctx.salon, appointment, data.start
    )
    appointment = appointment_services.move_appointment(
        appointment, data.start, operator=operator, from_operator=from_operator, allow_past=False,
        location=availability_services._client_move_location(ctx.salon, appointment),
    )
    return _confirmed(ctx, appointment)


@router.post(
    "/client/appointments/{int:appointment_id}/cancel", auth=client_auth, response=ClientAppointmentOut
)
def client_cancel_appointment(request, appointment_id: int):
    ctx = request.auth
    appointment = salon_get(Appointment, ctx, appointment_id, client=ctx.client)
    if not transitions.client_notice_ok(appointment):
        raise HttpError(400, "Annullamento non consentito: contatta il salone")
    appointment = transitions.cancel_appointment(appointment, by_client=True)
    return _client_appointment_out(
        appointment, gift_index(ctx.salon, [ctx.client.id]), client_main_place(ctx.salon)
    )


@router.get("/client/waitlist", auth=client_auth, response=list[WaitlistOut])
def client_list_waitlist(request):
    """Le attese ancora aperte della cliente: quelle per cui ha poi prenotato non ci sono più."""
    ctx = request.auth
    entries = (
        waitlist.still_waiting(ctx.salon, WaitlistEntry.Status.ACTIVE, WaitlistEntry.Status.CONTACTED)
        .filter(client=ctx.client)
        .select_related("client", "service", "operator", "location")
        .order_by("created_at")
    )
    return [_waitlist_out(e) for e in entries]


@router.post("/client/waitlist", auth=client_auth, response=WaitlistOut)
def client_create_waitlist(request, data: WaitlistIn):
    """Iscrizione alla lista d'attesa. Una cliente in lista nera riceve 403
    «Per prenotare contatta il salone», come per la prenotazione.

    `location_id` (facoltativo): la sede in cui la cliente vuole venire, una di
    `/public/locations` (come per prenotare: un'altra sede del salone → 400,
    di un altro salone → 404, un servizio che in quella sede non si prenota →
    400). Si annunciano solo i posti di quella sede. Senza, qualsiasi sede,
    come prima."""
    ctx = request.auth
    from apps.clients.blacklist import ensure_can_self_book  # lazy

    ensure_can_self_book(ctx.client)

    from apps.catalog.models import Service  # lazy

    service = salon_get(Service, ctx, data.service_id, active=True)
    operator = None
    if data.operator_id:
        from apps.staff.models import Operator  # lazy

        operator = salon_get(Operator, ctx, data.operator_id, active=True)
    location = None
    if data.location_id is not None:
        location = availability_services.booking_location(ctx.salon, data.location_id)
    entry = waitlist.join_waitlist(
        ctx.salon, ctx.client, service, operator,
        preference=data.preference, exact_days=data.exact_days, exact_time=data.exact_time,
        location=location,
    )
    return _waitlist_out(entry)


@router.delete("/client/waitlist/{int:entry_id}", auth=client_auth, response=OkOut)
def client_delete_waitlist(request, entry_id: int):
    ctx = request.auth
    entry = salon_get(WaitlistEntry, ctx, entry_id, client=ctx.client)
    waitlist.leave_waitlist(ctx.salon, ctx.client, entry)
    return OkOut()
