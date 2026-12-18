"""Segnali del magazzino: la sede che si elimina lascia la sua merce alla predefinita.

Lo fa un segnale e non la vista che elimina la sede: le sedi si eliminano
dall'API (`core`) e dall'admin, e la regola deve valere per tutte e due
senza che `core` conosca il magazzino.
"""

from django.db.models import QuerySet
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from apps.core.models import Location

from .locations import move_out_of_deleted_location


@receiver(pre_delete, sender=Location, dispatch_uid="inventory_location_stock")
def location_pre_delete(sender, instance, origin=None, **kwargs):
    # Solo quando si elimina la sede (o un gruppo di sedi dall'admin): se se ne
    # va il salone intero, se ne va anche il magazzino, e spostare merce verso
    # una sede che sta per sparire lascerebbe righe orfane al commit.
    if isinstance(origin, Location):
        deleting = {origin.pk}
    elif isinstance(origin, QuerySet) and origin.model is Location:
        deleting = set(origin.values_list("pk", flat=True))
    else:
        return
    move_out_of_deleted_location(instance, deleting=deleting)
