"""Ogni modifica a una visita di un salone collegato a Treatwell va riportata là.

L'agenda non sa niente di Treatwell, ed è giusto così: chi la cambia (assistente
vocale, app, dashboard, «torna indietro», caparre) non deve ricordarsi di
avvisare nessuno. Questi ricevitori raccolgono le visite toccate e, dopo il
commit, chiedono a `outbound.reconcile` se su Treatwell c'è qualcosa da fare.
Un salone senza collegamento costa una lettura in memoria per salvataggio.

Tengono anche il segnaposto «Prenotazione Treatwell» idoneo per ogni operatrice,
come `integrations.signals` fa con quello di Yourang.
"""

import logging
import time

from django.db import connection, transaction
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_delete
from django.dispatch import receiver

from apps.agenda.models import Appointment, AppointmentService
from apps.catalog.models import Service
from apps.staff.models import Operator

from .mapping import PLACEHOLDER_SERVICE_NAME

logger = logging.getLogger("youty.treatwell")

_CACHE_TTL = 30
# «Spente» si dimentica prima: le visite salvate da un altro processo subito dopo
# l'accensione non partivano per mezzo minuto.
_CACHE_TTL_OFF = 5
_linked_cache: dict[int, tuple[float, bool]] = {}


def writes_on(salon_id: int) -> bool:
    """Il salone ha un plugin collegato con le scritture su Treatwell accese (in cache qualche secondo).

    Con più sedi collegate basta un collegamento: quale scrive cosa lo decide
    `outbound.reconcile`, collegamento per collegamento.
    """
    from .models import TreatwellConnection  # lazy: i segnali si caricano in ready()

    now = time.monotonic()
    hit = _linked_cache.get(salon_id)
    if hit and now - hit[0] < (_CACHE_TTL if hit[1] else _CACHE_TTL_OFF):
        return hit[1]
    value = TreatwellConnection.objects.filter(
        salon_id=salon_id, writes_enabled=True, bridge_key_hash__isnull=False
    ).exists()
    _linked_cache[salon_id] = (now, value)
    return value


def forget_cache(salon_id: int) -> None:
    _linked_cache.pop(salon_id, None)


def _flush() -> None:
    from .outbound import reconcile  # lazy

    pending = connection.__dict__.pop("_treatwell_pending", {})
    for (salon_id, appointment_id), retry_failed in sorted(pending.items()):
        try:
            reconcile(appointment_id, salon_id, retry_failed=retry_failed)
        except Exception:  # noqa: BLE001 — l'agenda ha già salvato: ci ripensa il controllo periodico (`outbound.touched_since`)
            logger.exception("Treatwell: visita %s non riconciliata", appointment_id)


def schedule(salon_id: int, appointment_id: int, *, retry_failed: bool = True) -> None:
    """Dopo il commit si guarda se la visita va riportata su Treatwell.

    `retry_failed` falso quando la visita qui non è cambiata (è cambiato quello che
    si sa di là): una scrittura non riuscita non riparte per questo.
    """
    if not writes_on(salon_id):
        return
    pending = connection.__dict__.setdefault("_treatwell_pending", {})
    pending[salon_id, appointment_id] = retry_failed or pending.get((salon_id, appointment_id), False)
    # Un on_commit per ogni visita toccata, ma `_flush` svuota tutto alla prima
    # chiamata: le altre non trovano niente. Registrarne uno solo per
    # transazione non reggerebbe a un rollback (il set resterebbe pieno e la
    # transazione dopo non registrerebbe più nulla).
    transaction.on_commit(_flush)


@receiver(post_save, sender=Appointment, dispatch_uid="treatwell-appointment-saved")
def appointment_saved(sender, instance, raw=False, **kwargs):
    if not raw:
        schedule(instance.salon_id, instance.pk)


@receiver(post_save, sender=AppointmentService, dispatch_uid="treatwell-item-saved")
@receiver(post_delete, sender=AppointmentService, dispatch_uid="treatwell-item-deleted")
def item_changed(sender, instance, raw=False, **kwargs):
    if raw:
        return
    appt = Appointment.objects.filter(pk=instance.appointment_id).values("salon_id").first()
    if appt:
        schedule(appt["salon_id"], instance.appointment_id)


@receiver(pre_delete, sender=Appointment, dispatch_uid="treatwell-appointment-deleting")
def appointment_deleting(sender, instance, **kwargs):
    """Una visita cancellata davvero: si ricorda cosa c'era su Treatwell per disdirlo.

    Anche senza niente là: può essere ancora in coda, e il plugin la prenoterebbe
    (vedi `outbound._drop_orphans`).
    """
    if not writes_on(instance.salon_id):
        return
    from .models import TreatwellAppointment  # lazy

    links = list(
        TreatwellAppointment.objects.filter(appointment=instance).values("treatwell_id", "remote_state", "connection_id")
    )
    salon_id = instance.salon_id

    def cancel_there():
        from .outbound import reconcile_deleted  # lazy

        try:
            reconcile_deleted(salon_id, links)
        except Exception:  # noqa: BLE001
            logger.exception("Treatwell: disdetta della visita cancellata non accodata")

    transaction.on_commit(cancel_there)


# ---- segnaposto «Prenotazione Treatwell» idoneo per ogni operatrice ---------


def _placeholder_ids(salon_id) -> list[int]:
    return list(
        Service.objects.filter(salon_id=salon_id, name_it=PLACEHOLDER_SERVICE_NAME).values_list("id", flat=True)
    )


@receiver(post_save, sender=Operator, dispatch_uid="treatwell-placeholder-new-operator")
def placeholder_for_new_operator(sender, instance, created, raw=False, **kwargs):
    if raw or not created:
        return
    ids = _placeholder_ids(instance.salon_id)
    if ids:
        instance.services.add(*ids)


@receiver(m2m_changed, sender=Operator.services.through, dispatch_uid="treatwell-placeholder-kept")
def placeholder_stays(sender, instance, action, reverse, pk_set, **kwargs):
    if action not in ("post_remove", "post_clear"):
        return
    if reverse:
        if instance.name_it != PLACEHOLDER_SERVICE_NAME:
            return
        operators = Operator.objects.filter(salon_id=instance.salon_id)
        if action == "post_remove":
            operators = operators.filter(pk__in=pk_set or ())
        instance.operators.add(*operators)
        return
    ids = _placeholder_ids(instance.salon_id)
    if action == "post_remove":
        ids = [pk for pk in ids if pk in (pk_set or ())]
    if ids:
        instance.services.add(*ids)
