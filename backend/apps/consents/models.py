"""Moduli da firmare, firme, dichiarazione di salute e preferenze marketing per canale.

Si affianca a `Client.consents` senza cambiarne il significato: quel JSON
resta il consenso marketing «principale» (il cancello che leggono audience,
automazioni e Yourang) e il flag privacy della scheda. Qui stanno le prove:
quale testo, in quale versione, firmato quando, da dove e con quale firma; le
dichiarazioni di salute con ogni loro revisione; le preferenze per canale, che
restringono il consenso principale e non lo sostituiscono.

Tutto è nuovo e additivo: un salone che non crea moduli non ha righe qui, e
senza righe ogni lettura risponde come prima (nessun modulo da firmare, tutti i
canali ammessi dal consenso principale).

Consumato da: clients (scheda «Moduli e salute»), agenda (avviso nel dettaglio
della visita), marketing.consent (preferenze per canale nell'evento a Yourang),
automations (i messaggi WhatsApp di marketing rispettano il canale).
"""

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class ConsentSettings(models.Model):
    """Cosa offre alla cliente la web app sui consensi: tutto spento di serie.

    «Privacy e consensi» nell'app raccoglie dati che il salone, titolare del
    trattamento, deve aver deciso di raccogliere: la dichiarazione di salute è
    un dato sanitario (art. 9 GDPR) e i canali marketing sono una promessa
    («non ti scriviamo su SMS») che il salone deve poter mantenere. Un salone
    che non accende niente non vede cambiare la sua web app (niente voce nel
    Profilo, gli endpoint della cliente rispondono 404); il lato staff (moduli,
    firma in salone, scheda «Moduli e salute») non dipende da qui.
    Nasce al primo salvataggio: senza riga valgono questi default.
    """

    salon = models.OneToOneField(
        "core.Salon", on_delete=models.CASCADE, related_name="consent_settings"
    )
    # «Privacy e consensi» nel Profilo della web app: moduli da firmare col
    # dito, moduli firmati, canali delle promozioni.
    app_enabled = models.BooleanField(default=False, db_default=False)
    # La dichiarazione di salute dall'app (anche dentro la firma di un consenso
    # informato). Vale solo con `app_enabled`.
    app_health = models.BooleanField(default=False, db_default=False)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        verbose_name = "impostazioni dei consensi"
        verbose_name_plural = "impostazioni dei consensi"

    def __str__(self):
        return f"Consensi · {self.salon}"


