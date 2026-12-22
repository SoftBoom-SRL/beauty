"""Negozio online: impostazioni, prodotti in vetrina, ordini delle clienti.

Il negozio non ha un magazzino suo: un prodotto in vetrina (`ShopListing`) è un
prodotto del magazzino (`inventory.Product`) e la giacenza è quella, una sola
verità. Un ordine pagato diventa una vendita della cassa (`sales.services`), che
scarica il magazzino e accredita i punti fedeltà come una vendita al banco.

Tutto è spento finché il titolare non accende il negozio (`ShopSettings.enabled`):
un salone che non lo usa non vede né clienti né ordini, e la web app non mostra
nessuna voce.
"""

from django.db import models

from apps.core.models import TimeStampedModel


class ShopSettings(TimeStampedModel):
    """Impostazioni del negozio online del salone (una riga per salone, nasce alla prima lettura)."""

    salon = models.OneToOneField("core.Salon", on_delete=models.CASCADE, related_name="shop_settings")
    # Spento di serie: un salone esistente non deve trovarsi un negozio aperto
    # alle clienti senza averlo deciso.
    enabled = models.BooleanField(default=False)
    pickup_enabled = models.BooleanField(default=True)
    shipping_enabled = models.BooleanField(default=False)
    shipping_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    # Spedizione gratuita da questo subtotale in su (vuoto = mai gratuita).
    free_shipping_over = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    terms_it = models.TextField(blank=True, default="")
    terms_en = models.TextField(blank=True, default="")
    # Chi riceve la mail «nuovo ordine pagato» (vuoto = nessuna mail).
    notify_email = models.EmailField(blank=True, default="")

    class Meta:
        verbose_name = "Impostazioni negozio"
        verbose_name_plural = "Impostazioni negozio"

    def __str__(self):
        return f"Negozio · {self.salon}"


class ShopListing(TimeStampedModel):
    """Un prodotto del magazzino messo in vendita online.

    Titolo e descrizione vuoti = il nome del prodotto; prezzo online vuoto = il
    prezzo di vendita del prodotto. La giacenza NON sta qui: è `Product.stock_qty`.
    """

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="shop_listings")
    product = models.OneToOneField(
        "inventory.Product", on_delete=models.CASCADE, related_name="shop_listing"
    )
    title_it = models.CharField(max_length=160, blank=True, default="")
    title_en = models.CharField(max_length=160, blank=True, default="")
    description_it = models.TextField(blank=True, default="")
    description_en = models.TextField(blank=True, default="")
    # In `shop/`, fuori dai PRIVATE_PREFIXES di common.media: è la foto della
    # vetrina, pubblica come il logo del salone.
    image = models.ImageField(upload_to="shop/", blank=True, null=True)
    online_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]
        indexes = [models.Index(fields=["salon", "active"])]

    def __str__(self):
        return self.title_it or self.product.name

    @property
    def price(self):
        """Il prezzo a cui si vende online: quello della vetrina, altrimenti quello del prodotto."""
        return self.online_price if self.online_price is not None else self.product.sale_price


