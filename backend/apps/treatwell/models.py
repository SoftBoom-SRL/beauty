"""Collegamento con Treatwell Pro: chi è collegato, cosa corrisponde a cosa, cosa resta da scrivere.

Treatwell non ha API pubbliche: le sue chiamate le fa il plugin Chrome dal
browser del salone, con la sessione della reception. Il plugin resta collegato
al portale con un WebSocket (`consumers.py`), porta qui le modifiche fatte su
Treatwell e riceve da qui le operazioni da eseguire là.
"""

from django.db import models

from apps.core.models import TimeStampedModel

SOURCE = "treatwell"


class TreatwellConnection(TimeStampedModel):
    """Il collegamento di una sede del salone con il suo salone su Treatwell Pro.

    Uno per salone finché il titolare non collega un'altra sede: un centro con
    due venue su Treatwell (Milano e Monza) ne sincronizzava una sola, e a Monza
    Treatwell e il portale si prenotavano a vicenda lo stesso orario (rilievo #3).
    Ogni collegamento ha la sua chiave del plugin (un computer per sede), la sua
    venue, la sua sede, il suo abbinamento e le sue scritture, spente di serie.
    Con più collegamenti ognuno ha una sede sua: «tutte le sedi» (senza sede)
    vale solo per il collegamento unico.
    """

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="treatwell_connections")
    # La sede del salone che corrisponde al salone su Treatwell: le prenotazioni
    # prese là arrivano in questa sede, e là si prenotano solo le visite di
    # questa sede (vedi `mapping.location_for` e `mapping.serves`). Vuota =
    # come prima delle sedi: arrivi nella sede principale, verso Treatwell le
    # visite di tutte le sedi. Una sede cancellata torna a vuota (SET_NULL).
    location = models.ForeignKey(
        "core.Location", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # Chiave del plugin: si salva solo l'impronta (come le chiavi dell'assistente
    # vocale e delle automazioni). Il plugin la riceve una volta, in cambio del
    # codice di collegamento mostrato in dashboard.
    bridge_key_hash = models.CharField(max_length=64, unique=True, null=True, blank=True)
    bridge_key_created_at = models.DateTimeField(null=True, blank=True)
    # Codice di 6 cifre per collegare il plugin: impronta, scadenza, tentativi.
    pairing_code_hash = models.CharField(max_length=64, blank=True, default="")
    pairing_expires_at = models.DateTimeField(null=True, blank=True)
    # Il salone su Treatwell, fissato al primo collegamento: un plugin con il
    # login di un altro salone Treatwell viene rifiutato (portale multi-salone).
    venue_id = models.PositiveBigIntegerField(null=True, blank=True)
    treatwell_user = models.CharField(max_length=120, blank=True, default="")
    plugin_version = models.CharField(max_length=20, blank=True, default="")
    # Stato dal vivo, scritto dal processo dei WebSocket.
    online = models.BooleanField(default=False)
    treatwell_logged_in = models.BooleanField(default=False)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    last_change_at = models.DateTimeField(null=True, blank=True)
    # Le scritture su Treatwell partono spente: il titolare le accende dopo aver
    # controllato l'abbinamento di operatrici e servizi.
    writes_enabled = models.BooleanField(default=False)
    # Da quando sono accese: il recupero di ciò che non è arrivato là (vedi
    # `outbound.touched_since`) non deve disdire le visite annullate qui per
    # prova, quando Treatwell era ancora l'agenda vera.
    writes_since = models.DateTimeField(null=True, blank=True)
    # Ultimo elenco di operatrici e servizi di Treatwell mandato dal plugin:
    # serve alla dashboard per mostrare l'abbinamento con i nomi di Treatwell.
    catalog = models.JSONField(default=dict, blank=True)
    imported_at = models.DateTimeField(null=True, blank=True)
    # Fin dove sono arrivate qui le modifiche di Treatwell (per il recupero dopo
    # una pausa) e la copia dei dati di Treatwell che servono a scrivere là:
    # operatrici, servizi per operatrice, orari, chiusure, assenze.
    cursor = models.CharField(max_length=40, blank=True, default="")
    reference = models.JSONField(default=dict, blank=True)
    # Richieste della dashboard per il plugin ({"what": "import" | "catalog" |
    # "resync" | "reread", "at": quando, e dopo il primo tentativo "attempts" e
    # "retry_at"}). Si tolgono quando sono servite, non quando si cominciano
    # (06-23 della revisione del 22/12/2026; vedi `store.Store.take_request`).
    pending_requests = models.JSONField(default=list, blank=True)
    last_error = models.CharField(max_length=500, blank=True, default="")
    # Id delle operatrici di Treatwell che hanno prenotazioni rimaste fuori
    # dall'agenda perché qui non sono abbinate. Restano finché non lo sono:
    # l'avviso spariva da solo alla prima prenotazione di una collega (06-14
    # della revisione del 22/12/2026).
    unmapped_staff = models.JSONField(
        default=list, blank=True, db_default=models.Value([], models.JSONField())
    )
    # Dove stanno gli abbinamenti di questo collegamento (`ExternalRef.source`):
    # «treatwell» per il primo, quello di sempre, che resta com'era; un codice suo
    # («treatwell:…») per ogni sede collegata dopo. Su Treatwell operatrici,
    # servizi e clienti hanno id per venue: chi lavora in due sedi ha due id là, e
    # verso una venue va scritto il suo. `db_default`: il codice di prima, durante
    # il deploy, crea il collegamento senza conoscere il campo.
    ref_source = models.CharField(max_length=40, default=SOURCE, db_default=SOURCE)

    class Meta:
        verbose_name = "collegamento Treatwell"
        verbose_name_plural = "collegamenti Treatwell"
        constraints = [
            # Una sede, un collegamento: due venue nella stessa agenda si
            # prenoterebbero a vicenda le stesse visite.
            models.UniqueConstraint(fields=["salon", "location"], name="uniq_treatwell_connection_location"),
            # Al più un collegamento «per tutte le sedi» (senza sede) per salone
            # (PostgreSQL non confronta i NULL del vincolo qui sopra).
            models.UniqueConstraint(
                fields=["salon"],
                condition=models.Q(location__isnull=True),
                name="uniq_treatwell_connection_all_locations",
            ),
            # Un solo «primo collegamento» per salone, e abbinamenti mai condivisi.
            models.UniqueConstraint(fields=["salon", "ref_source"], name="uniq_treatwell_connection_source"),
        ]

    def __str__(self):
        return f"Treatwell · {self.salon}" + (f" · {self.location.name}" if self.location_id else "")

    @property
    def paired(self) -> bool:
        return bool(self.bridge_key_hash)

    @property
    def is_primary(self) -> bool:
        """Il primo collegamento del salone, quello di prima delle sedi.

        Le sue righe (visite collegate, operazioni) restano senza `connection`,
        come tutte quelle scritte prima: per un salone con un solo collegamento
        nel database non cambia niente.
        """
        return self.ref_source == SOURCE

    @property
    def owner(self):
        """Il valore di `connection` per le righe nuove di questo collegamento."""
        return None if self.is_primary else self

    def owned(self) -> dict:
        """Il filtro delle righe (visite collegate, operazioni) di questo collegamento."""
        return {"connection__isnull": True} if self.is_primary else {"connection": self}


class TreatwellAppointment(models.Model):
    """Un appuntamento di Treatwell e la visita dell'agenda che gli corrisponde.

    Una visita con più servizi diventa su Treatwell un appuntamento per servizio:
    `item_order` dice a quale riga della visita corrisponde. Le righe della
    visita si ricreano a ogni modifica, quindi il legame è con la visita e con
    la posizione, non con l'id della riga.

    I campi `remote_*` sono l'ultimo stato visto su Treatwell e portato qui: una
    modifica in arrivo si applica solo se cambia qualcosa rispetto a lì (come
    `YourangEventSync`), e la visita si riscrive su Treatwell solo se è diversa.
    Una modifica che qui non si può applicare (un'operatrice non abbinata) resta
    in `remote_pending`, e si riprova alla notizia dopo (vedi `follow.py`).
    """

    class Origin(models.TextChoices):
        TREATWELL = "treatwell", "Gestionale esterno"
        YOUTY = "youty", "Agenda del portale"

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="+")
    treatwell_id = models.PositiveBigIntegerField()
    # SET_NULL: una visita cancellata davvero («torna indietro» di una
    # creazione) lascia la riga, e da lì si sa che su Treatwell va disdetta.
    appointment = models.ForeignKey(
        "agenda.Appointment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="treatwell_links",
    )
    item_order = models.PositiveSmallIntegerField(default=0)
    origin = models.CharField(max_length=10, choices=Origin.choices)
    # Il collegamento (la venue) su cui sta l'appuntamento; vuoto = il primo
    # collegamento del salone, come tutte le righe scritte prima delle sedi.
    connection = models.ForeignKey(
        TreatwellConnection, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    remote_start = models.DateTimeField(null=True, blank=True)
    remote_staff_id = models.PositiveBigIntegerField(null=True, blank=True)
    remote_service_id = models.PositiveBigIntegerField(null=True, blank=True)
    remote_duration_min = models.PositiveIntegerField(null=True, blank=True)
    remote_state = models.CharField(max_length=20, blank=True, default="")
    remote_updated_at = models.DateTimeField(null=True, blank=True)
    # I `remote_*` (tranne lo stato) che là sono già cambiati e che la visita non ha
    # potuto seguire: {"remote_staff_id": …}. Scritti fra i `remote_*` sembrerebbero
    # una differenza nata qui, e il plugin annullerebbe là la modifica della reception.
    remote_pending = models.JSONField(default=dict, blank=True, db_default=models.Value({}, models.JSONField()))
    # Le differenze fra qui e là che vanno bene così ({"date", "time", "staff_id",
    # "service_id"}, coi valori di qui): ciò che gli abbiamo chiesto e ha scritto a
    # modo suo (un orario arrotondato), ciò che la visita non può seguire (là due
    # servizi si sovrappongono). Senza, il plugin lo richiederebbe a ogni giro. Una
    # modifica fatta là toglie quelle che riguarda.
    asked = models.JSONField(default=dict, blank=True, db_default=models.Value({}, models.JSONField()))
    # Non è più attivo perché l'abbiamo voluto da qui (disdetta, spostamento), non
    # perché l'ha deciso Treatwell: se la visita torna in agenda si riprenota.
    cancelled_by_us = models.BooleanField(default=False, db_default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["salon", "treatwell_id"], name="uniq_treatwell_appointment"),
        ]

    def __str__(self):
        return f"Treatwell #{self.treatwell_id} → {self.appointment_id}"