class ConsentDocument(models.Model):
    """Una versione di un modulo: informativa privacy, consenso informato, marketing, altro.

    Tutte le versioni dello stesso modulo condividono `series`; quella in uso
    ha `is_current`. Una versione firmata almeno una volta non si modifica
    più: cambiarne il testo ne crea un'altra (documents.update_document), e la
    vecchia resta leggibile per sempre, perché è quella che la cliente ha
    firmato.
    """

    class Kind(models.TextChoices):
        PRIVACY = "privacy", "Informativa privacy"
        INFORMED = "informed", "Consenso informato"
        MARKETING = "marketing", "Consenso marketing"
        OTHER = "other", "Altro"

    salon = models.ForeignKey(
        "core.Salon", on_delete=models.CASCADE, related_name="consent_documents"
    )
    series = models.UUIDField(default=uuid.uuid4, db_index=True, editable=False)
    version = models.PositiveIntegerField(default=1)
    is_current = models.BooleanField(default=True)
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.OTHER)
    title_it = models.CharField(max_length=200)
    title_en = models.CharField(max_length=200, blank=True, default="")
    body_it = models.TextField()
    body_en = models.TextField(blank=True, default="")
    # Avvertenze e controindicazioni del trattamento: nel consenso informato
    # stanno in evidenza, sopra la firma.
    warnings_it = models.TextField(blank=True, default="")
    warnings_en = models.TextField(blank=True, default="")
    # Falso = basta l'accettazione (spunta); vero = serve la firma disegnata
    # (o il cartaceo registrato dallo staff).
    requires_signature = models.BooleanField(default=True)
    # Spento = archiviato: non si propone più, le firme restano.
    is_active = models.BooleanField(default=True)
    # Per quali trattamenti serve (consenso informato). Vuoto = nessun legame:
    # il modulo non compare negli avvisi dell'agenda.
    services = models.ManyToManyField(
        "catalog.Service", blank=True, related_name="consent_documents"
    )
    # sha256 del testo (titoli, corpo, avvertenze nelle due lingue): la firma ne
    # porta una copia, così si dimostra che il testo firmato è questo.
    content_hash = models.CharField(max_length=64, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["kind", "title_it", "id"]
        verbose_name = "modulo di consenso"
        verbose_name_plural = "moduli di consenso"
        constraints = [
            models.UniqueConstraint(
                fields=["series", "version"], name="uniq_consentdoc_series_version"
            ),
            # Una sola versione in uso per modulo: due «correnti» farebbero
            # firmare alla cliente un testo e mostrarne un altro allo staff.
            models.UniqueConstraint(
                fields=["series"],
                condition=models.Q(is_current=True),
                name="uniq_consentdoc_current",
            ),
        ]
        indexes = [models.Index(fields=["salon", "is_current", "is_active"])]

    def __str__(self):
        return f"{self.title_it} (v{self.version})"


def signature_path(instance, filename: str) -> str:
    # Prefisso riservato di common.media: l'immagine si scarica solo con l'URL
    # firmato, come le schede tecniche.
    return f"consent_signatures/{instance.salon_id}/{instance.client_id}/{filename}"


class ConsentSignature(models.Model):
    """La firma (o l'accettazione) di una versione esatta di un modulo.

    Firma elettronica SEMPLICE (art. 3 eIDAS): il disegno della firma, l'hash
    del testo, data e ora, IP e dispositivo. Non si cancella: la revoca la
    marca con data e motivo, e la prova di ciò che era stato firmato resta.
    """

    class Channel(models.TextChoices):
        TABLET = "tablet", "Tablet in salone"
        APP = "app", "App cliente"
        PAPER = "paper", "Modulo cartaceo"
        STAFF = "staff", "Registrato dallo staff"

    salon = models.ForeignKey(
        "core.Salon", on_delete=models.CASCADE, related_name="consent_signatures"
    )
    client = models.ForeignKey(
        "clients.Client", on_delete=models.CASCADE, related_name="consent_signatures"
    )
    # RESTRICT e non PROTECT: il modulo firmato non si elimina da solo (la
    # prova di cosa è stato firmato resta), ma il salone cancellato per intero
    # porta via anche firme e moduli invece di fermarsi su un ProtectedError.
    document = models.ForeignKey(
        ConsentDocument, on_delete=models.RESTRICT, related_name="signatures"
    )
    signed_at = models.DateTimeField(default=timezone.now)
    channel = models.CharField(max_length=10, choices=Channel.choices)
    # La lingua in cui la cliente ha letto il testo.
    lang = models.CharField(max_length=2, default="it")
    signature_image = models.FileField(upload_to=signature_path, null=True, blank=True)
    signer_name = models.CharField(max_length=160, blank=True, default="")
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True, default="")
    content_hash = models.CharField(max_length=64)
    # Chi l'ha raccolta in salone (vuoto se la cliente ha firmato dall'app).
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    appointment = models.ForeignKey(
        "agenda.Appointment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # Le dichiarazioni di salute com'erano al momento della firma: quelle che
    # la cliente ha confermato firmando, anche se poi cambiano.
    health_snapshot = models.JSONField(default=dict, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=300, blank=True, default="")
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        ordering = ["-signed_at", "-id"]
        verbose_name = "firma"
        verbose_name_plural = "firme"
        indexes = [models.Index(fields=["client", "document"])]

    def __str__(self):
        return f"Firma #{self.pk} · cliente {self.client_id} · {self.document}"

    @property
    def is_valid(self) -> bool:
        return self.revoked_at is None


class HealthProfile(models.Model):
    """La dichiarazione di salute della cliente: allergie, sensibilità, controindicazioni.

    Una per cliente; ogni modifica lascia una HealthProfileRevision con i
    valori nuovi, chi e da dove.
    """

    class Pregnancy(models.TextChoices):
        UNKNOWN = "", "Non dichiarato"
        NO = "no", "No"
        PREGNANT = "pregnant", "In gravidanza"
        BREASTFEEDING = "breastfeeding", "In allattamento"

    salon = models.ForeignKey(
        "core.Salon", on_delete=models.CASCADE, related_name="health_profiles"
    )
    client = models.OneToOneField(
        "clients.Client", on_delete=models.CASCADE, related_name="health_profile"
    )
    allergies = models.TextField(blank=True, default="")
    sensitivities = models.TextField(blank=True, default="")
    contraindications = models.TextField(blank=True, default="")
    medications = models.TextField(blank=True, default="")
    pregnancy = models.CharField(
        max_length=16, choices=Pregnancy.choices, blank=True, default=""
    )
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # dashboard | app | signature
    updated_via = models.CharField(max_length=12, blank=True, default="")

    class Meta:
        verbose_name = "dichiarazione di salute"
        verbose_name_plural = "dichiarazioni di salute"

    def __str__(self):
        return f"Salute · cliente {self.client_id}"


class HealthProfileRevision(models.Model):
    """Una modifica della dichiarazione di salute: i valori DOPO la modifica, append-only."""

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="+")
    client = models.ForeignKey(
        "clients.Client", on_delete=models.CASCADE, related_name="health_revisions"
    )
    data = models.JSONField(default=dict)
    changed_fields = models.JSONField(default=list)
    changed_at = models.DateTimeField(default=timezone.now)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    source = models.CharField(max_length=12, blank=True, default="")

    class Meta:
        ordering = ["-changed_at", "-id"]
        verbose_name = "revisione della dichiarazione di salute"
        verbose_name_plural = "revisioni della dichiarazione di salute"

    def __str__(self):
        return f"Revisione salute · cliente {self.client_id} · {self.changed_at:%Y-%m-%d %H:%M}"


