"""Firma di un modulo: la prova, l'immagine della firma, la revoca.

Firma elettronica SEMPLICE (eIDAS art. 3.10): il disegno fatto col dito o con
la penna sul tablet o sul telefono, l'impronta sha256 del testo firmato, data
e ora, IP e dispositivo, chi l'ha raccolta. Non è una firma digitale
qualificata (quella richiede un fornitore certificato e resta fuori).

Firmare un modulo privacy o marketing tiene allineati i flag della scheda
(`Client.consents`), che il resto del prodotto continua a leggere: privacy
accesa con la sua data, consenso marketing dato passando dal marketing (invii
in coda, evento a Yourang). La revoca di un modulo marketing toglie il
consenso principale; quella dell'ultimo modulo privacy valido spegne il flag.
"""

import base64
import binascii
import io
import uuid

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from ninja.errors import HttpError

from apps.clients.models import Client
from apps.core.services import log_activity

from . import health as health_rules
from .models import ConsentDocument, ConsentEvent, ConsentSignature
from .preferences import record_event

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# Una firma disegnata pesa poche decine di KB: oltre questo tetto non è una
# firma, è un'immagine qualunque.
MAX_SIGNATURE_BYTES = 600 * 1024
MAX_SIGNATURE_SIDE = 4000
DATA_URL_PREFIX = "data:image/png;base64,"


def decode_signature_png(value: str) -> bytes:
    """Il PNG della firma da una data URL (o base64 nudo), controllato davvero.

    Il tipo dichiarato non basta (si falsifica): si guarda la firma del file e
    lo si apre con Pillow, che rifiuta ciò che non è un PNG leggibile.
    """
    raw = (value or "").strip()
    if raw.startswith(DATA_URL_PREFIX):
        raw = raw[len(DATA_URL_PREFIX):]
    elif raw.startswith("data:"):
        raise HttpError(400, "La firma deve essere un'immagine PNG")
    if len(raw) > MAX_SIGNATURE_BYTES * 4 // 3 + 8:
        raise HttpError(400, "Immagine della firma troppo grande")
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise HttpError(400, "Immagine della firma non leggibile")
    if not data.startswith(PNG_MAGIC) or len(data) > MAX_SIGNATURE_BYTES:
        raise HttpError(400, "La firma deve essere un'immagine PNG")
    # Le dimensioni dichiarate si leggono dall'intestazione (IHDR) prima di
    # aprire l'immagine: un PNG di poche decine di byte che si dichiara
    # 50000×50000 faceva sollevare a Pillow DecompressionBombError, che non
    # era fra le eccezioni attese, e la risposta era un 500 (rilievo 19).
    if len(data) < 24 or data[12:16] != b"IHDR":
        raise HttpError(400, "Immagine della firma non leggibile")
    declared = (int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big"))
    if not all(0 < side <= MAX_SIGNATURE_SIDE for side in declared):
        raise HttpError(400, "Dimensioni della firma non valide")
    from PIL import Image, UnidentifiedImageError

    try:
        # Solo il lettore PNG: è un'immagine che arriva da fuori, e senza elenco
        # Pillow prova tutti i formati che conosce, dove stanno quasi tutte le
        # sue falle.
        with Image.open(io.BytesIO(data), formats=["PNG"]) as img:
            img.verify()
            width, height = img.size
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError):
        raise HttpError(400, "Immagine della firma non leggibile")
    if not (0 < width <= MAX_SIGNATURE_SIDE and 0 < height <= MAX_SIGNATURE_SIDE):
        raise HttpError(400, "Dimensioni della firma non valide")
    return data


def valid_signature_for(client, document) -> ConsentSignature | None:
    """La firma non revocata della cliente su questa versione esatta, se c'è."""
    return (
        ConsentSignature.objects.filter(client=client, document=document, revoked_at__isnull=True)
        .order_by("-signed_at", "-id")
        .first()
    )


