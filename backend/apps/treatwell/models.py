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
    """Il collegamento di un salone con il suo account Treatwell Pro (uno per salone)."""

    salon = models.OneToOneField("core.Salon", on_delete=models.CASCADE, related_name="treatwell")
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
    # "resync"}), consegnate alla prossima occasione e poi tolte.
    pending_requests = models.JSONField(default=list, blank=True)
    last_error = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        verbose_name = "collegamento Treatwell"
        verbose_name_plural = "collegamenti Treatwell"

    def __str__(self):
        return f"Treatwell · {self.salon}"

    @property
    def paired(self) -> bool:
        return bool(self.bridge_key_hash)


class TreatwellAppointment(models.Model):
    """Un appuntamento di Treatwell e la visita dell'agenda che gli corrisponde.

    Una visita con più servizi diventa su Treatwell un appuntamento per servizio:
    `item_order` dice a quale riga della visita corrisponde. Le righe della
    visita si ricreano a ogni modifica, quindi il legame è con la visita e con
    la posizione, non con l'id della riga.

    I campi `remote_*` sono l'ultimo stato visto su Treatwell: una modifica in
    arrivo si applica solo se cambia qualcosa rispetto a lì (come
    `YourangEventSync`), e la visita si riscrive su Treatwell solo se è diversa.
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
    remote_start = models.DateTimeField(null=True, blank=True)
    remote_staff_id = models.PositiveBigIntegerField(null=True, blank=True)
    remote_service_id = models.PositiveBigIntegerField(null=True, blank=True)
    remote_duration_min = models.PositiveIntegerField(null=True, blank=True)
    remote_state = models.CharField(max_length=20, blank=True, default="")
    remote_updated_at = models.DateTimeField(null=True, blank=True)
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
    kind = models.CharField(max_length=10, choices=Kind.choices)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    payload = models.JSONField(default=dict)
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
