from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Salon(TimeStampedModel):
    class Lang(models.TextChoices):
        IT = "it"
        EN = "en"

    name = models.CharField(max_length=120)
    slug = models.SlugField(unique=True)
    # Lo slug prima dell'ultimo cambio. Un salone attivato da una collega per
    # la cliente nasceva con lo slug della collega («maria-carbone»), e i link
    # dell'app cliente (`/<slug>`, `/<slug>/hook`) e i QR già dati alle clienti
    # si sarebbero rotti cambiandolo: così continuano a trovare il salone
    # (get_salon_by_slug). Lo scrive l'admin quando cambia lo slug.
    previous_slug = models.SlugField(unique=True, null=True, blank=True, editable=False)
    default_lang = models.CharField(max_length=2, choices=Lang.choices, default=Lang.IT)
    currency = models.CharField(max_length=3, default="EUR")
    # Salone dimostrativo, creato da `seed_demo` o da `seed_showcase`: è l'unico
    # che il loro `--reset` può cancellare (core.demo). Prima il reset cercava il
    # salone per slug e basta, e un salone vero chiamato «The Parlour» (slug
    # `the-parlour`, come quelli nati da «Accedi con Yourang») spariva con tutte
    # le sue clienti. Un salone dimostrativo non manda messaggi
    # (core.services.emit_event).
    is_demo = models.BooleanField(default=False, editable=False)
    # Chiave dell'agente vocale Yourang che prenota al telefono
    # (integrations.voice): solo l'impronta sha256, la chiave in chiaro la vede
    # il titolare una volta sola. Vuota = assistente vocale spento. Sul salone
    # e non sulla connessione OAuth: l'agente la connessione non la usa, e un
    # ricollegamento non deve spegnerlo. Scollegando Yourang si revoca.
    voice_api_key_hash = models.CharField(
        max_length=64, null=True, blank=True, unique=True, editable=False
    )
    voice_api_key_created_at = models.DateTimeField(null=True, blank=True, editable=False)
    # Spento da Impostazioni: resta spento finché qualcuno non lo riaccende da lì.
    # Senza, la prima sync dopo un ricollegamento a Yourang lo reinstallava, e
    # l'agente tornava a prenotare (05-07 della revisione del 22/12/2026).
    voice_switched_off = models.BooleanField(default=False, db_default=False, editable=False)
    # Strumenti dell'assistente che il salone NON permette (vuota = tutti):
    # cosa l'agente Yourang può leggere e fare, da Impostazioni › Assistente.
    voice_disabled_tools = models.JSONField(default=list, blank=True)
    # Chiave con cui uno strumento esterno (n8n, Make, Zapier) legge gli
    # appuntamenti in arrivo per mandare messaggi per trattamento
    # (integrations.automation_key). Separata da quella vocale: revocarne una
    # non deve spegnere l'altra. Solo l'impronta sha256; vuota = spenta.
    automation_api_key_hash = models.CharField(
        max_length=64, null=True, blank=True, unique=True, editable=False
    )
    automation_api_key_created_at = models.DateTimeField(null=True, blank=True, editable=False)

    def __str__(self):
        return self.name

    def clean(self):
        # Lo slug vecchio di un altro salone porterebbe qui le sue clienti:
        # get_salon_by_slug preferisce lo slug attuale all'alias.
        if Salon.objects.exclude(pk=self.pk).filter(previous_slug=self.slug).exists():
            raise ValidationError(
                {"slug": "È lo slug precedente di un altro salone: i suoi link vecchi porterebbero qui."}
            )

    @staticmethod
    def slug_taken(slug):
        """Lo slug è già di un salone, come slug attuale o come alias dei link vecchi."""
        return Salon.objects.filter(models.Q(slug=slug) | models.Q(previous_slug=slug)).exists()


