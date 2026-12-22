"""Moduli e consensi: moduli da firmare, firme, dichiarazione di salute, preferenze marketing.

Staff: tutto con il permesso «clienti» (lettura e scrittura: sono dati
sanitari e prove legali); il controllo di una visita in agenda anche con il
permesso «agenda», perché chi fa il trattamento deve sapere dell'allergia.
Cliente (web app): i suoi moduli, la sua firma, le sue preferenze, la sua
dichiarazione; solo se il titolare ha acceso «Privacy e consensi nell'app»
(e, per la dichiarazione, «Dichiarazione di salute dall'app»): spenti, gli
endpoint della cliente rispondono 404 (`app_settings`).

Le regole stanno nei moduli accanto: `documents` (versioni), `signatures`
(firma e revoca), `health`, `preferences` (canali e registro), `checks` (cosa
manca da firmare), `presenters` (la forma delle risposte).
"""

from django.db.models import Count
from ninja import Router
from ninja.errors import HttpError

from apps.agenda.models import Appointment
from apps.clients.erasure import refuse_if_erased
from apps.clients.models import Client
from common import ratelimit
from common.auth import client_auth, staff_auth
from common.permissions import can_see_location, has_scope, require_owner, require_scope, visible_or_404
from common.utils import salon_get

from . import app_settings, checks, documents, health, preferences, signatures
from .models import ConsentDocument, ConsentSignature
from .presenters import (
    document_out,
    event_out,
    health_alert_out,
    health_out,
    revision_out,
    signature_out,
    status_row,
)
from .schemas import (
    AppointmentConsentCheckOut,
    ClientAppConsentSettingsOut,
    ClientAppConsentsOut,
    ClientConsentsOut,
    ConsentClientSignIn,
    ConsentDocumentIn,
    ConsentDocumentOut,
    ConsentDocumentRemoveOut,
    ConsentDocumentSaveOut,
    ConsentDocumentUpdateIn,
    ConsentRevokeIn,
    ConsentSignatureDetailOut,
    ConsentSignatureOut,
    ConsentSettingsIn,
    ConsentSettingsOut,
    ConsentSignIn,
    HealthIn,
    HealthOut,
    HealthRevisionOut,
    MarketingPrefsIn,
    MarketingPrefsOut,
)

router = Router(tags=["consents"])

# Firme, dichiarazioni e preferenze dall'app: una cliente vera ne fa poche al
# giorno; un ciclo che le ripete riempirebbe il registro (append-only).
CLIENT_WRITES_PER_HOUR = 60


def _user_agent(request) -> str:
    return (request.META.get("HTTP_USER_AGENT") or "")[:300]


def _health_in(data: HealthIn | None) -> tuple[dict, object]:
    """I campi della dichiarazione arrivati col modulo e la copia che chi scrive
    aveva davanti (`health.check_copy`). Null e assente sono due cose diverse:
    null = non c'era una dichiarazione, assente = non si confronta."""
    declared = data.dict(exclude_unset=True) if data else {}
    copy = declared.pop("expected_updated_at", health.ANY_COPY)
    return declared, copy


def _client_write_limit(ctx) -> None:
    ratelimit.enforce(
        f"consents:client:{ctx.client.id}",
        CLIENT_WRITES_PER_HOUR,
        3600,
        "Troppe richieste: riprova fra qualche minuto",
    )


# ---- Impostazioni (staff) ------------------------------------------------------


@router.get("/settings", auth=staff_auth, response=ConsentSettingsOut)
def get_consent_settings(request):
    """Gli interruttori della web app sui consensi (chi ha il permesso clienti li legge)."""
    ctx = request.auth
    require_scope(ctx, "clients")
    return app_settings.settings_out(app_settings.get_settings(ctx.salon))


@router.put("/settings", auth=staff_auth, response=ConsentSettingsOut)
def put_consent_settings(request, data: ConsentSettingsIn):
    """Accende o spegne «Privacy e consensi» e la dichiarazione di salute nell'app
    (solo il titolare: decide lui quali dati raccogliere; solo i campi mandati)."""
    ctx = request.auth
    require_owner(ctx)
    current = app_settings.update_settings(ctx.salon, data.dict(exclude_unset=True), actor=ctx.user)
    return app_settings.settings_out(current)


