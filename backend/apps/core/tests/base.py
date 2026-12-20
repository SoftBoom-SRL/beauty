"""Aiuti condivisi dai moduli di test del core."""

from django.apps import apps

from common.testing import bearer


def _owner(salon, email="own@x.it"):
    from apps.accounts.models import Membership, User

    user = User.objects.create_user(email=email, password="pw-lunga-123")
    Membership.objects.create(user=user, salon=salon, is_owner=True)
    return bearer(user, salon)


def row_counts() -> dict:
    """Quante righe ha ogni tabella del database, gli utenti a parte (restano).

    Per verificare che la cancellazione di un salone dimostrativo porti via
    tutto quello che il seed aveva creato, anche nei modelli nati dopo.
    """
    from apps.accounts.models import User

    return {
        model._meta.label: model._base_manager.count()
        for model in apps.get_models(include_auto_created=True)
        if model is not User
    }