class Location(TimeStampedModel):
    salon = models.ForeignKey(Salon, on_delete=models.CASCADE, related_name="locations")
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    is_default = models.BooleanField(default=False)
    # Sede in cui le clienti prenotano anche dalla web app. La predefinita lo è
    # sempre; le altre solo se il titolare lo sceglie: le sedi già esistenti
    # (create per la cassa, o che la reception non segue) non devono comparire
    # da sole nel passo «Scegli la sede» dell'app. `db_default`: il codice di
    # prima, durante il deploy, crea sedi senza conoscere il campo.
    bookable_online = models.BooleanField(default=False, db_default=False)
    # Quando è stata chiusa (null = aperta). Una sede con una storia non si
    # elimina: le chiavi verso di lei sono SET_NULL e «senza sede» vuol dire «di
    # tutte», così visite, incassi e operatrici della sede eliminata finivano
    # addosso a tutte le altre, senza ritorno (08-01 della revisione del
    # 22/12/2026). Chiusa (`core.locations`) esce da agenda, app e scelte, e la
    # sua storia resta sua: chi elenca le sedi fra cui scegliere usa
    # `services.open_locations`, chi legge lo storico le guarda tutte.
    closed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.salon.name} · {self.name}"


class SalonSettings(TimeStampedModel):
    """Branding white-label + ottimizzazione agenda (Impostazioni)."""

    class AgendaFill(models.TextChoices):
        FREE = "free", "Libero"
        MAX_REVENUE = "max_revenue", "Massimo incasso"

    class SlotRecovery(models.TextChoices):
        NOTIFY = "notify", "Avvisa"
        EXECUTE = "execute", "Esegui"

    class SlotInterval(models.IntegerChoices):
        MIN_15 = 15, "15 minuti"
        MIN_20 = 20, "20 minuti"
        MIN_30 = 30, "30 minuti"

    salon = models.OneToOneField(Salon, on_delete=models.CASCADE, related_name="settings")
    logo = models.ImageField(upload_to="branding/", blank=True, null=True)
    brand_color = models.CharField(max_length=7, default="#6366F1")
    # Testo mostrato nell'app cliente. Se `opening_hours_week` è compilato viene
    # generato da lì (vedi core.services.opening_hours_text).
    opening_hours = models.TextField(blank=True, default="")
    # Orari del centro per giorno: {"0": [["09:00","13:00"],["14:00","19:00"]], …, "6": []}
    # (0 = lunedì; lista vuota = chiuso). Fonte unica per agenda, app cliente e impostazioni.
    opening_hours_week = models.JSONField(default=dict, blank=True)
    # Orari propri delle sedi che non seguono quelli del salone (Impostazioni →
    # Sedi): {"<id della sede>": {"0": [["09:00","13:00"]], …}}, stesso formato
    # di `opening_hours_week`. Una sede che non c'è (o null, il codice di prima
    # durante un deploy) segue gli orari del salone. Stanno qui e non sulla
    # sede perché `staff.services.shift_windows` li legge per ogni operatrice e
    # ogni giorno: le impostazioni del salone le ha già lette (select_related),
    # una sede no, e la vista mese avrebbe pagato una query per operatrice.
    location_opening_hours = models.JSONField(null=True, blank=True)
    # "max_revenue" (default): la disponibilità proposta alle clienti evita i buchi
    # invendibili (slot adiacenti a prenotazioni e bordi turno); "free": tutti gli orari.
    agenda_fill = models.CharField(
        max_length=20, choices=AgendaFill.choices, default=AgendaFill.MAX_REVENUE
    )
    slot_recovery = models.CharField(
        max_length=20, choices=SlotRecovery.choices, default=SlotRecovery.NOTIFY
    )
    # Granularità delle fasce orarie: griglia agenda interna + base disponibilità booking.
    slot_interval_min = models.PositiveSmallIntegerField(
        choices=SlotInterval.choices, default=SlotInterval.MIN_15
    )
    # Il check-in avvia anche il trattamento: per i centri che non distinguono
    # l'arrivo della cliente dall'inizio del lavoro, nel dettaglio
    # dell'appuntamento c'è un bottone solo invece di due. `db_default`: vedi
    # automation_delay_seconds.
    checkin_starts_treatment = models.BooleanField(default=False, db_default=False)
    # Il segno «Nuova» (agenda, scheda, elenco clienti e filtro «Nuove»). Si
    # basa sulle visite chiuse in cassa e sui passaggi al banco: un salone che
    # usa solo l'agenda, o che ha importato la rubrica, vedrebbe «Nuova» su
    # clienti di sempre. Spento di serie: lo accende il titolare quando lo
    # storico in Youty è affidabile. `db_default`: vedi sopra.
    new_client_badge = models.BooleanField(default=False, db_default=False)
    # Informativa privacy del SALONE: il titolare del trattamento dei dati delle
    # clienti è il salone, non la piattaforma. Mostrata nel form pubblico /<slug>/hook.
    privacy_policy_url = models.URLField(blank=True, default="")
    # Chi è il titolare (ragione sociale, P.IVA, sede, email/PEC), testo libero.
    # Senza `privacy_policy_url` l'app cliente genera l'informativa su
    # /<slug>/privacy con questi dati: molti saloni non hanno un sito.
    privacy_holder = models.TextField(blank=True, default="")
    lastminute_discount_cap = models.PositiveSmallIntegerField(default=0)  # 0/10/20/30 %
    lastminute_monthly_budget = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    flexible_enabled = models.BooleanField(default=True)
    flexible_window_min = models.PositiveSmallIntegerField(default=30)
    flexible_reward_pct = models.PositiveSmallIntegerField(default=10)
    # Caparra con scadenza: minuti dalla prenotazione entro cui la caparra va
    # pagata, poi lo slot viene liberato (0 = mai). Il sollecito parte dopo
    # `deposit_reminder_minutes` (0 = nessun sollecito). Scelta del titolare.
    deposit_hold_minutes = models.PositiveSmallIntegerField(default=0)
    deposit_reminder_minutes = models.PositiveSmallIntegerField(default=0)
    # Ritardo di sicurezza prima che un evento dell'agenda parta verso Yourang
    # (0 = subito). In quei secondi l'evento resta trattenuto: se l'appuntamento
    # viene corretto — o l'azione annullata con «torna indietro» — alla cliente
    # arriva un messaggio solo, quello giusto. Vedi core.services.emit_event.
    # `db_default` anche nel database: durante un deploy (o dopo un deploy
    # fallito, quando Coolify tiene in piedi il container vecchio sul database
    # già migrato) il codice di prima crea le impostazioni senza questa colonna,
    # e senza un default lato database ogni INSERT falliva sul NOT NULL.
    automation_delay_seconds = models.PositiveSmallIntegerField(default=30, db_default=30)
    # Motivazioni di annullamento / no-show personalizzate dal titolare
    # (lista di stringhe; vuota = quelle predefinite della dashboard).
    cancel_reasons = models.JSONField(default=list, blank=True)
    no_show_reasons = models.JSONField(default=list, blank=True)
    # Bonus della «carta VIP»: chi carica almeno `min_amount` riceve `bonus` di
    # credito in più (paga 500 €, ha 600 € da spendere). Lista di
    # {"min_amount": "500.00", "bonus": "100.00"}, ordinata per soglia; vale la
    # soglia più alta raggiunta. Vuota (o null, il codice di prima durante un
    # deploy) = nessun bonus. Vedi marketing.gift_cards.vip_bonus_for.
    gift_card_bonus_rules = models.JSONField(default=list, blank=True, null=True)
    # «Exclusive Card»: iscrizione annuale a pagamento che dà uno sconto sui
    # prodotti finché è attiva. {"enabled": bool, "price": "30.00",
    # "renewal_price": "25.00", "product_discount_pct": 10}: `price` per chi si
    # iscrive (o torna dopo la scadenza), `renewal_price` per chi rinnova prima
    # della scadenza (l'anno si aggiunge alla scadenza attuale). Vuoto (o null,
    # il codice di prima durante un deploy) = non attiva. Vedi marketing.exclusive.
    exclusive_card = models.JSONField(default=dict, blank=True, null=True)
    # Stripe Connect: account del salone collegato dal titolare. Le caparre
    # online e gli addebiti no-show passano su questo account.
    stripe_account_id = models.CharField(max_length=64, blank=True, default="")
    stripe_connected_at = models.DateTimeField(null=True, blank=True)
    # Com'è l'account su Stripe (copiati da Account.details_submitted e
    # Account.charges_enabled): un account appena creato dal portale c'è, ma
    # finché il titolare non finisce i dati e Stripe non lo attiva non può
    # incassare. Si paga online solo con `stripe_charges_enabled`.
    # `db_default` come per automation_delay_seconds: il codice di prima, durante
    # un deploy, crea le impostazioni senza queste colonne.
    stripe_details_submitted = models.BooleanField(default=False, db_default=False)
    stripe_charges_enabled = models.BooleanField(default=False, db_default=False)

    def __str__(self):
        return f"Impostazioni · {self.salon.name}"


