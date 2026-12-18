"""Moduli di consenso: creazione, modifica con le versioni, archivio.

La regola che regge tutto: una versione firmata almeno una volta non cambia
più. La cliente ha firmato QUEL testo, e la prova deve poterlo mostrare per
sempre: modificarne il contenuto crea la versione successiva (stessa `series`,
`version` + 1) e la vecchia smette di essere quella in uso ma resta leggibile.
Una versione mai firmata invece si corregge sul posto: un refuso trovato prima
della prima firma non deve moltiplicare le versioni.

Servizi collegati e stato attivo/archiviato non sono il testo firmato: si
cambiano sulla versione in uso senza crearne un'altra.
"""

import hashlib
import json

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from ninja.errors import HttpError

from apps.catalog.models import Service
from apps.core.services import log_activity

from .models import ConsentDocument, ConsentSignature

# I campi che fanno il testo firmato: cambiarne uno su una versione firmata ne
# crea un'altra. `requires_signature` ne fa parte perché cambia COME si
# accetta il testo, e `kind` perché cambia che cosa si sta accettando.
CONTENT_FIELDS = (
    "kind",
    "title_it",
    "title_en",
    "body_it",
    "body_en",
    "warnings_it",
    "warnings_en",
    "requires_signature",
)


def compute_hash(doc: ConsentDocument) -> str:
    """sha256 del testo della versione (titoli, corpo, avvertenze nelle due lingue).

    JSON di una lista e non una concatenazione: «ab» + «c» e «a» + «bc» devono
    dare impronte diverse.
    """
    parts = [
        doc.kind,
        doc.title_it,
        doc.body_it,
        doc.warnings_it,
        doc.title_en,
        doc.body_en,
        doc.warnings_en,
    ]
    raw = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_signed(doc: ConsentDocument) -> bool:
    """Questa versione è stata firmata (anche se poi la firma è stata revocata)?"""
    return ConsentSignature.objects.filter(document=doc).exists()


def series_signed(doc: ConsentDocument) -> bool:
    """Una qualunque versione del modulo è stata firmata?"""
    return ConsentSignature.objects.filter(document__series=doc.series).exists()


def clean_text(data: dict) -> dict:
    """Testi ripuliti e controllati: titolo e testo italiano sono obbligatori."""
    cleaned = dict(data)
    for name in ("title_it", "title_en"):
        if name in cleaned:
            cleaned[name] = (cleaned[name] or "").strip()
    for name in ("body_it", "body_en", "warnings_it", "warnings_en"):
        if name in cleaned:
            cleaned[name] = (cleaned[name] or "").strip()
    if "kind" in cleaned and cleaned["kind"] not in ConsentDocument.Kind.values:
        raise HttpError(400, "Tipo di modulo non valido (privacy, informed, marketing, other)")
    if "title_it" in cleaned and not cleaned["title_it"]:
        raise HttpError(400, "Il titolo del modulo è obbligatorio")
    if "body_it" in cleaned and not cleaned["body_it"]:
        raise HttpError(400, "Il testo del modulo è obbligatorio")
    return cleaned


def salon_services(salon, service_ids) -> list[Service]:
    """I servizi del salone indicati; 400 se uno non c'è (o è di un altro salone)."""
    ids = list(dict.fromkeys(int(i) for i in (service_ids or [])))
    if not ids:
        return []
    found = list(Service.objects.filter(salon=salon, id__in=ids))
    if len(found) != len(ids):
        raise HttpError(400, "Uno dei servizi indicati non esiste")
    return found


def create_document(ctx, data: dict, service_ids) -> ConsentDocument:
    data = clean_text(data)
    if not data.get("title_it") or not data.get("body_it"):
        raise HttpError(400, "Titolo e testo del modulo sono obbligatori")
    services = salon_services(ctx.salon, service_ids)
    with transaction.atomic():
        doc = ConsentDocument(salon=ctx.salon, created_by=ctx.user, **data)
        doc.content_hash = compute_hash(doc)
        doc.save()
        doc.services.set(services)
    log_activity(
        ctx.salon,
        "consent_document.created",
        f"Modulo creato: {doc.title_it}",
        actor=ctx.user,
        payload={"document_id": doc.id, "kind": doc.kind},
    )
    return doc