def sign_document(
    salon,
    client: Client,
    document: ConsentDocument,
    *,
    channel: str,
    lang: str = "it",
    signer_name: str = "",
    signature_png: str = "",
    accepted: bool = True,
    actor=None,
    ip=None,
    user_agent: str = "",
    appointment=None,
    health: dict | None = None,
    health_copy=health_rules.ANY_COPY,
    content_hash: str | None = None,
) -> ConsentSignature:
    """Registra la firma della cliente su `document` (la versione in uso).

    - Si firma solo la versione in uso di un modulo attivo: chi aveva davanti
      un testo poi aggiornato riceve 409 e rilegge quello nuovo.
    - `content_hash`: l'impronta del testo che la cliente ha letto (quella che
      il modulo aveva quando è stato aperto). Una versione mai firmata si
      corregge sul posto: se nel frattempo il testo è cambiato, 409, così la
      firma non prova l'accettazione di un testo che lei non ha mai visto.
      Assente (una dashboard aperta prima di questo controllo) = non si confronta.
    - Firma disegnata obbligatoria se il modulo la chiede, tranne per il
      cartaceo (la firma è sul foglio, conservato dal salone).
    - Senza firma disegnata serve l'accettazione esplicita (`accepted`).
    - `health`: la dichiarazione di salute confermata insieme alla firma; si
      salva prima, così la firma ne porta la copia. `health_copy`: quella che
      la cliente aveva davanti (`health.check_copy`): se nel frattempo è
      cambiata, 412 e la firma non si registra. Vale anche quando non ha
      cambiato niente: firmando conferma quello che ha letto, e nella firma
      finirebbe un'allergia scritta da altri che lei non ha visto (11-02 della
      revisione del 22/12/2026).
    """
    if document.salon_id != salon.id or client.salon_id != salon.id:
        raise HttpError(404, "Modulo non trovato")
    _check_signable(document, content_hash)
    if channel not in ConsentSignature.Channel.values:
        raise HttpError(400, "Modalità di raccolta non valida (tablet, app, paper, staff)")
    image = decode_signature_png(signature_png) if signature_png else None
    if document.requires_signature and image is None and channel != ConsentSignature.Channel.PAPER:
        raise HttpError(400, "Manca la firma: firma nel riquadro")
    if image is None and not accepted:
        raise HttpError(400, "Per accettare il modulo spunta la conferma")
    source = "app" if channel == ConsentSignature.Channel.APP else "dashboard"
    with transaction.atomic():
        # Riletto sotto lock, la stessa riga che blocca `documents.update_document`:
        # una correzione sul posto e una firma nello stesso istante non si
        # incrociano più (la firma poteva salvare l'impronta vecchia di un testo
        # già riscritto, che non era conservato da nessuna parte). Il modulo si
        # blocca prima della scheda, come in ogni altra via che li tocca entrambi.
        document = ConsentDocument.objects.select_for_update().get(pk=document.pk)
        _check_signable(document, content_hash)
        if health:
            health_rules.update_health(
                salon, client, health, actor=actor, source="signature", copy=health_copy
            )
        profile = health_rules.profile_of(client)
        if not health:
            health_rules.check_copy(profile, health_copy)
        signature = ConsentSignature(
            salon=salon,
            client=client,
            document=document,
            channel=channel,
            lang=lang if lang in ("it", "en") else "it",
            signer_name=(signer_name or client.full_name).strip()[:160],
            ip=ip or None,
            user_agent=(user_agent or "")[:300],
            content_hash=document.content_hash,
            actor=actor if (actor and getattr(actor, "pk", None)) else None,
            appointment=appointment,
            health_snapshot=health_rules.snapshot(profile),
        )
        signature.save()
        if image is not None:
            signature.signature_image.save(f"{uuid.uuid4().hex}.png", ContentFile(image), save=True)
        record_event(
            client,
            ConsentEvent.Kind.DOCUMENT,
            True,
            document=document,
            source=ConsentEvent.Source.SIGNATURE if channel != ConsentSignature.Channel.APP else "app",
            actor=actor,
            ip=ip,
            note=f"{document.title_it} v{document.version}",
        )
        _sync_flags_after_signature(salon, client, document, actor=actor, ip=ip, source=source)
    log_activity(
        salon,
        "client.consent_signed",
        f"{client.full_name} ha firmato «{document.title_it}» (v{document.version})",
        actor=actor,
        payload={"client_id": client.id, "document_id": document.id, "signature_id": signature.id},
    )
    return signature


def _check_signable(document: ConsentDocument, content_hash: str | None) -> None:
    """409 se la versione non è più in uso o il testo non è quello letto; 400 se archiviato."""
    if not document.is_current:
        raise HttpError(409, "Il modulo è stato aggiornato: rileggi la versione nuova prima di firmare")
    if not document.is_active:
        raise HttpError(400, "Il modulo è archiviato: non si può più firmare")
    if content_hash and content_hash != document.content_hash:
        raise HttpError(409, "Il testo del modulo è cambiato mentre lo leggevi: rileggilo prima di firmare")


