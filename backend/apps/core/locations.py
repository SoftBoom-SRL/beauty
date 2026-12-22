"""Togliere una sede dal salone: si chiude se ha una storia, si elimina se è vuota.

`DELETE /api/core/locations/{id}` cancellava la riga, e con lei la sede di
tutto quello che ci era successo: visite, vendite, rettifiche, rimborsi,
operatrici archiviate, righe del registro hanno la sede con SET_NULL, e «senza
sede» in tutto il gestionale vuol dire «di tutte le sedi»
(`common.permissions.location_q`). Chiusa Mare, i suoi incassi si sommavano a
Centro e a Nord insieme, chi vede solo Nord apriva le visite e i conti di Mare,
e non c'era modo di tornare indietro: la sede originale non era più scritta da
nessuna parte (08-01 della revisione del 22/12/2026).

Una sede chiusa (`Location.closed_at`) esce dall'agenda, dall'app e da ogni
scelta (`services.open_locations`), non riceve più scritture
(`common.permissions.open_location`) e tiene la sua storia: nelle analisi e in
Cassa si può ancora guardare da sola. Si riapre da Impostazioni → Sedi.

Le condizioni (cabine, Treatwell, operatrici, visite da fare…) sono in
`services.location_delete_blocker`, uguali per chi chiude e per chi elimina.
"""

from django.db import models, transaction
from django.utils import timezone

from .models import Location
from .services import log_activity


def has_history(location) -> bool:
    """Vero se, eliminata la sede, qualcosa resterebbe senza sede (cioè di tutte).

    Si guardano tutte le chiavi verso la sede con SET_NULL, anche quelle dei
    modelli che verranno: la domanda è proprio «che cosa perderebbe la sede?».
    Ciò che se ne va con lei (CASCADE: turni, prezzi, giacenze) non conta.
    """
    for relation in Location._meta.get_fields(include_hidden=True):
        if not (relation.auto_created and relation.one_to_many and relation.on_delete is models.SET_NULL):
            continue
        rows = relation.related_model._base_manager.filter(**{relation.field.name: location})
        if rows.exists():
            return True
    return False


def remove_location(location, *, actor=None) -> bool:
    """Toglie la sede: la chiude se ha una storia, altrimenti la elimina. Vero se l'ha chiusa.

    Chi chiama ha già passato `location_delete_blocker`.
    """
    with transaction.atomic():
        if has_history(location):
            close_location(location, actor=actor)
            return True
        log_activity(location.salon, "settings.updated", f"Sede eliminata: {location.name}", actor=actor)
        location.delete()
        return False


def close_location(location, *, actor=None) -> None:
    """Chiude la sede: da ora non si prenota, non si incassa e non si sceglie più.

    La merce, con le giacenze per sede, passa alla predefinita come per una sede
    eliminata, e chi era in lista d'attesa per questa sede torna a «qualsiasi
    sede»: ferma lì, la sua iscrizione non avrebbe più trovato un posto.
    """
    from apps.agenda.models import WaitlistEntry  # lazy: core non dipende dall'agenda
    from apps.inventory.locations import move_out_of_deleted_location  # lazy: né dal magazzino

    with transaction.atomic():
        move_out_of_deleted_location(location, what="chiusa", actor=actor)
        WaitlistEntry.objects.filter(
            location=location, status__in=(WaitlistEntry.Status.ACTIVE, WaitlistEntry.Status.CONTACTED)
        ).update(location=None)
        location.closed_at = timezone.now()
        location.is_default = False
        location.bookable_online = False
        location.save(update_fields=["closed_at", "is_default", "bookable_online", "updated_at"])
        log_activity(
            location.salon, "settings.updated", f"Sede chiusa: {location.name}",
            actor=actor, payload={"location_id": location.id},
        )


def reopen_location(location, *, actor=None) -> None:
    """Riapre una sede chiusa, com'era: orari suoi e prezzi suoi, ma non prenotabile dall'app.

    Le clienti la rivedono solo quando il titolare riaccende «Prenotabile
    dall'app», dopo averle ridato operatrici e turni.
    """
    location.closed_at = None
    location.save(update_fields=["closed_at", "updated_at"])
    log_activity(
        location.salon, "settings.updated", f"Sede riaperta: {location.name}",
        actor=actor, payload={"location_id": location.id},
    )
