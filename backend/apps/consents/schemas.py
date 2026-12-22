"""Schemi d'ingresso e d'uscita dei consensi: moduli, firme, salute, preferenze.

I nomi hanno il prefisso «Consent»/«Health»: django-ninja chiama i componenti
OpenAPI con il nome della classe, e due `DocumentOut` di app diverse si
sovrascriverebbero.
"""

from datetime import datetime
from typing import Literal, Optional

from ninja import Schema
from pydantic import Field

ConsentKind = Literal["privacy", "informed", "marketing", "other"]
SignatureChannel = Literal["tablet", "paper", "staff"]
Pregnancy = Literal["", "no", "pregnant", "breastfeeding"]
# Una firma disegnata in PNG, come data URL: qualche decina di KB (il tetto
# vero, sui byte, lo controlla signatures.decode_signature_png).
MAX_SIGNATURE_CHARS = 900_000
MAX_DOC_TEXT = 60_000
MAX_HEALTH_TEXT = 2000


# ---- Impostazioni --------------------------------------------------------------


class ConsentSettingsOut(Schema):
    """Gli interruttori della web app, spenti di serie. `app_enabled`: «Privacy e
    consensi» nel Profilo dell'app (moduli da firmare col dito, firmati, canali
    delle promozioni); `app_health`: la dichiarazione di salute dall'app (vale
    solo con `app_enabled`). Spenti, l'app è quella di prima e gli endpoint
    `/client/...` rispondono 404. Il lato staff non dipende da qui."""

    app_enabled: bool
    app_health: bool
    updated_at: Optional[datetime] = None


class ConsentSettingsIn(Schema):
    """Solo i campi presenti cambiano."""

    app_enabled: Optional[bool] = None
    app_health: Optional[bool] = None


class ClientAppConsentSettingsOut(Schema):
    """Cosa la web app mostra alla cliente: `app_enabled` (la voce «Privacy e
    consensi» del Profilo) e `health_enabled` (la dichiarazione di salute)."""

    app_enabled: bool
    health_enabled: bool


# ---- Moduli ------------------------------------------------------------------


class ConsentDocumentIn(Schema):
    """Un modulo nuovo. `service_ids`: i trattamenti per cui serve (consenso informato)."""

    kind: ConsentKind = "other"
    title_it: str = Field(max_length=200)
    title_en: str = Field("", max_length=200)
    body_it: str = Field(max_length=MAX_DOC_TEXT)
    body_en: str = Field("", max_length=MAX_DOC_TEXT)
    warnings_it: str = Field("", max_length=MAX_DOC_TEXT)
    warnings_en: str = Field("", max_length=MAX_DOC_TEXT)
    requires_signature: bool = True
    service_ids: list[int] = Field(default_factory=list, max_length=500)


class ConsentDocumentUpdateIn(Schema):
    """Modifica: solo i campi presenti. Se la versione è già stata firmata e cambia
    il testo nasce la versione successiva (la risposta ha `new_version: true`).
    `service_ids` assente = servizi invariati."""

    kind: Optional[ConsentKind] = None
    title_it: Optional[str] = Field(None, max_length=200)
    title_en: Optional[str] = Field(None, max_length=200)
    body_it: Optional[str] = Field(None, max_length=MAX_DOC_TEXT)
    body_en: Optional[str] = Field(None, max_length=MAX_DOC_TEXT)
    warnings_it: Optional[str] = Field(None, max_length=MAX_DOC_TEXT)
    warnings_en: Optional[str] = Field(None, max_length=MAX_DOC_TEXT)
    requires_signature: Optional[bool] = None
    is_active: Optional[bool] = None
    service_ids: Optional[list[int]] = Field(None, max_length=500)


class ConsentDocumentOut(Schema):
    """Una versione di un modulo. `series` è comune a tutte le sue versioni;
    `is_current` indica quella in uso; `signatures_count` c'è negli elenchi."""

    id: int
    series: str
    version: int
    is_current: bool
    is_active: bool
    kind: str
    title_it: str
    title_en: str
    body_it: str
    body_en: str
    warnings_it: str
    warnings_en: str
    requires_signature: bool
    service_ids: list[int]
    content_hash: str
    published_at: datetime
    updated_at: datetime
    signatures_count: Optional[int] = None