def _sync_flags_after_signature(salon, client, document, *, actor, ip, source) -> None:
    """I flag della scheda seguono il modulo appena firmato (privacy, marketing)."""
    from apps.clients.fields import stamped_consents  # lazy

    if document.kind == ConsentDocument.Kind.PRIVACY:
        locked = Client.objects.select_for_update().get(pk=client.pk)
        if not (locked.consents or {}).get("privacy"):
            locked.consents = stamped_consents(locked.consents, {"privacy": True})
            locked.save(update_fields=["consents"])
            client.consents = locked.consents
            # Il flag della scheda acceso dalla firma: anche lui nel registro,
            # con la stessa fonte della firma (app, o firma raccolta in salone).
            record_event(
                client,
                ConsentEvent.Kind.PRIVACY,
                True,
                document=document,
                source="app" if source == "app" else ConsentEvent.Source.SIGNATURE,
                actor=actor,
                ip=ip,
            )
    elif document.kind == ConsentDocument.Kind.MARKETING:
        if not (client.consents or {}).get("marketing"):
            from .preferences import set_main_marketing

            set_main_marketing(salon, client, True, source="signature", actor=actor, ip=ip)


def _signed_in_use(client, kind: str) -> bool:
    """Vero se alla cliente resta una firma valida su un modulo IN USO di quel tipo:
    allora il consenso della scheda resta.

    Revocare il doppione della v1 a chi ha firmato anche la v2 in uso le
    toglieva il marketing mentre il modulo risultava ancora firmato (rilievo
    14). Una firma rimasta solo su una versione vecchia, o su un modulo
    archiviato perché sostituito da uno nuovo, invece non lo tiene acceso: nel
    dubbio vale la revoca (07-01 della revisione del 22/12/2026). «In uso» è
    quello che si propone da firmare (`checks.documents_for_client`).
    """
    return ConsentSignature.objects.filter(
        client=client,
        document__kind=kind,
        document__is_current=True,
        document__is_active=True,
        revoked_at__isnull=True,
    ).exists()


def revoke_signature(salon, signature: ConsentSignature, *, reason: str = "", actor=None, ip=None, source: str = "dashboard") -> ConsentSignature:
    """Revoca la firma: resta con data e motivo, e i flag della scheda si riallineano."""
    with transaction.atomic():
        signature = ConsentSignature.objects.select_for_update().select_related("document", "client").get(pk=signature.pk)
        if signature.revoked_at is not None:
            raise HttpError(400, "Firma già revocata")
        signature.revoked_at = timezone.now()
        signature.revoked_reason = (reason or "").strip()[:300]
        signature.revoked_by = actor if (actor and getattr(actor, "pk", None)) else None
        signature.save(update_fields=["revoked_at", "revoked_reason", "revoked_by"])
        client = signature.client
        document = signature.document
        record_event(
            client,
            ConsentEvent.Kind.DOCUMENT,
            False,
            document=document,
            source=source,
            actor=actor,
            ip=ip,
            note=signature.revoked_reason,
        )
        if document.kind == ConsentDocument.Kind.MARKETING:
            # Revocare il modulo marketing è revocare il consenso: passa dal
            # marketing, che toglie la cliente dagli invii in coda (07-03).
            if not _signed_in_use(client, document.kind) and (client.consents or {}).get("marketing"):
                from .preferences import set_main_marketing

                set_main_marketing(salon, client, False, source=source, actor=actor, ip=ip)
        elif document.kind == ConsentDocument.Kind.PRIVACY:
            if not _signed_in_use(client, document.kind):
                from apps.clients.fields import stamped_consents  # lazy

                locked = Client.objects.select_for_update().get(pk=client.pk)
                if (locked.consents or {}).get("privacy"):
                    locked.consents = stamped_consents(locked.consents, {"privacy": False})
                    locked.save(update_fields=["consents"])
                    record_event(
                        client, ConsentEvent.Kind.PRIVACY, False, document=document, source=source, actor=actor, ip=ip
                    )
    log_activity(
        salon,
        "client.consent_revoked",
        f"{client.full_name}: revocata la firma di «{document.title_it}» (v{document.version})",
        actor=actor,
        payload={"client_id": client.id, "document_id": document.id, "signature_id": signature.id},
    )
    return signature


def signatures_of(client):
    return (
        ConsentSignature.objects.filter(client=client)
        .select_related("document", "actor")
        .order_by("-signed_at", "-id")
    )