class DepositRule(TimeStampedModel):
    """SE etichetta/affidabilità → richiedi acconto (% o €). Prima regola che matcha vince."""

    class AmountType(models.TextChoices):
        PERCENT = "pct", "%"
        FIXED = "fixed", "€"

    salon = models.ForeignKey(Salon, on_delete=models.CASCADE, related_name="deposit_rules")
    name = models.CharField(max_length=120)
    conditions = models.JSONField(default=dict, blank=True)  # formato common.conditions
    amount_type = models.CharField(max_length=5, choices=AmountType.choices)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    priority = models.PositiveSmallIntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["priority", "id"]

    def __str__(self):
        return self.name


class ActivityLog(models.Model):
    """Registro attività: ogni azione rilevante scrive una riga (vedi core.services.log_activity)."""

    salon = models.ForeignKey(Salon, on_delete=models.CASCADE, related_name="activity_logs")
    location = models.ForeignKey(
        Location, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    actor_name = models.CharField(max_length=120, blank=True)
    type = models.CharField(max_length=60)  # es. appointment.created, stock.adjusted
    summary = models.CharField(max_length=255)
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["salon", "-created_at"])]

    def __str__(self):
        return f"[{self.type}] {self.summary}"


class OutboxEvent(models.Model):
    """Eventi di dominio destinati alla piattaforma Yourang (WhatsApp/automazioni).

    Il comando `flush_outbox` li consegna a YOURANG_API_URL (il motore è in
    core.outbox); finché l'URL non è configurato restano accodati qui.
    """

    class Status(models.TextChoices):
        PENDING = "pending"
        SENDING = "sending"  # preso in carico da un worker
        SENT = "sent"
        FAILED = "failed"
        # Sostituito da un evento successivo sullo stesso oggetto (o annullato
        # con «torna indietro») mentre era ancora trattenuto dal ritardo: non
        # verrà mai consegnato. Resta a database perché quando il titolare
        # chiede «perché non è partito il messaggio?» la risposta si vede qui.
        SUPERSEDED = "superseded"
        # Non più consegnabile: il momento di cui parlava è passato (un OTP di
        # ieri, la conferma di una visita già iniziata, una campagna di mesi fa)
        # prima che la consegna riuscisse. Vedi core.outbox.expire_stale.
        EXPIRED = "expired"
        # Evento di un salone dimostrativo (`Salon.is_demo`): nasce così e non
        # parte mai. Le clienti di una demo sono inventate, ma il numero che
        # chi prova il gestionale scrive su una scheda può essere quello di una
        # persona vera, che si vedeva arrivare conferme e promemoria di un
        # salone mai sentito. Resta a database, come i sostituiti, perché alla
        # domanda «perché non è partito?» la risposta si veda (`last_error`).
        SKIPPED = "skipped", "Non inviato: salone dimostrativo"

    salon = models.ForeignKey(Salon, on_delete=models.CASCADE, related_name="outbox_events")
    event_type = models.CharField(max_length=60)  # es. appointment.created, client.otp
    payload = models.JSONField(default=dict, blank=True)
    # Oggetto a cui l'evento si riferisce (es. "appointment:42"): due eventi con
    # la stessa chiave ancora trattenuti si FONDONO invece di partire entrambi,
    # e il worker li consegna nell'ordine in cui sono nati.
    # `db_default` perché il codice di prima del deploy crea eventi senza
    # questa colonna: senza default lato database ogni OTP, conferma o
    # spostamento rispondeva 500 finché girava il container vecchio.
    coalesce_key = models.CharField(max_length=80, blank=True, default="", db_default="")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    # Prima di questo istante l'evento non viene ritentato: l'attesa raddoppia a
    # ogni tentativo. Senza, un worker con intervallo di 5 secondi bruciava tutti
    # e otto i tentativi in quaranta secondi di disservizio e marcava come persi
    # messaggi che sarebbero arrivati benissimo un minuto dopo.
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    # Da quando l'evento è consegnabile: la fine della trattenuta (un messaggio
    # programmato, il ritardo di sicurezza dell'agenda) o la creazione. Serve a
    # misurare quanto è vecchio un messaggio: `next_attempt_at` viene riscritto
    # a ogni ritentativo, e `created_at` di una campagna programmata per sabato
    # è di giorni prima — la si sarebbe data per scaduta al primo intoppo.
    due_at = models.DateTimeField(null=True, blank=True)
    # Istante in cui un worker ha preso in carico l'evento: serve a recuperare
    # quelli rimasti appesi perché il processo è morto durante l'invio.
    claimed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["status", "next_attempt_at"]),
            models.Index(fields=["salon", "coalesce_key", "status"]),
        ]

    def __str__(self):
        return f"{self.event_type} ({self.status})"


