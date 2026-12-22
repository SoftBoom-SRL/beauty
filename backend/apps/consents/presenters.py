"""La forma delle risposte: moduli, firme, dichiarazione di salute, registro.

L'immagine della firma esce come URL firmato e a scadenza (common.media): sta
sotto un prefisso riservato e senza token non si scarica.
"""

from common.media import signed_media_url

from .checks import MISSING
from .health import HEALTH_FIELDS, has_alerts
from .models import ConsentDocument

# I moduli che accendono un consenso della scheda (`Client.consents`).
CARD_CONSENTS = (ConsentDocument.Kind.PRIVACY, ConsentDocument.Kind.MARKETING)


def _user_name(user) -> str:
    if user is None:
        return ""
    return user.get_full_name() or user.email


def document_out(doc, *, signatures_count: int | None = None) -> dict:
    return {
        "id": doc.id,
        "series": str(doc.series),
        "version": doc.version,
        "is_current": doc.is_current,
        "is_active": doc.is_active,
        "kind": doc.kind,
        "title_it": doc.title_it,
        "title_en": doc.title_en,
        "body_it": doc.body_it,
        "body_en": doc.body_en,
        "warnings_it": doc.warnings_it,
        "warnings_en": doc.warnings_en,
        "requires_signature": doc.requires_signature,
        "service_ids": sorted(s.id for s in doc.services.all()),
        "content_hash": doc.content_hash,
        "published_at": doc.published_at,
        "updated_at": doc.updated_at,
        "signatures_count": signatures_count,
    }


def signature_out(sig, *, detail: bool = False, for_client: bool = False) -> dict:
    doc = sig.document
    out = {
        "id": sig.id,
        "document_id": doc.id,
        "document_kind": doc.kind,
        "document_title_it": doc.title_it,
        "document_title_en": doc.title_en,
        "document_version": doc.version,
        "document_is_current": doc.is_current,
        "signed_at": sig.signed_at,
        "channel": sig.channel,
        "lang": sig.lang,
        "signer_name": sig.signer_name,
        "has_image": bool(sig.signature_image),
        "valid": sig.revoked_at is None,
        "revoked_at": sig.revoked_at,
        # il motivo lo scrive lo staff per lo staff: nell'app non si mostra, ma si leggeva nella risposta
        "revoked_reason": "" if for_client else sig.revoked_reason,
        "appointment_id": sig.appointment_id,
        # La firma porta l'impronta del testo che la cliente aveva davanti: se
        # coincide con quella del modulo, il testo mostrato è quello firmato.
        "content_hash": sig.content_hash,
        "hash_matches": sig.content_hash == doc.content_hash,
    }
    if not for_client:
        out["actor_name"] = _user_name(sig.actor)
    if detail:
        out["image_url"] = signed_media_url(sig.signature_image) if sig.signature_image else None
        out["document"] = document_out(doc)
        out["health_snapshot"] = sig.health_snapshot or {}
        if not for_client:
            out["ip"] = sig.ip
            out["user_agent"] = sig.user_agent
    return out


def health_out(profile) -> dict:
    out = {name: (getattr(profile, name) if profile else "") for name in HEALTH_FIELDS}
    out.update({
        "declared": profile is not None,
        "has_alerts": has_alerts(profile),
        "updated_at": profile.updated_at if profile else None,
        "updated_by_name": _user_name(profile.updated_by) if profile else "",
        "updated_via": profile.updated_via if profile else "",
    })
    return out


def health_alert_out(profile) -> dict:
    """La dichiarazione ridotta all'avviso della visita, per chi non vede la scheda cliente.

    Restano allergie, sensibilità, controindicazioni e gravidanza o allattamento
    (le condizioni dell'avviso, `health.has_alerts`); farmaci, note e chi l'ha
    aggiornata restano vuoti: dalla scheda cliente, col solo permesso agenda,
    non si leggerebbero.
    """
    out = health_out(profile)
    out.update({"medications": "", "notes": "", "updated_by_name": ""})
    return out


def revision_out(rev) -> dict:
    return {
        "id": rev.id,
        "changed_at": rev.changed_at,
        "changed_fields": rev.changed_fields or [],
        "data": rev.data or {},
        "source": rev.source,
        "changed_by_name": _user_name(rev.changed_by),
    }


def event_out(event) -> dict:
    doc = event.document
    return {
        "id": event.id,
        "kind": event.kind,
        "channel": event.channel,
        "document_id": event.document_id,
        "document_title_it": doc.title_it if doc else "",
        "document_title_en": doc.title_en if doc else "",
        "granted": event.granted,
        "at": event.at,
        "source": event.source,
        "actor_name": _user_name(event.actor),
        "note": event.note,
    }


def status_row(doc, status: str, client) -> dict:
    """Un modulo in uso con lo stato della cliente (signed | outdated | missing).

    Privacy e marketing si spengono anche dalla scheda o dall'app, e la firma
    resta: è una prova. Il modulo però risultava «Firmato» e basta, mentre gli
    invii leggono un consenso spento, e a chi ci ripensava non si riproponeva:
    `consent_withdrawn` lo dice (07-08 della revisione del 22/12/2026).
    """
    consents = client.consents or {}
    withdrawn = status != MISSING and doc.kind in CARD_CONSENTS and not consents.get(doc.kind)
    return {
        "document_id": doc.id,
        "kind": doc.kind,
        "title_it": doc.title_it,
        "title_en": doc.title_en,
        "version": doc.version,
        "requires_signature": doc.requires_signature,
        "service_ids": sorted(s.id for s in doc.services.all()),
        "status": status,
        "consent_withdrawn": withdrawn,
        "consent_withdrawn_at": (consents.get(f"{doc.kind}_revoked_at") or None) if withdrawn else None,
    }
