"""Anagrafica operatrici, pattern di turno (a cicli di N settimane), assenze.

Consumato da: agenda (`staff.services.shift_windows` per la disponibilità),
sales (`SaleLine.operator`), insights (occupancy via `shift_windows`).
FK verso altre app sempre a stringa.
"""

from django.db import models


class Operator(models.Model):
    """Operatrice del salone (può o non può avere un login staff associato)."""

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="operators")
    location = models.ForeignKey(
        "core.Location",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="operators",
    )
    user = models.OneToOneField(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="operator_profile",
    )
    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=80)
    color = models.CharField(max_length=7, default="#A5B4FC")  # hex
    role_title = models.CharField(max_length=120, blank=True)
    services = models.ManyToManyField(
        "catalog.Service", blank=True, related_name="operators"
    )
    # Le clienti NUOVE (mai venute in salone) che prenotano questi servizi con
    # l'assistente Yourang vanno solo alle operatrici che li hanno qui. Il
    # salone voleva le manicure delle nuove a una collega, per lasciare
    # libera chi fa i trattamenti avanzati; le clienti abituali restano
    # come prima (qualsiasi operatrice idonea). Un servizio che nessuna ha
    # qui non ha regola. Vale solo fra le competenze (`services`).
    new_client_services = models.ManyToManyField(
        "catalog.Service", blank=True, related_name="new_client_operators"
    )
    hourly_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    cycle_weeks = models.PositiveSmallIntegerField(default=1)
    # Il rapporto di lavoro: da quando a quando è nel team (estremi compresi;
    # vuoto = nessun limite). Fuori da questi giorni non ha turni (vedi
    # `services.shift_windows`): il riempimento dei mesi passati contava i
    # turni di chi è arrivato dopo, come capacità vuota, e li sbagliava al
    # ribasso (il titolare, 16/10). Diverso da `active`: disattivarla la toglie
    # dagli elenchi, le date dicono quando ha lavorato.
    employed_from = models.DateField(null=True, blank=True)
    employed_until = models.DateField(null=True, blank=True)
    active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]
        verbose_name = "operatrice"
        verbose_name_plural = "operatrici"

    def __str__(self):
        return f"{self.first_name} {self.last_name}"

    @property
    def initials(self) -> str:
        parts = [p[0].upper() for p in (self.first_name, self.last_name) if p]
        return "".join(parts) or "?"

    @property
    def full_name(self) -> str:
        """Nome e cognome come li mostrano cassa, storico cliente, magazzino e agenda.

        Senza spazio ai bordi quando manca una delle due parti. Era scritto a
        mano (`f"{first_name} {last_name}".strip()`) in quattro serializzatori.
        `__str__` (l'admin) resta com'è, senza `strip`, come i messaggi del
        registro attività dello staff, che compongono il nome allo stesso modo.
        Nessuno schema delle API ha un campo `full_name` letto da un'operatrice,
        quindi il nuovo attributo non compare da solo in nessuna risposta.
        """
        return f"{self.first_name} {self.last_name}".strip()