class ShopOrder(TimeStampedModel):
    """Ordine di una cliente dalla web app.

    Nasce «in attesa di pagamento» col link di Stripe Checkout; diventa «pagato»
    solo dal webhook di Stripe, ed è lì che nasce la vendita (`sale`) con lo
    scarico del magazzino. Un ordine che scade senza pagamento non lascia né
    vendita né movimenti.
    """

    class Status(models.TextChoices):
        PENDING_PAYMENT = "pending_payment", "In attesa di pagamento"
        PAID = "paid", "Pagato"
        READY = "ready", "Pronto"
        SHIPPED = "shipped", "Spedito"
        COMPLETED = "completed", "Completato"
        CANCELLED = "cancelled", "Annullato"
        REFUNDED = "refunded", "Rimborsato"

    class Fulfilment(models.TextChoices):
        PICKUP = "pickup", "Ritiro in salone"
        SHIPPING = "shipping", "Spedizione"

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="shop_orders")
    # La sede in cui si ritira e a cui va la vendita (quella predefinita del salone).
    location = models.ForeignKey(
        "core.Location", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # SET_NULL come `Sale.client`: la scheda che si cancella (admin, diritto
    # all'oblio) non deve né bloccarsi su un ordine né portarsi via l'ordine,
    # che è la traccia di un incasso.
    client = models.ForeignKey(
        "clients.Client", on_delete=models.SET_NULL, null=True, blank=True, related_name="shop_orders"
    )
    # Numero leggibile, progressivo per salone (1, 2, 3…): è quello che la
    # cliente legge nella mail e dice al banco.
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING_PAYMENT)
    fulfilment = models.CharField(max_length=10, choices=Fulfilment.choices, default=Fulfilment.PICKUP)
    shipping_name = models.CharField(max_length=160, blank=True, default="")
    shipping_address = models.CharField(max_length=255, blank=True, default="")
    shipping_zip = models.CharField(max_length=20, blank=True, default="")
    shipping_city = models.CharField(max_length=120, blank=True, default="")
    shipping_province = models.CharField(max_length=60, blank=True, default="")
    shipping_phone = models.CharField(max_length=40, blank=True, default="")
    notes = models.CharField(max_length=500, blank=True, default="")
    # Codice di tracciamento (o una nota) scritto dal salone alla spedizione.
    tracking = models.CharField(max_length=200, blank=True, default="")
    subtotal = models.DecimalField(max_digits=10, decimal_places=2)
    shipping_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=10, decimal_places=2)
    lang = models.CharField(max_length=2, default="it")
    # Stripe: sessione Checkout, PaymentIntent e l'account collegato su cui
    # vive il pagamento (il rimborso parte da lì anche se il titolare cambia
    # account nel frattempo, come per le caparre).
    stripe_session_id = models.CharField(max_length=255, blank=True, default="")
    stripe_payment_intent_id = models.CharField(max_length=255, blank=True, default="")
    stripe_account = models.CharField(max_length=120, blank=True, default="")
    checkout_url = models.TextField(blank=True, default="")
    checkout_expires_at = models.DateTimeField(null=True, blank=True)
    sale = models.OneToOneField(
        "sales.Sale", on_delete=models.SET_NULL, null=True, blank=True, related_name="shop_order"
    )
    paid_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    shipped_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    refunded_at = models.DateTimeField(null=True, blank=True)
    # Perché è stato annullato: «expired» (pagamento non arrivato in tempo),
    # «out_of_stock» (esaurito fra l'ordine e il pagamento: rimborsato),
    # «staff» (annullato dal salone), «payment_failed», «replaced» (la cliente
    # ha rifatto il carrello prima di pagarlo: lo sostituisce l'ordine nuovo),
    # «stripe» (rimborsato a mano dalla dashboard di Stripe), «stripe_disconnected»
    # (il salone ha scollegato Stripe prima che fosse pagato).
    cancel_reason = models.CharField(max_length=40, blank=True, default="")
    refund_id = models.CharField(max_length=255, blank=True, default="")
    refund_status = models.CharField(max_length=40, blank=True, default="")
    # Tutti i rimborsi del pagamento, uno per id Stripe, con le stesse regole di
    # quelli della caparra (`Appointment.deposit_refunds`, conti in
    # `agenda.services.refund_ledger`): anche quelli parziali o fatti dalla
    # dashboard di Stripe, e quelli non riusciti. `db_default`: il codice di
    # prima, che durante il deploy crea ordini senza conoscere la colonna, non
    # deve andare in errore.
    stripe_refunds = models.JSONField(
        default=dict, blank=True, db_default=models.Value({}, models.JSONField())
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["salon", "status"]),
            models.Index(fields=["salon", "-created_at"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["salon", "number"], name="uniq_shop_order_salon_number"),
        ]

    def __str__(self):
        return f"Ordine {self.code} · {self.get_status_display()}"

    @property
    def code(self) -> str:
        """Il numero come lo legge la cliente: «00012»."""
        return f"{self.number:05d}"


class ShopOrderLine(models.Model):
    """Riga dell'ordine: il prodotto e il prezzo DI QUEL MOMENTO (nome e prezzo copiati)."""

    order = models.ForeignKey(ShopOrder, on_delete=models.CASCADE, related_name="lines")
    listing = models.ForeignKey(
        ShopListing, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    product = models.ForeignKey(
        "inventory.Product", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    name = models.CharField(max_length=160)
    qty = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    amount = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.name} ×{self.qty}"
