"""Cosa manca da firmare: per una visita (avviso in agenda) e per la cliente (app e scheda).

Solo letture e solo avvisi: nessuna prenotazione si blocca per un consenso
mancante. Senza moduli configurati ogni risposta è vuota, cioè nessun avviso,
come prima.
"""

from django.utils import timezone

from .health import has_alerts, profile_of
from .models import ConsentDocument, ConsentSignature

# Stato della cliente rispetto a un modulo (la versione in uso).
SIGNED = "signed"        # firmata la versione in uso
OUTDATED = "outdated"    # firmata una versione vecchia: da rinnovare
MISSING = "missing"      # mai firmato (o firme tutte revocate)


def _valid_by_series(client, series_ids) -> dict:
    """Per ogni serie: l'insieme degli id di versione con una firma valida della cliente."""
    signed = {}
    rows = ConsentSignature.objects.filter(
        client=client, revoked_at__isnull=True, document__series__in=list(series_ids)
    ).values_list("document__series", "document_id")
    for series, doc_id in rows:
        signed.setdefault(series, set()).add(doc_id)
    return signed


def status_for(client, documents) -> dict:
    """{document_id: SIGNED | OUTDATED | MISSING} per le versioni in uso indicate."""
    documents = list(documents)
    signed = _valid_by_series(client, {d.series for d in documents})
    result = {}
    for doc in documents:
        ids = signed.get(doc.series, set())
        if doc.id in ids:
            result[doc.id] = SIGNED
        elif ids:
            result[doc.id] = OUTDATED
        else:
            result[doc.id] = MISSING
    return result


def informed_for_services(salon, service_ids):
    """I consensi informati in uso e attivi collegati ad almeno uno di questi servizi."""
    ids = [int(i) for i in service_ids or [] if i]
    if not ids:
        return []
    return list(
        ConsentDocument.objects.filter(
            salon=salon,
            is_current=True,
            is_active=True,
            kind=ConsentDocument.Kind.INFORMED,
            services__id__in=ids,
        )
        .distinct()
        .prefetch_related("services")
    )


def appointment_check(appointment) -> dict:
    """Gli avvisi per il dettaglio della visita: consensi da firmare e dichiarazione di salute.

    {missing: [{document_id, title_it, title_en, status, service_ids}],
     health: {...} | None, has_alerts}. `status` è MISSING o OUTDATED.
    """
    client = appointment.client
    service_ids = list(appointment.items.values_list("service_id", flat=True))
    documents = informed_for_services(appointment.salon, service_ids)
    statuses = status_for(client, documents)
    wanted = set(service_ids)
    missing = []
    for doc in documents:
        status = statuses[doc.id]
        if status == SIGNED:
            continue
        missing.append({
            "document_id": doc.id,
            "title_it": doc.title_it,
            "title_en": doc.title_en,
            "version": doc.version,
            "status": status,
            "service_ids": sorted(s.id for s in doc.services.all() if s.id in wanted),
        })
    profile = profile_of(client)
    return {
        "missing": missing,
        "health": profile,
        "has_alerts": has_alerts(profile),
    }


def upcoming_service_ids(client) -> set:
    """I servizi delle visite ancora da fare della cliente."""
    from apps.agenda.models import Appointment  # lazy

    return set(
        Appointment.objects.filter(
            client=client,
            start__gte=timezone.now(),
            status__in=Appointment.OPEN_STATUSES,
        ).values_list("items__service_id", flat=True)
    ) - {None}


def documents_for_client(client, *, for_app: bool = False):
    """Le versioni in uso dei moduli attivi, con lo stato della cliente.

    Per l'app (`for_app`) i consensi informati compaiono solo se generali
    (nessun servizio collegato) o legati a una sua visita in arrivo: alla
    cliente che fa solo la manicure non si chiede il consenso per il laser.
    Ritorna [(documento, stato)].
    """
    documents = list(
        ConsentDocument.objects.filter(salon_id=client.salon_id, is_current=True, is_active=True)
        .prefetch_related("services")
        .order_by("kind", "title_it", "id")
    )
    if for_app:
        upcoming = upcoming_service_ids(client)
        documents = [
            d for d in documents
            if d.kind != ConsentDocument.Kind.INFORMED
            or not d.services.all()
            or any(s.id in upcoming for s in d.services.all())
        ]
    statuses = status_for(client, documents)
    return [(d, statuses[d.id]) for d in documents]