class WeeklyShift(models.Model):
    """Riga del pattern di turno ricorrente su un ciclo di `operator.cycle_weeks` settimane.

    Più righe con lo stesso (week_index, weekday) sono ammesse (es. turni spezzati);
    ciascuna può avere la propria pausa interna.
    """

    class Weekday(models.IntegerChoices):
        MONDAY = 0, "Lunedì"
        TUESDAY = 1, "Martedì"
        WEDNESDAY = 2, "Mercoledì"
        THURSDAY = 3, "Giovedì"
        FRIDAY = 4, "Venerdì"
        SATURDAY = 5, "Sabato"
        SUNDAY = 6, "Domenica"

    operator = models.ForeignKey(Operator, on_delete=models.CASCADE, related_name="shifts")
    week_index = models.PositiveSmallIntegerField(default=0)  # < operator.cycle_weeks
    weekday = models.PositiveSmallIntegerField(choices=Weekday.choices)
    start_min = models.PositiveSmallIntegerField()
    end_min = models.PositiveSmallIntegerField()
    break_start_min = models.PositiveSmallIntegerField(null=True, blank=True)
    break_end_min = models.PositiveSmallIntegerField(null=True, blank=True)
    # La sede in cui vale la riga. Vuota = in tutte le sedi in cui lavora
    # l'operatrice, come sempre. Un'operatrice «Tutte le sedi» che fa
    # lunedì-mercoledì al Centro e giovedì-sabato a Mare era prenotabile in
    # tutte e due tutti i giorni: con la sede sulla riga, in una sede valgono
    # solo le sue righe e quelle senza sede (`services.shift_windows`).
    # CASCADE: i turni di una sede eliminata non devono diventare «di tutte».
    location = models.ForeignKey(
        "core.Location",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="weekly_shifts",
    )

    class Meta:
        ordering = ["week_index", "weekday", "start_min"]

    def __str__(self):
        return f"{self.operator} · w{self.week_index} · {self.get_weekday_display()}"