# ---- Moduli (staff) ----------------------------------------------------------


@router.get("/documents", auth=staff_auth, response=list[ConsentDocumentOut])
def list_documents(request, archived: bool = False):
    """I moduli del salone, nella versione in uso, con quante firme ha avuto la
    versione. `archived=true` include gli archiviati."""
    ctx = request.auth
    require_scope(ctx, "clients")
    docs = documents.current_documents(ctx.salon, include_archived=archived).annotate(
        n_signatures=Count("signatures")
    )
    return [document_out(d, signatures_count=d.n_signatures) for d in docs]


@router.post("/documents", auth=staff_auth, response=ConsentDocumentOut)
def create_document(request, data: ConsentDocumentIn):
    """Crea un modulo da firmare (privacy, consenso informato, marketing), alla sua
    prima versione, legato ai servizi indicati in `service_ids`. Permesso «clients»;
    400 senza titolo o testo, o con un servizio che non è del salone."""
    ctx = request.auth
    require_scope(ctx, "clients")
    payload = data.dict()
    service_ids = payload.pop("service_ids")
    doc = documents.create_document(ctx, payload, service_ids)
    return document_out(doc, signatures_count=0)


@router.get("/documents/{int:document_id}", auth=staff_auth, response=ConsentDocumentOut)
def get_document(request, document_id: int):
    """Una versione qualunque del modulo (anche vecchia: è quella che una cliente ha firmato)."""
    ctx = request.auth
    require_scope(ctx, "clients")
    doc = salon_get(ConsentDocument, ctx, document_id)
    return document_out(doc, signatures_count=doc.signatures.count())


@router.get("/documents/{int:document_id}/versions", auth=staff_auth, response=list[ConsentDocumentOut])
def document_versions(request, document_id: int):
    """Tutte le versioni del modulo, dalla più recente."""
    ctx = request.auth
    require_scope(ctx, "clients")
    doc = salon_get(ConsentDocument, ctx, document_id)
    versions = documents.versions_of(doc).annotate(n_signatures=Count("signatures")).prefetch_related("services")
    return [document_out(v, signatures_count=v.n_signatures) for v in versions]


@router.put("/documents/{int:document_id}", auth=staff_auth, response=ConsentDocumentSaveOut)
def update_document(request, document_id: int, data: ConsentDocumentUpdateIn):
    """Modifica la versione in uso. Già firmata e con il testo cambiato → nasce la
    versione successiva (`new_version: true`, con un id nuovo); la vecchia resta
    leggibile. Su una versione non più in uso → 409."""
    ctx = request.auth
    require_scope(ctx, "clients")
    doc = salon_get(ConsentDocument, ctx, document_id)
    payload = data.dict(exclude_unset=True)
    service_ids = payload.pop("service_ids", None)
    payload = {k: v for k, v in payload.items() if v is not None}
    doc, new_version = documents.update_document(ctx, doc, payload, service_ids)
    return {
        "document": document_out(doc, signatures_count=doc.signatures.count()),
        "new_version": new_version,
    }


@router.delete("/documents/{int:document_id}", auth=staff_auth, response=ConsentDocumentRemoveOut)
def remove_document(request, document_id: int):
    """Mai firmato → eliminato (tutte le versioni); firmato → archiviato, con le sue firme."""
    ctx = request.auth
    require_scope(ctx, "clients")
    doc = salon_get(ConsentDocument, ctx, document_id)
    archived = documents.remove_document(ctx, doc)
    return {"ok": True, "archived": archived}


# ---- La cliente (staff) ------------------------------------------------------


def _client(ctx, client_id: int, *, writing: bool = False) -> Client:
    require_scope(ctx, "clients")
    client = salon_get(Client, ctx, client_id)
    if writing:
        refuse_if_erased(client)
    return client