class MarketingChannel(models.TextChoices):
    WHATSAPP = "whatsapp", "WhatsApp"
    EMAIL = "email", "Email"
    SMS = "sms", "SMS"
    PHONE = "phone", "Telefono"


class MarketingPreference(models.Model):
    """Preferenza della cliente su un canale di marketing.

    Nessuna riga = canale ammesso: il consenso principale
    (`Client.consents.marketing`) resta il cancello, i canali restringono.
    """

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="+")
    client = models.ForeignKey(
        "clients.Client", on_delete=models.CASCADE, related_name="marketing_preferences"
    )
    channel = models.CharField(max_length=10, choices=MarketingChannel.choices)
    allowed = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "preferenza marketing"
        verbose_name_plural = "preferenze marketing"
        constraints = [
            models.UniqueConstraint(
                fields=["client", "channel"], name="uniq_marketingpref_client_channel"
            )
        ]

    def __str__(self):
        return f"{self.channel} {'sì' if self.allowed else 'no'} · cliente {self.client_id}"


class ConsentEvent(models.Model):
    """Registro append-only dei consensi dati e revocati: cosa, quando, da dove, chi.

    `kind`: marketing (il consenso principale), channel (un canale), document
    (firma o revoca di un modulo), privacy (il flag privacy della scheda),
    reminders (conferme e promemoria WhatsApp, le automazioni). Nessun
    endpoint modifica o cancella queste righe.
    """

    class Kind(models.TextChoices):
        MARKETING = "marketing", "Consenso marketing"
        CHANNEL = "channel", "Canale marketing"
        DOCUMENT = "document", "Modulo"
        PRIVACY = "privacy", "Informativa privacy"
        REMINDERS = "reminders", "Promemoria WhatsApp"

    class Source(models.TextChoices):
        # Vuoto: righe scritte prima che ogni via dicesse da dove arriva il
        # cambio (la scheda cliente e il modulo contatti non lo dicevano).
        UNSPECIFIED = "", "Non indicata"
        DASHBOARD = "dashboard", "Dashboard"
        APP = "app", "App cliente"
        SIGNATURE = "signature", "Firma di un modulo"
        IMPORT = "import", "Import"
        FORM = "form", "Modulo contatti"

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="+")
    client = models.ForeignKey(
        "clients.Client", on_delete=models.CASCADE, related_name="consent_events"
    )
    kind = models.CharField(max_length=12, choices=Kind.choices)
    channel = models.CharField(max_length=10, blank=True, default="")
    document = models.ForeignKey(
        ConsentDocument,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    granted = models.BooleanField()
    at = models.DateTimeField(default=timezone.now)
    source = models.CharField(max_length=12, choices=Source.choices, blank=True, default="")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    ip = models.GenericIPAddressField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        ordering = ["-at", "-id"]
        verbose_name = "evento di consenso"
        verbose_name_plural = "registro dei consensi"
        indexes = [models.Index(fields=["client", "at"])]

    def __str__(self):
        return f"{self.kind} {'concesso' if self.granted else 'revocato'} · cliente {self.client_id}"
