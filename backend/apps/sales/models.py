from django.conf import settings
from django.db import models
from django.utils import timezone


class Sale(models.Model):
    """Incasso: checkout di un appuntamento oppure vendita diretta al banco (POS)."""

    class Kind(models.TextChoices):
        CHECKOUT = "checkout"
        POS = "pos"

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="sales")
    location = models.ForeignKey(
        "core.Location", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    appointment = models.OneToOneField(
        "agenda.Appointment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sale",
    )
    # Caparra di un appuntamento registrata come incasso a sé: entra in cassa il
    # giorno in cui arriva, non quello del conto finale (al checkout viene poi
    # detratta con `deposit_deducted`, così il denaro si conta una volta sola).
    # Non si può riusare `appointment`, che resta libero per il checkout dello
    # stesso appuntamento; il vincolo uno-a-uno impedisce che due webhook
    # consegnati insieme registrino due volte la stessa caparra.
    deposit_appointment = models.OneToOneField(
        "agenda.Appointment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="deposit_sale",
    )
    client = models.ForeignKey(
        "clients.Client", on_delete=models.SET_NULL, null=True, blank=True, related_name="sales"
    )
    # `total` è quanto il conto vale DAVVERO: le righe meno il buono sconto
    # eventualmente presentato al banco. Lo sconto resta scritto qui accanto
    # perché lo scontrino lo mostra e il titolare vuole sapere quanto regala il
    # programma fedeltà; il coupon consumato punta a questa vendita.
    total = models.DecimalField(max_digits=10, decimal_places=2)
    coupon_discount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    deposit_deducted = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    # Quanto la cliente deve ancora su questo conto: `total` meno la caparra
    # detratta meno i pagamenti fatti finora. 0 = saldato. Si paga dopo con
    # nuovi `Payment` (con la loro data), che lo riducono. Il venduto resta
    # `total` dal giorno della vendita; il denaro entra in cassa quando arriva.
    amount_due = models.DecimalField(max_digits=10, decimal_places=2, default=0, db_default=0)
    # Abbuono: la differenza che il salone lascia perdere chiudendo il conto
    # (arrotondamento, omaggio: 52,50 € pagati 50). Prima l'unica strada per
    # chiudere un conto pagato in meno era lasciarlo «da saldare», e restava
    # un debito della cliente per sempre (Beauty Boutique, 11/2026). Non è
    # denaro entrato: la cassa del giorno lo toglie da `cash_in` come il
    # dovuto, ma non resta niente da saldare. Il venduto resta `total`.
    written_off = models.DecimalField(max_digits=10, decimal_places=2, default=0, db_default=0)
    # Scontrino fiscale battuto o no. Il salone usa il gestionale come registro
    # di TUTTI gli incassi, anche quelli senza scontrino: la cassa del giorno e
    # lo storico cliente li devono mostrare, distinti (Beauty Boutique, 10/2026).
    receipt_issued = models.BooleanField(default=True, db_default=True)
    # Punti e timbri dati da questa vendita, {id del programma: punti}: annullandola
    # se ne tolgono altrettanti (`marketing.loyalty.reverse_loyalty`). Null = vendita
    # di prima del 22/12/2026, di cui non si sa: si ricalcolano.
    loyalty_points = models.JSONField(null=True, blank=True, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["salon", "-created_at"]),
            # I conti ancora da saldare: scheda cliente, cassa, elenco del titolare.
            models.Index(
                fields=["salon", "client"],
                condition=models.Q(amount_due__gt=0),
                name="sale_due_idx",
            ),
        ]

    def __str__(self):
        return f"Vendita #{self.pk} · {self.kind} · € {self.total}"


class SaleLine(models.Model):
    """Riga di vendita: servizio, prodotto retail, gift card o pacchetto venduto."""

    class LineType(models.TextChoices):
        SERVICE = "service"
        PRODUCT = "product"
        GIFT_CARD = "gift_card"
        # Pacchetto di listino venduto: crea le sedute della cliente
        # (marketing.GiftCard di tipo «package», una per servizio).
        PACKAGE = "package"
        # Iscrizione o rinnovo della «Exclusive Card» (marketing.exclusive).
        MEMBERSHIP = "membership"

    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="lines")
    operator = models.ForeignKey(
        "staff.Operator", on_delete=models.SET_NULL, null=True, blank=True, related_name="sale_lines"
    )
    line_type = models.CharField(max_length=10, choices=LineType.choices)
    service = models.ForeignKey(
        "catalog.Service", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    product = models.ForeignKey(
        "inventory.Product", on_delete=models.SET_NULL, null=True, blank=True, related_name="sale_lines"
    )
    gift_card = models.ForeignKey(
        "marketing.GiftCard",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sold_in_lines",
        help_text="Gift card venduta con questa riga",
    )
    package = models.ForeignKey(
        "catalog.Package",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="Pacchetto venduto con questa riga",
    )
    qty = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    discount_pct = models.PositiveSmallIntegerField(default=0)
    is_gift = models.BooleanField(default=False)
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="qty × unit_price × (1 − discount/100) − coupon_share; 0 se omaggio",
    )
    # Parte del buono sconto della vendita che cade su questa riga. Lo sconto
    # del buono stava solo sul totale: le righe sommavano più dell'incasso, e il
    # fatturato per operatrice (storico filtrato, scheda, KPI del mese) contava
    # 100 per una vendita incassata 80. Ora è ripartito sulle righe in
    # proporzione e `amount` è già al netto: le righe sommano il totale.
    coupon_share = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.line_type} ×{self.qty} · € {self.amount}"