@router.get("/clients/{int:client_id}", auth=staff_auth, response=ClientConsentsOut)
def client_consents(request, client_id: int):
    """Moduli in uso con lo stato della cliente, firme (anche revocate e di
    versioni vecchie), dichiarazione di salute, preferenze marketing e le
    ultime 100 righe del registro dei consensi."""
    ctx = request.auth
    client = _client(ctx, client_id)
    rows = checks.documents_for_client(client)
    current = app_settings.get_settings(ctx.salon)
    return {
        "documents": [status_row(d, s, client) for d, s in rows],
        "signatures": [signature_out(s) for s in signatures.signatures_of(client)],
        "health": health_out(health.profile_of(client)),
        "preferences": preferences.preferences_out(client),
        "events": [event_out(e) for e in preferences.events_of(client)],
        "app_enabled": current.app_enabled,
        "app_health": current.app_enabled and current.app_health,
    }


@router.get(
    "/clients/{int:client_id}/signatures/{int:signature_id}",
    auth=staff_auth,
    response=ConsentSignatureDetailOut,
)
def client_signature(request, client_id: int, signature_id: int):
    """La firma con il testo esatto della versione firmata e l'immagine."""
    ctx = request.auth
    client = _client(ctx, client_id)
    sig = salon_get(ConsentSignature.objects.select_related("document", "actor"), ctx, signature_id, client=client)
    return signature_out(sig, detail=True)


@router.post("/clients/{int:client_id}/signatures", auth=staff_auth, response=ConsentSignatureDetailOut)
def sign_in_salon(request, client_id: int, data: ConsentSignIn):
    """Firma raccolta in salone: sul tablet (`tablet`), registrata dallo staff
    (`staff`, con la spunta di conferma) o da modulo cartaceo (`paper`, la
    firma è sul foglio). Con `content_hash` (l'impronta del testo mostrato) un
    modulo corretto nel frattempo risponde 409."""
    ctx = request.auth
    client = _client(ctx, client_id, writing=True)
    document = salon_get(ConsentDocument, ctx, data.document_id)
    appointment = None
    if data.appointment_id:
        appointment = Appointment.objects.filter(salon=ctx.salon, client=client, id=data.appointment_id).first()
        # La visita di una sede che il membro non vede risponde come una che non
        # esiste (profili sede): la firma non si lega a una visita fuori dalle sue sedi.
        if appointment is None or not can_see_location(ctx, appointment.location_id):
            raise HttpError(404, "Appuntamento non trovato per questa cliente")
    declared, copy = _health_in(data.health)
    sig = signatures.sign_document(
        ctx.salon,
        client,
        document,
        channel=data.channel,
        lang=data.lang,
        signer_name=data.signer_name,
        signature_png=data.signature_png,
        accepted=data.accepted,
        actor=ctx.user,
        ip=ratelimit.client_ip(request),
        user_agent=_user_agent(request),
        appointment=appointment,
        health=declared,
        health_copy=copy,
        content_hash=data.content_hash,
    )
    return signature_out(sig, detail=True)


@router.post(
    "/clients/{int:client_id}/signatures/{int:signature_id}/revoke",
    auth=staff_auth,
    response=ConsentSignatureDetailOut,
)
def revoke_signature(request, client_id: int, signature_id: int, data: ConsentRevokeIn):
    """Revoca la firma: resta con data e motivo. Un modulo marketing revocato
    toglie il consenso marketing; l'ultimo modulo privacy valido revocato spegne
    il flag privacy della scheda."""
    ctx = request.auth
    client = _client(ctx, client_id)
    sig = salon_get(ConsentSignature, ctx, signature_id, client=client)
    sig = signatures.revoke_signature(
        ctx.salon, sig, reason=data.reason, actor=ctx.user, ip=ratelimit.client_ip(request)
    )
    return signature_out(sig, detail=True)


@router.put("/clients/{int:client_id}/health", auth=staff_auth, response=HealthOut)
def update_client_health(request, client_id: int, data: HealthIn):
    """Dichiarazione di salute: scrive i campi presenti e ne lascia la revisione."""
    ctx = request.auth
    client = _client(ctx, client_id, writing=True)
    declared, copy = _health_in(data)
    profile = health.update_health(ctx.salon, client, declared, actor=ctx.user, source="dashboard", copy=copy)
    return health_out(profile)


