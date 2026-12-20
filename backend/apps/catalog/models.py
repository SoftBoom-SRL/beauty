"""Catalogo del salone: categorie servizi, servizi (listino) e pacchetti.

Consumato da: staff (Operator.services M2M), agenda (snapshot durata/prezzo negli
appuntamenti), sales/inventory (stima margine via product_cost/supplier_cost),
marketing (LoyaltyProgram.reward_service). FK verso altre app sempre a stringa.
"""

from django.db import models


class ServiceCategory(models.Model):
    salon = models.ForeignKey(
        "core.Salon", on_delete=models.CASCADE, related_name="service_categories"
    )
    name_it = models.CharField(max_length=120)
    name_en = models.CharField(max_length=120, blank=True)
    color = models.CharField(max_length=7, default="#E0E7FF")  # hex pastello
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]
        verbose_name = "categoria servizio"
        verbose_name_plural = "categorie servizio"

    def __str__(self):
        return self.name_it


class Cabin(models.Model):
    """Una cabina (o risorsa) del salone: cabina piedi, laser, solarium…

    Ha una `quantity` di postazioni uguali: con 2 cabine piedi due visite
    possono stare lì insieme, la terza no. Scenario che si rompeva: due
    operatrici diverse prenotate nella stessa cabina alla stessa ora, perché la
    disponibilità guardava solo se l'operatrice era libera.
    """

    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="cabins")
    name = models.CharField(max_length=120)
    quantity = models.PositiveSmallIntegerField(default=1, db_default=1)
    active = models.BooleanField(default=True, db_default=True)
    order = models.PositiveIntegerField(default=0)
    # Sede in cui sta la cabina. Vuota = vale per tutte le sedi, com'erano le
    # cabine prima delle sedi: ogni visita del salone la occupa. Con una sede,
    # la cabina conta solo le visite di quella sede e vincola solo le
    # prenotazioni lì: con due sedi e una «Cabina laser» per sede, una visita a
    # Milano rendeva occupato il laser di Monza. Eliminata la sede, la cabina
    # torna di tutte (come le operatrici di quella sede).
    location = models.ForeignKey(
        "core.Location", null=True, blank=True, on_delete=models.SET_NULL, related_name="cabins"
    )

    class Meta:
        ordering = ["order", "id"]
        verbose_name = "cabina"
        verbose_name_plural = "cabine"

    def __str__(self):
        return self.name


class Service(models.Model):
    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="services")
    category = models.ForeignKey(
        ServiceCategory, on_delete=models.PROTECT, related_name="services"
    )
    name_it = models.CharField(max_length=120)
    name_en = models.CharField(max_length=120, blank=True)
    # Breve descrizione mostrata nell'app cliente (e nel listino pubblico).
    description_it = models.TextField(blank=True, default="")
    description_en = models.TextField(blank=True, default="")
    # minuti di lavoro ATTIVO dell'operatrice (l'operatrice è impegnata)
    duration_min = models.PositiveIntegerField()
    # minuti di POSA/attesa dopo il lavoro attivo: il cliente è occupato ma
    # l'operatrice NO (es. colore che sviluppa). 0 = servizio interamente attivo.
    soak_min = models.PositiveIntegerField(default=0)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    # Il colore del servizio in agenda e nelle prenotazioni. Vuoto = quello
    # della sua categoria (il caso di sempre); "#RRGGBB" = uno suo, diverso:
    # dentro la stessa categoria (Colore, Piega, Taglio…) i blocchi erano
    # tutti uguali e non si distinguevano a colpo d'occhio.
    color = models.CharField(max_length=7, blank=True, default="", db_default="")
    # Aggiuntivo: si fa DENTRO il tempo di un altro servizio (nail art, scrub,
    # rimozione durante la manicure). Nell'appuntamento aggiunge il prezzo ma
    # non il tempo: la sua voce ha durata 0 e si appoggia al servizio prima.
    # `duration_min` resta quella indicativa del listino.
    is_addon = models.BooleanField(default=False, db_default=False)
    # Aggiuntivo che ALLUNGA la visita del suo tempo: la variante «Capelli
    # lunghi +15'» della piega, che la stessa operatrice fa subito dopo. Vale
    # solo con `is_addon`: come ogni aggiuntivo si appoggia al servizio prima
    # di lui (mai da solo né in testa), ma la sua voce ha la durata del
    # listino invece di 0. Falso (di serie) = l'aggiuntivo di sempre, senza tempo.
    addon_adds_time = models.BooleanField(default=False, db_default=False)
    # Solo per un aggiuntivo: i servizi a cui si applica. Vuoto (di serie) = a
    # tutti, com'era. Scenario: l'aggiuntivo «Capelli lunghi +15'» compariva
    # anche sotto la manicure, e scelto lì dava a una parrucchiera un quarto
    # d'ora dopo la manicure. Con dei servizi, app e dashboard lo propongono
    # solo sotto di loro e la prenotazione lo rifiuta altrove (422).
    addon_for = models.ManyToManyField(
        "self", symmetrical=False, blank=True, related_name="addons",
        verbose_name="aggiuntivo per",
    )
    # Cabina che il servizio occupa (attivo + posa) per tutta la sua durata.
    # Vuoto = nessuna cabina: il servizio dipende solo dall'operatrice.
    cabin = models.ForeignKey(
        Cabin, null=True, blank=True, on_delete=models.SET_NULL, related_name="services"
    )
    # per stima margine (vedi agenda GET /appointments/{id}/margin)
    product_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    supplier_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    active = models.BooleanField(default=True)
    # Archiviato: un servizio che il salone non fa più. Esce dalla lista dei
    # servizi (la pausa lo lasciava lì fra gli attivi, e dopo qualche stagione
    # la lista era piena di servizi spenti) ma resta nel database: le visite
    # passate e i pacchetti venduti lo citano col suo nome e il suo colore.
    # Archiviato vuol dire anche in pausa (`active` falso), così ogni filtro
    # `active=True` (prenotazioni, app cliente, listino) lo esclude già.
    archived_at = models.DateTimeField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)
    # Voce di catalogo Yourang collegata (sync push).
    yourang_item_id = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return self.name_it


