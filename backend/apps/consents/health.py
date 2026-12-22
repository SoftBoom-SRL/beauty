"""Dichiarazione di salute della cliente: allergie, sensibilità, controindicazioni, farmaci.

Sono dati sanitari (art. 9 GDPR): si leggono e si scrivono con il permesso
«clienti» (in agenda li vede anche chi ha il permesso «agenda», perché chi fa
il trattamento deve sapere dell'allergia), ogni modifica lascia una revisione
con i valori nuovi, chi l'ha fatta e da dove, e il registro attività dice solo
QUALI campi sono cambiati, mai il loro contenuto: il registro lo legge anche
chi non ha accesso alle schede.
"""

from django.db import transaction
from ninja.errors import HttpError

from apps.clients.models import Client
from apps.core.services import log_activity

from .models import HealthProfile, HealthProfileRevision

HEALTH_FIELDS = (
    "allergies",
    "sensitivities",
    "contraindications",
    "medications",
    "pregnancy",
    "notes",
)
# Quanto può essere lunga ogni voce: un testo libero, ma non un romanzo
# incollato per sbaglio che rallenta ogni dettaglio dell'agenda.
MAX_TEXT = 2000


def _millis(value):
    """Lo stesso istante al millesimo: è la precisione con cui l'API lo scrive in JSON."""
    return value.replace(microsecond=value.microsecond // 1000 * 1000) if value else value


def profile_of(client: Client):
    """La dichiarazione della cliente, o None se non ne ha mai data una."""
    return HealthProfile.objects.filter(client=client).first()


def has_alerts(profile) -> bool:
    """C'è qualcosa che chi fa il trattamento deve sapere?"""
    if profile is None:
        return False
    return bool(
        profile.allergies.strip()
        or profile.sensitivities.strip()
        or profile.contraindications.strip()
        or profile.pregnancy in (HealthProfile.Pregnancy.PREGNANT, HealthProfile.Pregnancy.BREASTFEEDING)
    )


def snapshot(profile) -> dict:
    """I valori della dichiarazione, per la revisione e per la firma. {} se non c'è."""
    if profile is None:
        return {}
    data = {name: getattr(profile, name) for name in HEALTH_FIELDS}
    data["updated_at"] = profile.updated_at.isoformat() if profile.updated_at else None
    return data


def clean_health(data: dict) -> dict:
    cleaned = {}
    for name in HEALTH_FIELDS:
        if name not in data or data[name] is None:
            continue
        value = str(data[name]).strip()
        if name == "pregnancy":
            if value not in HealthProfile.Pregnancy.values:
                raise HttpError(400, "Gravidanza/allattamento: valore non valido (no, pregnant, breastfeeding o vuoto)")
        elif len(value) > MAX_TEXT:
            raise HttpError(400, f"Testo troppo lungo (massimo {MAX_TEXT} caratteri)")
        cleaned[name] = value
    return cleaned


# Chi scrive non ha detto quale copia aveva davanti: non si confronta niente.
ANY_COPY = object()


def check_copy(profile, copy) -> None:
    """412 se la dichiarazione non è più la copia che chi scrive aveva davanti.

    `copy` è la data di quella copia; None = non c'era ancora una dichiarazione,
    e chi compila la prima mentre la cliente la dà dall'app non la sovrascrive.
    """
    if copy is ANY_COPY:
        return
    if _millis(profile.updated_at if profile else None) != _millis(copy):
        raise HttpError(412, "La dichiarazione è cambiata nel frattempo: ricarica la scheda")


def update_health(salon, client: Client, data: dict, *, actor=None, source: str, copy=ANY_COPY) -> HealthProfile:
    """Scrive i campi presenti in `data` e ne lascia la revisione. Ritorna la dichiarazione.

    `copy`: la copia che l'operatrice aveva davanti (`check_copy`). Se nel
    frattempo la cliente l'ha cambiata dall'app, la sua versione non si
    sovrascrive al buio: 412, si rilegge.
    """
    values = clean_health(data)
    with transaction.atomic():
        # Lock sulla scheda: la prima dichiarazione nasce qui, e due salvataggi
        # simultanei non devono crearne due (il OneToOne darebbe 500).
        Client.objects.select_for_update().filter(pk=client.pk).first()
        profile = HealthProfile.objects.filter(client=client).first()
        check_copy(profile, copy)
        if profile is None:
            profile = HealthProfile(salon=salon, client=client)
        changed = [name for name, value in values.items() if getattr(profile, name) != value]
        if not changed and profile.pk:
            return profile
        for name in changed:
            setattr(profile, name, values[name])
        profile.updated_by = actor if (actor and getattr(actor, "pk", None)) else None
        profile.updated_via = source
        profile.save()
        HealthProfileRevision.objects.create(
            salon=salon,
            client=client,
            data=snapshot(profile),
            changed_fields=changed,
            changed_by=profile.updated_by,
            source=source,
        )
    log_activity(
        salon,
        "client.health_updated",
        f"Dichiarazione di salute aggiornata: {client.full_name}",
        actor=actor,
        payload={"client_id": client.id, "fields": changed, "source": source},
    )
    return profile


def revisions_of(client: Client):
    return HealthProfileRevision.objects.filter(client=client).select_related("changed_by")
