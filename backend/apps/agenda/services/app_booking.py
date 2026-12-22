"""La prenotazione dall'app della cliente: una visita sola anche se la richiesta arriva due volte.

La cliente conferma le 18:00, il server prenota e la risposta si perde (la rete
del telefono, un 504 durante un aggiornamento): ritoccava «Conferma» e le visite
erano due, con due posti occupati, due messaggi e due caparre chieste. Lo stesso
se il browser rimanda da solo una richiesta rimasta senza risposta (12-02 della
revisione del 22/12/2026). L'app dà quindi una chiave a ogni prenotazione
(`request_key`) e la ripete finché non sa com'è andata: vedi `core.once`.
"""

from apps.core.once import Refusals, record_once

from ..models import Appointment
from . import deposits
from .appointments import create_appointment
from .availability import booking_location

ALREADY_BOOKED = Refusals(
    other="La prenotazione mandata alle {at} era già arrivata: la trovi fra le tue prenotazioni",
    undone="La prenotazione mandata alle {at} è stata annullata: scegli di nuovo l'orario",
)


def book_from_app(salon, client, data) -> Appointment:
    """Prenota la visita di `data` (`ClientAppointmentCreateIn`), o ritrova quella
    che la stessa richiesta aveva già creato."""
    location = booking_location(salon, data.location_id)
    created = []

    def create():
        created.append(create_appointment(
            salon,
            client,
            [item.dict() for item in data.items],
            data.start,
            via=Appointment.CreatedVia.APP,
            location=location,
            allow_past=False,
            allow_soak=False,
            client_note=data.client_note,
        ))
        return created[0]

    appointment = record_once(
        salon, f"app_booking:{client.id}", data, create,
        find=lambda visit_id: _still_booked(salon, client, visit_id),
        refusals=ALREADY_BOOKED, may_change={"client_note"},
    )
    if created:
        # Solo chi l'ha creata: la ripetizione può arrivare mentre il primo invio
        # sta ancora parlando con Stripe, e i link (e i messaggi) sarebbero due.
        deposits.send_deposit_link(appointment)
    elif appointment.client_note != data.client_note.strip():
        # Fra un tocco e l'altro ha scritto (o corretto) la nota: vale l'ultima.
        appointment.client_note = data.client_note.strip()
        appointment.save(update_fields=["client_note", "updated_at"])
    return appointment


def _still_booked(salon, client, visit_id):
    return (
        Appointment.objects.filter(salon=salon, client=client, pk=visit_id)
        .exclude(status=Appointment.Status.CANCELLED)
        .first()
    )