@router.get("/clients/{int:client_id}/health/revisions", auth=staff_auth, response=list[HealthRevisionOut])
def client_health_revisions(request, client_id: int):
    """Ogni versione della dichiarazione di salute, dalla più recente."""
    ctx = request.auth
    client = _client(ctx, client_id)
    return [revision_out(r) for r in health.revisions_of(client)[:200]]


@router.put("/clients/{int:client_id}/preferences", auth=staff_auth, response=MarketingPrefsOut)
def update_client_preferences(request, client_id: int, data: MarketingPrefsIn):
    """Consenso marketing principale (facoltativo) e canali. Il principale passa
    dal marketing (invii in coda, evento a Yourang); ogni cambio va nel registro."""
    ctx = request.auth
    client = _client(ctx, client_id, writing=True)
    ip = ratelimit.client_ip(request)
    if data.marketing is not None:
        preferences.set_main_marketing(ctx.salon, client, data.marketing, source="dashboard", actor=ctx.user, ip=ip)
        client.refresh_from_db()
    if data.channels:
        preferences.set_channels(ctx.salon, client, dict(data.channels), source="dashboard", actor=ctx.user, ip=ip)
    return preferences.preferences_out(client)


# ---- Agenda ------------------------------------------------------------------


@router.get("/appointments/{int:appointment_id}/check", auth=staff_auth, response=AppointmentConsentCheckOut)
def appointment_check(request, appointment_id: int):
    """Avvisi per il dettaglio della visita: consensi informati dei suoi servizi
    non firmati (nella versione in uso) e allergie o controindicazioni dichiarate.
    Solo avvisi: niente si blocca. Permesso «agenda» o «clienti»; col solo
    «agenda» la dichiarazione è ridotta all'avviso (senza farmaci, note e chi
    l'ha aggiornata)."""
    ctx = request.auth
    if not (has_scope(ctx, "agenda") or has_scope(ctx, "clients")):
        raise HttpError(403, "Permesso mancante: agenda")
    appointment = salon_get(Appointment.objects.select_related("client", "salon"), ctx, appointment_id)
    # Come ogni endpoint di una visita: quella di un'altra sede è un 404 per chi
    # è limitato ad alcune sedi (chi le vede tutte non cambia niente).
    visible_or_404(ctx, appointment)
    result = checks.appointment_check(appointment)
    profile = result["health"]
    # Col solo permesso agenda l'avviso, non l'intera dichiarazione di salute.
    present = health_out if has_scope(ctx, "clients") else health_alert_out
    return {
        "missing": result["missing"],
        "has_alerts": result["has_alerts"],
        "health": present(profile) if result["has_alerts"] else None,
    }


# ---- Web app cliente ---------------------------------------------------------


@router.get("/client/settings", auth=client_auth, response=ClientAppConsentSettingsOut)
def client_settings(request):
    """Cosa mostra l'app: la voce «Privacy e consensi» del Profilo e la
    dichiarazione di salute. Risponde sempre (anche spento): è la domanda che
    il Profilo fa per decidere se mostrare la voce."""
    ctx = request.auth
    return {
        "app_enabled": app_settings.app_enabled(ctx.salon),
        "health_enabled": app_settings.health_enabled(ctx.salon),
    }


@router.get("/client/overview", auth=client_auth, response=ClientAppConsentsOut)
def client_overview(request):
    """I moduli da firmare e firmati, le preferenze marketing e la dichiarazione di
    salute della cliente (`null` se il salone non la raccoglie dall'app). I
    consensi informati compaiono solo se generali o legati a una sua visita in
    arrivo. 404 se «Privacy e consensi» non è acceso."""
    ctx = request.auth
    app_settings.require_app(ctx.salon)
    client = ctx.client
    rows = checks.documents_for_client(client, for_app=True)
    return {
        "documents": [status_row(d, s, client) for d, s in rows],
        "signatures": [signature_out(s, for_client=True) for s in signatures.signatures_of(client)],
        "health": health_out(health.profile_of(client)) if app_settings.health_enabled(ctx.salon) else None,
        "preferences": preferences.preferences_out(client),
    }


