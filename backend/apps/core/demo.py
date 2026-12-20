"""Saloni dimostrativi (`Salon.is_demo`): la cancellazione di uno di loro con tutti i suoi dati.

La usano `seed_demo --reset` (la demo The Parlour) e `seed_showcase --reset`
(il salone di prova per un potenziale cliente). Stava in seed_demo come una
lista scritta a mano dei modelli da cancellare, in un ordine preciso: ogni
modello nuovo con una chiave protetta (PROTECT) verso un altro modello del
salone andava ricordato lì, o il reset si fermava a metà con un
ProtectedError. Qui l'elenco si ricava dai modelli: tutto ciò che ha una
chiave verso il salone, cancellato a giri finché qualcosa resta protetto da
un altro modello ancora da cancellare, e infine il salone.

Il controllo su `is_demo` è l'unica cosa fra `--reset` e la cancellazione di
un salone vero con tutte le sue clienti: prima il reset cercava il salone per
slug e basta, e un salone vero chiamato «The Parlour» spariva.
"""

from django.apps import apps
from django.db import models, transaction
from django.db.models.deletion import ProtectedError, RestrictedError

from .models import Location, Salon

# Cancellati per primi perché quasi tutto il resto è protetto da loro (le
# visite proteggono clienti, operatrici e servizi): partendo da qui il primo
# giro toglie quasi tutto e i tentativi a vuoto sono pochi.
FIRST = ("sales.Sale", "agenda.Appointment")


class NotADemoSalon(ValueError):
    """Il salone non è dimostrativo: non si cancella."""


def _salon_keys(model) -> list[str]:
    """I campi di `model` che portano al salone (chiavi esterne e uno-a-uno)."""
    return [
        field.name
        for field in model._meta.get_fields()
        if isinstance(field, models.ForeignKey) and field.related_model is Salon
    ]


def _models_to_clear() -> list:
    """I modelli con una chiave verso il salone, quelli di `FIRST` in testa.

    Le sedi restano al salone: cancellate da sole farebbero spostare la merce
    alla sede predefinita (`inventory.signals`), con il salone se ne vanno e
    basta.
    """
    found = [
        model for model in apps.get_models()
        if model is not Location and not model._meta.proxy and _salon_keys(model)
    ]
    first = [apps.get_model(label) for label in FIRST]
    return first + [model for model in found if model not in first]


def delete_demo_salon(salon) -> None:
    """Elimina il salone dimostrativo e tutti i suoi dati; NotADemoSalon se non è una demo.

    Le chiavi esterne verso il salone sono in cascata, ma fra i modelli del
    salone alcune sono protette (la visita protegge cliente, operatrice e
    servizio; il prodotto il fornitore): la cascata dal salone si fermerebbe
    sulla prima. Si cancellano quindi i modelli uno per uno, rimandando al
    giro dopo quelli ancora protetti, finché non resta niente; poi il salone
    porta via sedi, ruoli, membership e impostazioni. Gli utenti degli accessi
    restano: senza membership non entrano più da nessuna parte, e un seed
    successivo li ritrova.

    Tutto in una transazione: un errore lascia il salone com'era.
    """
    if not salon.is_demo:
        raise NotADemoSalon(
            f"Il salone «{salon.name}» non è un salone dimostrativo: non lo cancello."
        )
    with transaction.atomic():
        pending = _models_to_clear()
        while pending:
            blocked = []
            for model in pending:
                rows = model._base_manager.filter(
                    models.Q(*[models.Q(**{key: salon}) for key in _salon_keys(model)], _connector=models.Q.OR)
                )
                try:
                    # Il punto di salvataggio tiene viva la transazione se la
                    # cancellazione si ferma: la protezione si scopre prima di
                    # scrivere, ma un errore del database no.
                    with transaction.atomic():
                        rows.delete()
                except (ProtectedError, RestrictedError):
                    blocked.append(model)
            if len(blocked) == len(pending):
                names = ", ".join(sorted(model._meta.label for model in blocked))
                raise RuntimeError(
                    f"Salone dimostrativo «{salon.name}» non cancellato: restano protetti {names}"
                )
            pending = blocked
        Salon.objects.filter(pk=salon.pk).delete()
