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
        HOLIDAY = "holiday", "Permesso"
        OTHER = "other", "Altro"
        # Malattia e formazione si segnavano come «Altro», e a fine anno i giorni
        # di malattia non si contavano senza rileggere le note una per una.
        # Valori nuovi in coda: quelli già salvati non cambiano significato.
        SICK = "sick", "Malattia"
        TRAINING = "training", "Formazione"

    operator = models.ForeignKey(Operator, on_delete=models.CASCADE, related_name="absences")
    date_from = models.DateField()
    date_to = models.DateField()
    type = models.CharField(max_length=10, choices=Type.choices)
    note = models.CharField(max_length=255, blank=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)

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