@router.get("/client/documents/{int:document_id}", auth=client_auth, response=ConsentDocumentOut)
def client_document(request, document_id: int):
    """Il testo di un modulo: uno in uso e attivo, o una versione che ha firmato."""
    ctx = request.auth
    app_settings.require_app(ctx.salon)
    doc = ConsentDocument.objects.filter(salon=ctx.salon, id=document_id).first()
    if doc is None or not (
        (doc.is_current and doc.is_active)
        or ConsentSignature.objects.filter(client=ctx.client, document=doc).exists()
    ):
        raise HttpError(404, "Modulo non trovato")
    return document_out(doc)


@router.get("/client/signatures/{int:signature_id}", auth=client_auth, response=ConsentSignatureDetailOut)
def client_signature_detail(request, signature_id: int):
    """Una sua firma, con il testo firmato."""
    ctx = request.auth
    app_settings.require_app(ctx.salon)
    sig = ConsentSignature.objects.select_related("document").filter(
        salon=ctx.salon, client=ctx.client, id=signature_id
    ).first()
    if sig is None:
        raise HttpError(404, "Firma non trovata")
    return signature_out(sig, detail=True, for_client=True)


@router.post("/client/signatures", auth=client_auth, response=ConsentSignatureOut)
def client_sign(request, data: ConsentClientSignIn):
    """La cliente firma dall'app: col dito, o con la spunta per i moduli senza firma.
    `health` solo se il salone raccoglie la dichiarazione dall'app (altrimenti 400)."""
    ctx = request.auth
    app_settings.require_app(ctx.salon)
    _client_write_limit(ctx)
    if data.health and not app_settings.health_enabled(ctx.salon):
        # La dichiarazione di salute dall'app la decide il titolare: un client
        # che la manda comunque non la deve far salvare di nascosto.
        raise HttpError(400, app_settings.HEALTH_OFF)
    document = ConsentDocument.objects.filter(salon=ctx.salon, id=data.document_id).first()
    if document is None:
        raise HttpError(404, "Modulo non trovato")
    declared, copy = _health_in(data.health)
    sig = signatures.sign_document(
        ctx.salon,
        ctx.client,
        document,
        channel=ConsentSignature.Channel.APP,
        lang=data.lang,
        signer_name=data.signer_name,
        signature_png=data.signature_png,
        accepted=data.accepted,
        ip=ratelimit.client_ip(request),
        user_agent=_user_agent(request),
        health=declared,
        health_copy=copy,
        content_hash=data.content_hash,
    )
    return signature_out(sig, for_client=True)


@router.put("/client/preferences", auth=client_auth, response=MarketingPrefsOut)
def client_preferences(request, data: MarketingPrefsIn):
    """Le sue preferenze: consenso marketing principale e canali, revocabili con un tocco."""
    ctx = request.auth
    app_settings.require_app(ctx.salon)
    _client_write_limit(ctx)
    client = ctx.client
    ip = ratelimit.client_ip(request)
    if data.marketing is not None:
        preferences.set_main_marketing(ctx.salon, client, data.marketing, source="app", ip=ip)
        client.refresh_from_db()
    if data.channels:
        preferences.set_channels(ctx.salon, client, dict(data.channels), source="app", ip=ip)
    return preferences.preferences_out(client)


@router.put("/client/health", auth=client_auth, response=HealthOut)
def client_health(request, data: HealthIn):
    """La sua dichiarazione di salute (allergie, sensibilità, controindicazioni…).
    404 se il salone non la raccoglie dall'app."""
    ctx = request.auth
    app_settings.require_health(ctx.salon)
    _client_write_limit(ctx)
    declared, copy = _health_in(data)
    profile = health.update_health(ctx.salon, ctx.client, declared, source="app", copy=copy)
    return health_out(profile)