def update_document(ctx, doc: ConsentDocument, data: dict, service_ids) -> tuple[ConsentDocument, bool]:
    """Applica la modifica: sul posto se la versione non è mai stata firmata, altrimenti nuova versione.

    Ritorna (versione in uso dopo la modifica, True se è nata una versione
    nuova). Si modifica solo la versione in uso: chi ha aperto una versione
    vecchia (un'altra postazione l'ha già aggiornata) riceve 409 e la rilegge.
    """
    data = clean_text(data)
    services = salon_services(ctx.salon, service_ids) if service_ids is not None else None
    with transaction.atomic():
        doc = ConsentDocument.objects.select_for_update().get(pk=doc.pk)
        if not doc.is_current:
            raise HttpError(409, "Il modulo ha già una versione più recente: riaprilo per modificarlo")
        content_changed = [
            name for name in CONTENT_FIELDS if name in data and data[name] != getattr(doc, name)
        ]
        new_version = bool(content_changed) and is_signed(doc)
        if new_version:
            doc = _next_version(ctx, doc, data, services)
        else:
            for name in CONTENT_FIELDS:
                if name in data:
                    setattr(doc, name, data[name])
            if "is_active" in data:
                doc.is_active = bool(data["is_active"])
            doc.content_hash = compute_hash(doc)
            doc.save()
            if services is not None:
                doc.services.set(services)
    log_activity(
        ctx.salon,
        "consent_document.versioned" if new_version else "consent_document.updated",
        (
            f"Modulo «{doc.title_it}»: nuova versione {doc.version}"
            if new_version
            else f"Modulo aggiornato: {doc.title_it}"
        ),
        actor=ctx.user,
        payload={"document_id": doc.id, "version": doc.version, "kind": doc.kind},
    )
    return doc, new_version


def _next_version(ctx, current: ConsentDocument, data: dict, services) -> ConsentDocument:
    """La versione successiva di `current` (già sotto lock), che smette di essere in uso."""
    old_services = list(current.services.all()) if services is None else services
    top = ConsentDocument.objects.filter(series=current.series).aggregate(m=Max("version"))["m"] or 0
    # Prima si spegne la vecchia: il vincolo «una sola in uso per serie»
    # rifiuterebbe la nuova finché la vecchia è ancora corrente.
    current.is_current = False
    current.save(update_fields=["is_current", "updated_at"])
    fields = {name: data.get(name, getattr(current, name)) for name in CONTENT_FIELDS}
    new = ConsentDocument(
        salon=current.salon,
        series=current.series,
        version=top + 1,
        is_current=True,
        is_active=bool(data.get("is_active", current.is_active)),
        created_by=ctx.user,
        published_at=timezone.now(),
        **fields,
    )
    new.content_hash = compute_hash(new)
    new.save()
    new.services.set(old_services)
    return new


def remove_document(ctx, doc: ConsentDocument) -> bool:
    """Elimina il modulo mai firmato (tutte le versioni); quello firmato lo archivia.

    Ritorna True se è stato archiviato. Le firme puntano alla loro versione
    con RESTRICT: la prova di ciò che la cliente ha firmato non si perde
    togliendo il modulo dall'elenco.
    """
    with transaction.atomic():
        doc = ConsentDocument.objects.select_for_update().get(pk=doc.pk)
        if series_signed(doc):
            ConsentDocument.objects.filter(series=doc.series).update(is_active=False)
            archived = True
        else:
            ConsentDocument.objects.filter(series=doc.series).delete()
            archived = False
    log_activity(
        ctx.salon,
        "consent_document.archived" if archived else "consent_document.deleted",
        f"Modulo {'archiviato' if archived else 'eliminato'}: {doc.title_it}",
        actor=ctx.user,
        payload={"document_id": doc.id},
    )
    return archived


def current_documents(salon, *, include_archived: bool = False):
    qs = ConsentDocument.objects.filter(salon=salon, is_current=True)
    if not include_archived:
        qs = qs.filter(is_active=True)
    return qs.prefetch_related("services")


def versions_of(doc: ConsentDocument):
    return ConsentDocument.objects.filter(salon=doc.salon, series=doc.series).order_by("-version")
