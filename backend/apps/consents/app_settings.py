"""Gli interruttori dei consensi nella web app: «Privacy e consensi» e la dichiarazione di salute.

Spenti di serie (`ConsentSettings`): finché il titolare non li accende la web
app resta com'era e gli endpoint della cliente rifiutano letture e scritture.
Il lato staff non passa da qui.
"""

from django.db import transaction
from ninja.errors import HttpError

from apps.core.services import log_activity

from .models import ConsentSettings

FIELDS = ("app_enabled", "app_health")

APP_OFF = "Privacy e consensi non sono attivi nell'app di questo salone"
HEALTH_OFF = "La dichiarazione di salute dall'app non è attiva in questo salone"


def get_settings(salon) -> ConsentSettings:
    """Le impostazioni del salone. Senza riga quelle di serie (tutto spento), NON salvate.

    Leggere non scrive: chi apre Impostazioni → Moduli e consensi senza toccare
    niente non si ritrova una riga nuova.
    """
    return ConsentSettings.objects.filter(salon=salon).first() or ConsentSettings(salon=salon)


def app_enabled(salon) -> bool:
    return get_settings(salon).app_enabled


def health_enabled(salon) -> bool:
    """La cliente può dare la dichiarazione di salute dall'app? Serve anche «Privacy e consensi»."""
    current = get_settings(salon)
    return current.app_enabled and current.app_health


def require_app(salon) -> None:
    """404 per gli endpoint della cliente quando «Privacy e consensi» è spento (come un negozio chiuso)."""
    if not app_enabled(salon):
        raise HttpError(404, APP_OFF)


def require_health(salon) -> None:
    if not health_enabled(salon):
        raise HttpError(404, HEALTH_OFF)


def settings_out(current: ConsentSettings) -> dict:
    return {
        "app_enabled": current.app_enabled,
        "app_health": current.app_health,
        "updated_at": current.updated_at if current.pk else None,
    }


def update_settings(salon, data: dict, *, actor=None) -> ConsentSettings:
    """Scrive i campi presenti in `data` (gli assenti restano com'erano) e lo annota nel registro."""
    values = {name: bool(data[name]) for name in FIELDS if data.get(name) is not None}
    with transaction.atomic():
        current, _ = ConsentSettings.objects.select_for_update().get_or_create(salon=salon)
        changed = [name for name, value in values.items() if getattr(current, name) != value]
        if not changed:
            return current
        for name in changed:
            setattr(current, name, values[name])
        current.updated_by = actor if (actor and getattr(actor, "pk", None)) else None
        current.save()
    labels = {
        "app_enabled": "Privacy e consensi nell'app",
        "app_health": "dichiarazione di salute dall'app",
    }
    summary = ", ".join(
        f"{labels[name]} {'accesa' if getattr(current, name) else 'spenta'}" for name in changed
    )
    log_activity(
        salon,
        "consent_settings.updated",
        f"Moduli e consensi: {summary}",
        actor=actor,
        payload={name: getattr(current, name) for name in changed},
    )
    return current