class Payment(models.Model):
    """Pagamento di una vendita (una vendita può avere pagamenti misti)."""

    class Method(models.TextChoices):
        CASH = "cash"
        CARD = "card"
        OTHER = "other"
        GIFT_CARD = "gift_card"
        # Bonifico o versamento sul conto del salone, anche quello che arriva
        # da un link di pagamento di un'altra banca (Nexi): le caparre pagate
        # così finivano in «altro», e la cassa non le distingueva dal resto.
        TRANSFER = "transfer"

    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="payments")
    method = models.CharField(max_length=10, choices=Method.choices)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    gift_card = models.ForeignKey(
        "marketing.GiftCard",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="redeemed_in_payments",
        help_text="Gift card usata come pagamento",
    )
    # Quando il denaro è arrivato. Di solito coincide con la vendita; per un
    # conto saldato in un secondo momento (`Sale.amount_due`) è il giorno del
    # saldo, ed è lì che la cassa lo conta.
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    # Dove il denaro è entrato, quando non è la sede della vendita: Sofia lascia
    # 60 € da saldare ad Africano e li paga due giorni dopo a Prati, e quei 60 €
    # sono nel cassetto di Prati. Vuota = la sede della vendita (vedi
    # `reports.paid_in`).
    location = models.ForeignKey(
        "core.Location", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.method} · € {self.amount}"