class ConsentDocumentSaveOut(Schema):
    """Il modulo dopo la modifica: la versione in uso, e se è nuova."""

    document: ConsentDocumentOut
    new_version: bool


class ConsentDocumentRemoveOut(Schema):
    """`archived`: il modulo era già stato firmato e resta in archivio con le
    sue firme; falso = eliminato (mai firmato)."""

    ok: bool = True
    archived: bool


# ---- Stato della cliente rispetto ai moduli -----------------------------------


class ConsentStatusOut(Schema):
    """Un modulo in uso con lo stato della cliente: `signed` (versione in uso),
    `outdated` (firmata una versione vecchia), `missing`.
    `consent_withdrawn`: ha firmato (privacy o marketing), ma il consenso della
    scheda è spento, perché tolto dopo dalla scheda o dall'app; la firma resta
    valida come prova. `consent_withdrawn_at`: quando, se si sa."""

    document_id: int
    kind: str
    title_it: str
    title_en: str
    version: int
    requires_signature: bool
    service_ids: list[int]
    status: str
    consent_withdrawn: bool = False
    consent_withdrawn_at: Optional[str] = None


# ---- Salute (ingresso: serve anche alla firma) ------------------------------


class HealthIn(Schema):
    """Dichiarazione di salute: solo i campi presenti cambiano.
    `expected_updated_at`: la data (`updated_at`) della copia che si aveva
    davanti, null se non c'era ancora una dichiarazione: 412 se nel frattempo
    è cambiata. Assente = non si confronta."""

    allergies: Optional[str] = Field(None, max_length=MAX_HEALTH_TEXT)
    sensitivities: Optional[str] = Field(None, max_length=MAX_HEALTH_TEXT)
    contraindications: Optional[str] = Field(None, max_length=MAX_HEALTH_TEXT)
    medications: Optional[str] = Field(None, max_length=MAX_HEALTH_TEXT)
    pregnancy: Optional[Pregnancy] = None
    notes: Optional[str] = Field(None, max_length=MAX_HEALTH_TEXT)
    expected_updated_at: Optional[datetime] = None


# ---- Firme -------------------------------------------------------------------


class ConsentSignIn(Schema):
    """Firma raccolta in salone. `signature_png`: data URL PNG del disegno
    (obbligatoria se il modulo la chiede, tranne con `channel: paper`).
    `health`: la dichiarazione di salute confermata insieme alla firma; con
    `expected_updated_at`, 412 se è cambiata nel frattempo (la firma non si
    registra), anche quando non porta altri campi.
    `content_hash`: l'impronta del testo mostrato alla cliente (409 se il
    modulo è stato corretto nel frattempo; assente = non si confronta)."""

    document_id: int
    channel: SignatureChannel = "tablet"
    lang: Literal["it", "en"] = "it"
    signer_name: str = Field("", max_length=160)
    signature_png: str = Field("", max_length=MAX_SIGNATURE_CHARS)
    accepted: bool = False
    appointment_id: Optional[int] = None
    health: Optional[HealthIn] = None
    content_hash: Optional[str] = Field(None, max_length=64)


class ConsentClientSignIn(Schema):
    """Firma dall'app: il disegno col dito (`signature_png`) o, per i moduli senza
    firma, l'accettazione (`accepted: true`). `content_hash`: l'impronta del
    testo letto (409 se nel frattempo è cambiato). `health` con
    `expected_updated_at`: 412 se la dichiarazione è cambiata nel frattempo."""

    document_id: int
    lang: Literal["it", "en"] = "it"
    signer_name: str = Field("", max_length=160)
    signature_png: str = Field("", max_length=MAX_SIGNATURE_CHARS)
    accepted: bool = False
    health: Optional[HealthIn] = None
    content_hash: Optional[str] = Field(None, max_length=64)


class ConsentRevokeIn(Schema):
    reason: str = Field("", max_length=300)