class TreatwellOp(models.Model):
    """Un'operazione da eseguire su Treatwell (la esegue il plugin, quando è collegato).

    Una sola operazione aperta per visita: una modifica che arriva prima che
    il plugin abbia eseguito la precedente la sostituisce (`superseded`), così
    su Treatwell finisce solo lo stato più recente.
    """

    class Kind(models.TextChoices):
        BOOK = "book", "Prenota"
        MOVE = "move", "Sposta"
        CANCEL = "cancel", "Disdici"

    class Status(models.TextChoices):
        PENDING = "pending", "Da inviare"
        SENT = "sent", "Inviata al plugin"
        DONE = "done", "Eseguita"
        FAILED = "failed", "Non riuscita"
        BLOCKED = "blocked", "Ferma"
        SUPERSEDED = "superseded", "Sostituita"

    OPEN_STATUSES = (Status.PENDING, Status.SENT, Status.BLOCKED)

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="+")
    appointment = models.ForeignKey(
        "agenda.Appointment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="treatwell_ops",
    )
    # Il collegamento il cui plugin la esegue; vuoto = il primo del salone, come
    # tutte le operazioni nate prima delle sedi.
    connection = models.ForeignKey(
        TreatwellConnection, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    payload = models.JSONField(default=dict)
    # Eseguita: gli appuntamenti scritti e tolti. Ancora da eseguire: che cosa
    # possono aver lasciato là i tentativi di cui non si sa l'esito (`tried`,
    # `drafts`: vedi `outbound._leftovers`).
    result = models.JSONField(default=dict, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    done_at = models.DateTimeField(null=True, blank=True)
    # Spiegazione per il titolare: perché è ferma, perché non è riuscita,
    # o il conflitto trovato su Treatwell (orario già occupato là).
    last_error = models.CharField(max_length=500, blank=True, default="")
    conflict = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["salon", "status"])]
        ordering = ["id"]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.appointment_id} · {self.status}"