class DepositRefund(models.Model):
    """Caparra (o una sua parte) restituita alla cliente: denaro che ESCE dalla cassa.

    La caparra entra in cassa con la sua vendita (`Sale.deposit_appointment`) il
    giorno in cui arriva; il rimborso è un movimento a sé, con la SUA data.
    Prima nessun rimborso — annullamento in tempo, eccedenza al conto,
    restituzione a mano o dalla dashboard Stripe — stornava la vendita-caparra,
    e «Incassato oggi» e gli insight contavano per sempre denaro tornato alla
    cliente. Una riga per rimborso riuscito: la chiave è l'id Stripe (o quella
    del rimborso manuale) preceduta dall'appuntamento. Le righe le tiene
    allineate `deposits.sync_deposit_refunds`, a partire dai rimborsi registrati
    sull'appuntamento.
    """

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="+")
    appointment = models.ForeignKey(
        "agenda.Appointment", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    deposit_sale = models.ForeignKey(
        Sale, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    key = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    method = models.CharField(max_length=10, choices=Payment.Method.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["salon", "created_at"])]
        constraints = [
            models.UniqueConstraint(fields=["salon", "key"], name="uniq_deposit_refund_salon_key"),
        ]

    def __str__(self):
        return f"Rimborso caparra · € {self.amount}"


class SalesNote(models.Model):
    """Nota di vendita: quanto una operatrice ha venduto, annotato a mano.

    Il centro non usa ancora prodotti e cassa per le vendite al banco: le
    operatrici scrivono «Michela: 20 €», «Michela: 100 €» e la sezione somma. È
    un promemoria a sé, NON una vendita: non tocca cassa, report, magazzino né
    punti fedeltà (per questo non è una `Sale`).
    """

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="sales_notes")
    # Chi ha venduto. SET_NULL: un'operatrice eliminata non deve far sparire
    # l'importo dal totale; il nome resta in `operator_name`.
    operator = models.ForeignKey(
        "staff.Operator", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    operator_name = models.CharField(max_length=160, blank=True, default="")
    label = models.CharField(max_length=200, blank=True, default="")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    # Il giorno della vendita nel fuso del salone (non l'istante di inserimento).
    sold_on = models.DateField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sold_on", "-id"]
        indexes = [models.Index(fields=["salon", "sold_on"])]

    def __str__(self):
        return f"{self.operator_name or '—'} · € {self.amount}"


class CashAdjustment(models.Model):
    """Movimento di cassa manuale del titolare: denaro entrato o uscito fuori da una vendita.

    La cassa del giorno contava solo i pagamenti delle vendite: un fondo cassa
    che mancava, una spesa pagata con i contanti del cassetto o un incasso
    scritto altrove non avevano un posto, e la cassa non tornava con il
    cassetto. Il movimento entra nella cassa del suo giorno (`day`) come voce
    «Rettifiche», separata dal venduto (`reports.cash_movements`). Non si
    modifica né si cancella: uno sbagliato si compensa con uno di segno opposto.
    """

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="+")
    location = models.ForeignKey(
        "core.Location", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # Il giorno della cassa in cui conta, nel fuso del salone (anche un giorno passato).
    day = models.DateField()
    # Positivo = denaro entrato, negativo = denaro uscito.
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    method = models.CharField(max_length=10, choices=Payment.Method.choices)
    reason = models.CharField(max_length=300)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-day", "-id"]
        indexes = [models.Index(fields=["salon", "day"], name="sales_cashadj_salon_day_idx")]

    def __str__(self):
        return f"Movimento di cassa {self.day} · € {self.amount}"


class CashCorrection(models.Model):
    """Registro delle rettifiche di cassa del titolare: una riga per rettifica, mai cambiata.

    Le rettifiche toccano soldi già contati (la cassa di un giorno chiuso, i
    totali per metodo): chi controlla i conti deve poter sapere sempre chi ha
    cambiato cosa, quando e perché. `before` e `after` sono la fotografia dei
    pagamenti prima e dopo (o il movimento registrato); la riga resta anche se
    la vendita viene poi annullata (`sale` torna NULL, l'id resta nel JSON).
    """

    class Kind(models.TextChoices):
        # Metodo o ripartizione dei pagamenti di una vendita chiusa, a parità di totale.
        PAYMENTS = "payments"
        # Movimento di cassa manuale (`CashAdjustment`).
        MOVEMENT = "movement"

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    sale = models.ForeignKey(Sale, on_delete=models.SET_NULL, null=True, blank=True, related_name="corrections")
    adjustment = models.ForeignKey(
        CashAdjustment, on_delete=models.SET_NULL, null=True, blank=True, related_name="corrections"
    )
    before = models.JSONField(default=dict, blank=True)
    after = models.JSONField(default=dict, blank=True)
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # Il nome resta anche se l'utente viene tolto dal team, come nel registro attività.
    actor_name = models.CharField(max_length=120, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["salon", "-created_at"], name="sales_cashcorr_salon_idx")]

    def __str__(self):
        return f"Rettifica {self.kind} #{self.pk}"


class SaleRefund(models.Model):
    """Denaro restituito per una vendita in un giorno successivo: ESCE dalla cassa del giorno del rimborso.

    Il rimborso di un ordine del negozio online annullava la vendita (cancellata
    con i suoi pagamenti): l'incasso spariva a posteriori dal giorno e dal mese
    del pagamento, magari già chiusi e passati al commercialista, e il giorno
    del rimborso non mostrava nessuna uscita. Stripe invece mostra +50 il giorno
    del pagamento e −50 quello del rimborso, e la cassa non si riconciliava più.
    Ora la vendita resta nel suo giorno e il rimborso è un movimento a sé, con la
    SUA data, come una caparra restituita (`DepositRefund`): la cassa del giorno,
    i totali per metodo e gli insight del periodo lo contano come denaro uscito.
    Nello stesso giorno di cassa la vendita si annulla come sempre.

    `location` è la sede della vendita, copiata: la cassa di una sede conta il
    rimborso anche se la vendita non c'è più. La chiave (unica per salone)
    impedisce che due richieste insieme registrino due volte lo stesso rimborso.
    """

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="+")
    sale = models.ForeignKey(Sale, on_delete=models.SET_NULL, null=True, blank=True, related_name="refunds")
    location = models.ForeignKey(
        "core.Location", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    key = models.CharField(max_length=120)
    # Positivo: quanto è uscito.
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    method = models.CharField(max_length=10, choices=Payment.Method.choices)
    reason = models.CharField(max_length=300, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # Quando il denaro è uscito: è il giorno di cassa in cui conta.
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["salon", "created_at"], name="sales_salerefund_salon_idx")]
        constraints = [
            models.UniqueConstraint(fields=["salon", "key"], name="uniq_sale_refund_salon_key"),
        ]

    def __str__(self):
        return f"Rimborso vendita · € {self.amount}"
