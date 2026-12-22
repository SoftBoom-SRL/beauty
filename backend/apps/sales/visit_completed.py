"""L'evento `visit.completed`: la visita è stata incassata. Uno per visita.

Lo leggono Yourang e le automazioni per scrivere alla cliente dopo la visita, di
solito la richiesta di recensione. Due eventi sono due messaggi: con il conto
unico (più visite della stessa mattina in una vendita) ne parte uno, per la visita
principale, con i servizi di tutte. E un conto annullato e rifatto (metodo
sbagliato) non ne manda un altro: quello del primo, se è ancora in coda, si ritira
con l'annullo; se è già partito basta lui (03-03 e 05-08 della revisione del
22/12/2026).
"""

from apps.core.models import OutboxEvent
from apps.core.services import emit_event, supersede_events

from .models import Sale

EVENT = "visit.completed"


def _events(salon, visits):
    """I `visit.completed` di queste visite, di qualunque loro conto."""
    from apps.agenda.services.messages import appointment_event_key  # lazy

    keys = [appointment_event_key(visit.id) for visit in visits]
    return OutboxEvent.objects.filter(salon=salon, event_type=EVENT, coalesce_key__in=keys)


def withdraw(salon, visits) -> None:
    """Il conto di queste visite si annulla: il suo evento, se è ancora in coda, non parte.

    Uno già tentato non si tocca: può essere arrivato. Dentro la transazione dell'annullo.
    """
    waiting = _events(salon, visits).filter(status=OutboxEvent.Status.PENDING, attempts=0)
    supersede_events(list(waiting.select_for_update()))


def emit(salon, visits: list, sale) -> None:
    """La visita (la prima di `visits`, le altre del conto unico dopo) è incassata con `sale`.

    Con i servizi fatti, il totale e `first_visit` (true alla prima visita
    incassata della cliente). Niente se per una di queste visite l'evento è già
    partito.
    """
    from apps.agenda.services.messages import _NEVER_DELIVERED, appointment_event_key  # lazy

    if _events(salon, visits).exclude(status__in=_NEVER_DELIVERED).exists():
        return
    appointment = visits[0]
    client = appointment.client
    service_names = [
        line.service.name_it
        for line in sale.lines.select_related("service")
        if line.service_id
    ]
    # Prima visita: nessun altro conto di un appuntamento per questa cliente
    # (contano anche quelli importati dal gestionale di prima). Senza, n8n non
    # sapeva distinguere una cliente nuova e la richiesta di recensione «dopo la
    # prima visita» partiva a tutte (Beauty Boutique, 11/2026). Le vendite al
    # banco (solo prodotti, caparre) non sono visite.
    first_visit = not (
        Sale.objects.filter(salon=salon, client=client, kind=Sale.Kind.CHECKOUT)
        .exclude(pk=sale.pk)
        .exists()
    )
    # Con la chiave dell'appuntamento: la richiesta di recensione non parte
    # prima di un suo messaggio ancora trattenuto (ordinati, non fusi).
    emit_event(
        salon,
        EVENT,
        {
            "appointment_id": appointment.id,
            "sale_id": sale.id,
            "client_id": client.id,
            "client_name": client.full_name,
            "phone": client.contact_phone,
            "lang": client.lang,
            "services": service_names,
            "total": str(sale.total),
            "first_visit": first_visit,
        },
        coalesce_key=appointment_event_key(appointment.id),
    )