class RateLimitCounter(models.Model):
    """Contatore delle finestre di rate limit.

    Sta su una tabella propria e non sulla cache: `DatabaseCache.incr()` eredita
    da `BaseCache` la sequenza leggi-poi-scrivi, quindi due richieste simultanee
    leggono lo stesso valore e ne scrivono lo stesso incremento — un limite di 5
    ne lascia passare molti di più, che è esattamente il caso da fermare. La
    stessa scrittura riporta inoltre la scadenza al TIMEOUT predefinito (300
    secondi), perciò una finestra chiesta di un'ora durava cinque minuti.

    Qui l'incremento è una singola UPDATE ... SET count = count + 1, eseguita dal
    database, e la scadenza è un campo nostro che nessuno riscrive per sbaglio.
    """

    key = models.CharField(max_length=200, primary_key=True)
    count = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField()

    class Meta:
        indexes = [models.Index(fields=["expires_at"])]

    def __str__(self):
        return f"{self.key} = {self.count}"


class SubmittedRequest(models.Model):
    """Un incasso o una prenotazione dall'app, con la chiave che li riconosce se arrivano due volte.

    La scrive `core.once` nella stessa transazione: se la registrazione non
    riesce non resta neanche la chiave, e lo stesso invio si può ripetere.
    """

    salon = models.ForeignKey(Salon, on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=64)
    # Che cosa si registrava («pos», «top_up:12», «app_booking:7»…): serve a chi legge la tabella.
    kind = models.CharField(max_length=40)
    # Impronta della richiesta: con la stessa chiave un conto diverso non è una ripetizione.
    fingerprint = models.CharField(max_length=64)
    result_id = models.BigIntegerField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["salon", "key"], name="submitted_request_once")]
        indexes = [models.Index(fields=["created_at"])]

    def __str__(self):
        return f"{self.kind} → {self.result_id}"


class ExternalRef(models.Model):
    """Id di un record in un altro gestionale (AreaBeauty, Treatwell…) → record di beauty.

    Serve agli import: rifare l'import non crea doppioni, e vendite, coupon e
    schede del vecchio gestionale si ricollegano a clienti e appuntamenti già
    portati. Una tabella sola per tutti i modelli (`content_type` + `object_id`)
    invece di un campo su ognuno. Le funzioni sono in `core.external_refs`.
    """

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="+")
    # Il gestionale d'origine ("areabeauty") e il tipo di record là ("cliente",
    # "appuntamento", "vendita"…): lo stesso id può esistere in tipi diversi.
    source = models.CharField(max_length=40)
    kind = models.CharField(max_length=40)
    external_id = models.CharField(max_length=120)
    content_type = models.ForeignKey(
        "contenttypes.ContentType", on_delete=models.CASCADE, related_name="+"
    )
    object_id = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["salon", "source", "kind", "external_id"],
                name="uniq_external_ref",
            ),
        ]
        indexes = [models.Index(fields=["content_type", "object_id"])]

    def __str__(self):
        return f"{self.source}/{self.kind}/{self.external_id} → {self.content_type_id}:{self.object_id}"