class Absence(models.Model):
    """Periodo di assenza (ferie, permesso, altro).

    Senza orari annulla il turno nei giorni coperti; con `start_time`/`end_time`
    toglie dal turno solo quella fascia, ogni giorno del periodo (un permesso
    dalle 15 alle 17). Prima si poteva segnare solo la giornata intera, e chi
    usciva due ore restava prenotabile o perdeva tutta la giornata (Valentina
    estetica e benessere, 11/2026).
    """

    class Type(models.TextChoices):
        VACATION = "vacation", "Ferie"
        # «Festività» come la chiama da sempre la dashboard: i saloni l'hanno
        # usata per festività e chiusure (24 dicembre, Ferragosto), non per i
        # permessi. Qui l'etichetta diceva «Permesso» e il riepilogo HR la
        # scalava dal monte ore di permesso.
        HOLIDAY = "holiday", "Festività"
        OTHER = "other", "Altro"
        # Malattia e formazione si segnavano come «Altro», e a fine anno i giorni
        # di malattia non si contavano senza rileggere le note una per una.
        # Valori nuovi in coda: quelli già salvati non cambiano significato.
        SICK = "sick", "Malattia"
        TRAINING = "training", "Formazione"
        # Il permesso (a ore o a giornata): l'unico che scala il monte ore di
        # permesso del riepilogo HR.
        PERMIT = "permit", "Permesso"

    operator = models.ForeignKey(Operator, on_delete=models.CASCADE, related_name="absences")
    date_from = models.DateField()
    date_to = models.DateField()
    type = models.CharField(max_length=10, choices=Type.choices)
    note = models.CharField(max_length=255, blank=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    # Il turno previsto nei giorni già passati, com'era quando è stato cambiato
    # (`hr.keep_past_shifts`): {"2026-03-02": [[540, 780], [840, 1080]]}, elenco
    # vuoto = quel giorno riposava. Senza, passando a part-time a settembre anche
    # le due settimane di ferie di marzo si contavano sul turno nuovo: da 12
    # giorni diventavano 6 e il residuo saliva da solo. Un giorno che qui non c'è
    # si conta col turno di adesso.
    past_shifts = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ["-date_from"]

    @property
    def is_partial(self) -> bool:
        """True se copre solo una fascia oraria, non la giornata intera."""
        return self.start_time is not None and self.end_time is not None

    def __str__(self):
        return f"{self.operator} · {self.type} · {self.date_from}–{self.date_to}"


class ShiftOverride(models.Model):
    """L'orario di UN giorno che sostituisce il pattern settimanale.

    Il turno si cambiava solo riscrivendo il pattern, che vale per tutte le
    settimane: per «oggi Anna fa 10–16» bisognava cambiarlo e ricordarsi di
    rimetterlo il giorno dopo, oppure inventare un'assenza a ore. Con una riga
    qui il pattern resta com'è e quel giorno vale `windows` (minuti da
    mezzanotte, [[540, 780], [840, 1140]]: il buco è la pausa); `windows` vuoto
    vuol dire riposo. Le assenze contano comunque sopra (`shift_windows`), e
    senza righe i turni sono quelli di sempre.
    """

    operator = models.ForeignKey(Operator, on_delete=models.CASCADE, related_name="shift_overrides")
    date = models.DateField()
    windows = models.JSONField(default=list, blank=True)
    note = models.CharField(max_length=255, blank=True, default="")
    # La sede in cui lavora quel giorno. Vuota = in tutte le sue sedi, come
    # sempre; con la sede l'orario vale lì e nelle altre sedi quel giorno non
    # c'è (l'orario del giorno prende il posto di tutto il pattern).
    location = models.ForeignKey(
        "core.Location",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="shift_overrides",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["date"]
        constraints = [
            models.UniqueConstraint(fields=["operator", "date"], name="staff_shift_override_one_per_day"),
        ]
        verbose_name = "orario del giorno"
        verbose_name_plural = "orari del giorno"

    def __str__(self):
        return f"{self.operator} · {self.date}"

    @property
    def is_rest(self) -> bool:
        return not self.windows


class LeaveAllowance(models.Model):
    """Il monte annuo di ferie (giorni) e permessi (ore) dell'operatrice.

    Una riga per anno: cambiare il monte del 2027 non riscrive i residui del
    2026. Un anno senza riga prende quello dell'anno precedente più vicino,
    così si imposta una volta sola. Vuoto (null) o 0 = non gestito: il
    riepilogo allora non mostra residui, come prima che esistesse.
    """

    operator = models.ForeignKey(Operator, on_delete=models.CASCADE, related_name="leave_allowances")
    year = models.PositiveSmallIntegerField()
    vacation_days = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    permit_hours = models.DecimalField(max_digits=6, decimal_places=1, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-year"]
        constraints = [
            models.UniqueConstraint(fields=["operator", "year"], name="staff_leave_allowance_one_per_year"),
        ]
        verbose_name = "monte ferie e permessi"
        verbose_name_plural = "monti ferie e permessi"

    def __str__(self):
        return f"{self.operator} · {self.year}"


def contract_document_path(instance, filename: str) -> str:
    # Sotto un prefisso riservato di /media/ (common.media): si scarica solo
    # con l'URL firmato che danno le API, come gli allegati delle clienti.
    return f"staff_contracts/{instance.operator.salon_id}/{instance.operator_id}/{filename}"


class OperatorContract(models.Model):
    """Un contratto dell'operatrice: lo storico dei rapporti di lavoro.

    Dati salariali: li legge e li scrive solo chi vede il costo orario (il
    titolare o chi ha il permesso «team», vedi api.py). Le date del rapporto
    che contano per i turni restano `Operator.employed_from/until`: il
    contratto non le tocca, così chi non usa questa sezione non vede cambiare
    niente in agenda.
    """

    class Kind(models.TextChoices):
        PERMANENT = "permanent", "Tempo indeterminato"
        FIXED_TERM = "fixed_term", "Tempo determinato"
        APPRENTICESHIP = "apprenticeship", "Apprendistato"
        PART_TIME = "part_time", "Part-time"
        FREELANCE = "freelance", "Collaborazione"
        OTHER = "other", "Altro"

    DOCUMENT_TYPES = (
        "application/pdf",
        "image/jpeg",
        "image/png",
        "application/msword",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    MAX_DOCUMENT_BYTES = 15 * 1024 * 1024

    operator = models.ForeignKey(Operator, on_delete=models.CASCADE, related_name="contracts")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    weekly_hours = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    level = models.CharField(max_length=120, blank=True, default="")
    ccnl = models.CharField(max_length=120, blank=True, default="")
    gross_monthly_salary = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    note = models.TextField(blank=True, default="")
    document = models.FileField(upload_to=contract_document_path, blank=True, default="")
    document_name = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start_date", "-id"]
        verbose_name = "contratto"
        verbose_name_plural = "contratti"

    def __str__(self):
        return f"{self.operator} · {self.get_kind_display()} dal {self.start_date}"
