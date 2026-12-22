"""Admin in sola lettura: firme, revisioni e registro sono prove, non si correggono a mano.

Una riga singola non si aggiunge, non si modifica e non si cancella. La
cancellazione a cascata invece passa: eliminare dall'admin una cliente (se non ha
visite, che la proteggono) o un salone di prova porta via anche le sue prove
(rilievo 23: con la cancellazione negata a tutti, l'admin rifiutava di eliminare
la cliente appena aveva una riga di consenso). Alla cliente che chiede di essere
cancellata provvede il titolare dalla sua scheda (`clients.erasure`).
"""

from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import (
    ConsentDocument,
    ConsentEvent,
    ConsentSettings,
    ConsentSignature,
    HealthProfile,
    HealthProfileRevision,
    MarketingPreference,
)


class _ReadOnly(ModelAdmin):
    # Niente azioni sulla lista (la «cancella selezionati» è la via per le righe singole).
    actions = None

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        """No sulle pagine di questo modello; la regola di Django altrove (la cascata).

        L'admin chiede il permesso di cancellare anche quando raccoglie gli
        oggetti collegati alla cliente o al salone che si sta eliminando: lì la
        richiesta è sulla pagina di quel modello, e vale il permesso normale.
        """
        match = getattr(request, "resolver_match", None)
        own = f"{self.opts.app_label}_{self.opts.model_name}_"
        if match is None or (match.url_name or "").startswith(own):
            return False
        return super().has_delete_permission(request, obj)


@admin.register(ConsentDocument)
class ConsentDocumentAdmin(_ReadOnly):
    list_display = ("title_it", "kind", "version", "is_current", "is_active", "salon", "published_at")
    list_filter = ("salon", "kind", "is_current", "is_active")
    search_fields = ("title_it", "title_en")


@admin.register(ConsentSignature)
class ConsentSignatureAdmin(_ReadOnly):
    list_display = ("id", "client", "document", "channel", "signed_at", "revoked_at", "salon")
    list_filter = ("salon", "channel")
    search_fields = ("client__first_name", "client__last_name", "signer_name")


@admin.register(HealthProfile)
class HealthProfileAdmin(_ReadOnly):
    list_display = ("client", "salon", "updated_at", "updated_via")
    list_filter = ("salon",)


@admin.register(HealthProfileRevision)
class HealthProfileRevisionAdmin(_ReadOnly):
    list_display = ("client", "changed_at", "source", "salon")
    list_filter = ("salon",)


@admin.register(MarketingPreference)
class MarketingPreferenceAdmin(_ReadOnly):
    list_display = ("client", "channel", "allowed", "updated_at", "salon")
    list_filter = ("salon", "channel")


@admin.register(ConsentEvent)
class ConsentEventAdmin(_ReadOnly):
    list_display = ("client", "kind", "channel", "granted", "at", "source", "salon")
    list_filter = ("salon", "kind", "source")


@admin.register(ConsentSettings)
class ConsentSettingsAdmin(ModelAdmin):
    """Gli interruttori della web app: configurazione, non prove; si cambiano anche da qui."""

    list_display = ("salon", "app_enabled", "app_health", "updated_at")
    list_filter = ("app_enabled", "app_health")
    readonly_fields = ("updated_at", "updated_by")