class ConsentSignatureOut(Schema):
    """Una firma. `valid` falso = revocata (`revoked_at`, `revoked_reason`: vuoto
    nelle risposte all'app della cliente).
    `hash_matches`: l'impronta del testo firmato coincide con quella del modulo."""

    id: int
    document_id: int
    document_kind: str
    document_title_it: str
    document_title_en: str
    document_version: int
    document_is_current: bool
    signed_at: datetime
    channel: str
    lang: str
    signer_name: str
    has_image: bool
    valid: bool
    revoked_at: Optional[datetime] = None
    revoked_reason: str
    appointment_id: Optional[int] = None
    content_hash: str
    hash_matches: bool
    actor_name: Optional[str] = None


class ConsentSignatureDetailOut(ConsentSignatureOut):
    """La firma con il testo della versione firmata, l'immagine (URL firmato e a
    scadenza) e la dichiarazione di salute com'era al momento della firma."""

    image_url: Optional[str] = None
    document: ConsentDocumentOut
    health_snapshot: dict
    ip: Optional[str] = None
    user_agent: Optional[str] = None


# ---- Salute ------------------------------------------------------------------


class HealthOut(Schema):
    """`declared` falso = la cliente non ha mai dato una dichiarazione.
    `has_alerts`: allergie, sensibilità, controindicazioni, gravidanza o allattamento."""

    allergies: str
    sensitivities: str
    contraindications: str
    medications: str
    pregnancy: str
    notes: str
    declared: bool
    has_alerts: bool
    updated_at: Optional[datetime] = None
    updated_by_name: str = ""
    updated_via: str = ""


class HealthRevisionOut(Schema):
    id: int
    changed_at: datetime
    changed_fields: list[str]
    data: dict
    source: str
    changed_by_name: str


# ---- Preferenze marketing --------------------------------------------------------


class ChannelPrefOut(Schema):
    """`allowed`: la scelta della cliente sul canale; `effective`: ammesso davvero
    (consenso principale e canale)."""

    channel: str
    allowed: bool
    effective: bool
    updated_at: Optional[datetime] = None


class MarketingPrefsOut(Schema):
    marketing: bool
    marketing_at: Optional[str] = None
    marketing_revoked_at: Optional[str] = None
    channels: list[ChannelPrefOut]


class MarketingPrefsIn(Schema):
    """`marketing`: il consenso principale (assente = invariato); `channels`:
    {whatsapp|email|sms|phone: bool}, solo quelli da cambiare."""

    marketing: Optional[bool] = None
    channels: dict[Literal["whatsapp", "email", "sms", "phone"], bool] = Field(default_factory=dict)


class ConsentEventOut(Schema):
    """Una riga del registro dei consensi. `source`: dashboard | app | signature |
    import | "" (scheda cliente o modulo contatti)."""

    id: int
    kind: str
    channel: str
    document_id: Optional[int] = None
    document_title_it: str
    document_title_en: str
    granted: bool
    at: datetime
    source: str
    actor_name: str
    note: str


# ---- Riepiloghi --------------------------------------------------------------


class ClientConsentsOut(Schema):
    """Tutto quello che la scheda «Moduli e salute» mostra, in una risposta.
    `app_enabled` / `app_health`: se la cliente può firmare e dare la
    dichiarazione di salute anche dall'app (impostazioni del salone)."""

    documents: list[ConsentStatusOut]
    signatures: list[ConsentSignatureOut]
    health: HealthOut
    preferences: MarketingPrefsOut
    events: list[ConsentEventOut]
    app_enabled: bool = False
    app_health: bool = False


class ClientAppConsentsOut(Schema):
    """La pagina «Privacy e consensi» dell'app: moduli da firmare e firmati,
    preferenze, dichiarazione di salute (`null` se il salone non la raccoglie
    dall'app)."""

    documents: list[ConsentStatusOut]
    signatures: list[ConsentSignatureOut]
    health: Optional[HealthOut] = None
    preferences: MarketingPrefsOut


class AppointmentConsentMissingOut(Schema):
    document_id: int
    title_it: str
    title_en: str
    version: int
    status: str
    service_ids: list[int]


class AppointmentConsentCheckOut(Schema):
    """Avvisi per il dettaglio della visita (solo avvisi: nulla si blocca).
    `missing`: consensi informati dei suoi servizi non firmati nella versione in
    uso; `health` c'è solo se la cliente ha qualcosa da segnalare."""

    missing: list[AppointmentConsentMissingOut]
    has_alerts: bool
    health: Optional[HealthOut] = None