class ServiceLocationOverride(models.Model):
    """Il listino di un servizio in UNA sede: prezzo, durata, se lì si prenota, cabina.

    Nessuna riga = in quella sede vale il listino del salone (`Service`), il
    caso di sempre. Prezzo, durata o cabina vuoti = quelli del listino;
    `available` falso = in quella sede il servizio non si prenota. Scenario: due
    sedi con prezzi diversi per lo stesso taglio, e un laser che c'è solo in
    una; prima l'unico listino valeva ovunque. Lo legge `services.terms_for`,
    l'aiuto unico usato da prenotazione, ricerca degli orari, cabine e listino
    pubblico.
    """

    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="location_overrides")
    location = models.ForeignKey(
        "core.Location", on_delete=models.CASCADE, related_name="service_overrides"
    )
    price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    duration_min = models.PositiveIntegerField(null=True, blank=True)
    available = models.BooleanField(default=True, db_default=True)
    # La cabina che il servizio occupa in questa sede. Vuota = quella del
    # servizio (`Service.cabin`), come prima. Scenario: Milano e Monza hanno
    # ciascuna la sua «Cabina laser», ma il servizio «Laser» poteva puntare a
    # una sola; nell'altra sede la sua cabina «non c'era» e due laser alla
    # stessa ora passavano. Eliminata la cabina, torna quella del servizio.
    cabin = models.ForeignKey(
        Cabin, null=True, blank=True, on_delete=models.SET_NULL, related_name="service_overrides"
    )

    class Meta:
        ordering = ["location_id", "id"]
        verbose_name = "listino di sede"
        verbose_name_plural = "listini di sede"
        constraints = [
            models.UniqueConstraint(
                fields=["service", "location"], name="catalog_service_location_unique"
            ),
        ]

    def __str__(self):
        return f"{self.service_id} @ {self.location_id}"


class Package(models.Model):
    salon = models.ForeignKey("core.Salon", on_delete=models.CASCADE, related_name="packages")
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    active = models.BooleanField(default=True)
    # Giorni entro cui usare le sedute dalla vendita. Vuoto = nessuna scadenza.
    validity_days = models.PositiveSmallIntegerField(null=True, blank=True)
    # Voce di catalogo Yourang collegata (sync push).
    yourang_item_id = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return self.name


class PackageItem(models.Model):
    package = models.ForeignKey(Package, on_delete=models.CASCADE, related_name="items")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="+")
    qty = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.service_id} x{self.qty}"
