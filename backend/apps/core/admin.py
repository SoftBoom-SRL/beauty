from django import forms
from django.contrib import admin
from django.db import transaction
from unfold.admin import ModelAdmin

from .models import (
    ActivityLog,
    DepositRule,
    ExternalRef,
    Location,
    OutboxEvent,
    Salon,
    SalonSettings,
)
from .locations import has_history
from .services import (
    default_location,
    location_delete_blocker,
    make_only_default_location,
    normalize_opening_hours_week,
    opening_hours_text,
)


@admin.register(Salon)
class SalonAdmin(ModelAdmin):
    list_display = ("name", "slug", "default_lang", "is_demo")
    prepopulated_fields = {"slug": ("name",)}
    # Lo scrivono solo i seed (seed_demo, seed_showcase): è il permesso di
    # cancellare il salone con --reset, e spegne i messaggi alle clienti.
    readonly_fields = ("is_demo", "previous_slug")

    def save_model(self, request, obj, form, change):
        # Slug cambiato: il vecchio resta come alias, o i link già dati alle
        # clienti risponderebbero «Salone non trovato».
        if change and "slug" in form.changed_data:
            obj.previous_slug = form.initial["slug"]
        super().save_model(request, obj, form, change)


@admin.register(Location)
class LocationAdmin(ModelAdmin):
    list_display = ("name", "salon", "is_default", "closed_at")
    list_filter = ("salon",)
    # Si chiude e si riapre da Impostazioni → Sedi, che controlla visite,
    # operatrici e merce: da qui sarebbe solo una data.
    readonly_fields = ("closed_at",)

    def save_model(self, request, obj, form, change):
        # La sede predefinita è una sola anche da qui, come dall'API: segnando
        # «predefinita» una seconda sede ne restavano due, e l'app clienti
        # continuava a lavorare sulla più vecchia (vedi `default_location`).
        with transaction.atomic():
            before = default_location(obj.salon)
            super().save_model(request, obj, form, change)
            if obj.is_default:
                make_only_default_location(obj.salon, obj, before=before)

    def get_deleted_objects(self, objs, request):
        """Le sedi che non si possono eliminare compaiono fra gli oggetti «protetti».

        Le regole sono quelle dell'API (`location_delete_blocker`): da qui la
        sede si eliminava senza controlli, con le sue cabine che tornavano «per
        tutte le sedi» e i membri limitati a lei che si ritrovavano con tutte.
        Una sede con una storia da qui non si elimina mai: dove l'API la chiude,
        l'admin cancellerebbe la riga e darebbe i suoi dati a tutte le altre.
        Con un oggetto protetto Django mostra il motivo e non elimina niente,
        sia dalla pagina della sede sia dall'azione «elimina» sull'elenco.
        """
        deleted, model_count, perms_needed, protected = super().get_deleted_objects(objs, request)
        objs = list(objs)
        ids = [loc.pk for loc in objs]
        blocked = []
        for loc in objs:
            reason = location_delete_blocker(loc, deleting=ids)
            if reason is None and has_history(loc):
                reason = (
                    "ha già visite, vendite o altri dati, che eliminandola passerebbero a tutte le altre "
                    "sedi: si chiude da Impostazioni → Sedi"
                )
            if reason:
                blocked.append(f"{loc.name}: {reason}")
        return deleted, model_count, perms_needed, [*protected, *blocked]


class SalonSettingsAdminForm(forms.ModelForm):
    """Gli orari scritti da /admin/ passano dalla stessa validazione dell'API.

    DEPLOY.md fa creare le Impostazioni da qui: un formato diverso da quello
    atteso (es. {"0": ["09:00-19:00"]}) finiva a database così com'era e
    mandava in errore (500) agenda e disponibilità del salone.
    """

    class Meta:
        model = SalonSettings
        fields = "__all__"  # noqa: DJ007 — l'admin mostra tutte le impostazioni, anche quelle nuove
        help_texts = {
            "opening_hours_week": (
                'Es. {"0": [["09:00", "13:00"], ["14:00", "19:00"]], …, "6": []} — '
                "0 = lunedì … 6 = domenica, lista vuota = chiuso; {} = orari non impostati."
            ),
            "location_opening_hours": (
                'Orari propri delle sedi, per id di sede: {"12": {"0": [["09:00", "19:00"]], …}}. '
                "Una sede che non c'è segue gli orari del salone. Si cambiano da Impostazioni → Sedi."
            ),
        }

    def clean_location_opening_hours(self):
        """Ogni sede con gli stessi controlli degli orari del salone: un formato
        sbagliato mandava in errore (500) agenda e disponibilità di quella sede."""
        value = self.cleaned_data.get("location_opening_hours")
        if not value:
            return None
        if not isinstance(value, dict):
            raise forms.ValidationError("Orari delle sedi non validi: serve {\"<id sede>\": {orari}}")
        out = {}
        for key, week in value.items():
            if not str(key).isdigit():
                raise forms.ValidationError(f"Sede non valida: {key}")
            try:
                cleaned = normalize_opening_hours_week(week)
            except ValueError as exc:
                raise forms.ValidationError(f"Sede {key}: {exc}")
            if cleaned:
                out[str(key)] = cleaned
        return out or None

    def clean_opening_hours_week(self):
        value = self.cleaned_data.get("opening_hours_week")
        if not value:
            # {} = orari mai impostati (contano solo i turni): non va trasformato
            # in «chiuso tutti i giorni».
            return {}
        if isinstance(value, dict):
            unknown = sorted(str(k) for k in value if str(k) not in {str(d) for d in range(7)})
            if unknown:
                # normalize le ignorerebbe: {"lun": …} diventava un salone chiuso.
                raise forms.ValidationError(
                    f"Giorni non validi: {', '.join(unknown)}. Usa le chiavi da \"0\" (lunedì) a \"6\" (domenica)."
                )
        try:
            return normalize_opening_hours_week(value)
        except ValueError as exc:
            raise forms.ValidationError(str(exc))

    def clean(self):
        cleaned = super().clean()
        # Come PUT /api/core/settings: il testo per l'app cliente segue gli orari
        # strutturati, salvo che sia stato cambiato anch'esso.
        if (
            "opening_hours_week" in self.changed_data
            and "opening_hours" not in self.changed_data
            and "opening_hours_week" in cleaned
        ):
            cleaned["opening_hours"] = opening_hours_text(cleaned["opening_hours_week"])
        return cleaned


@admin.register(SalonSettings)
class SalonSettingsAdmin(ModelAdmin):
    form = SalonSettingsAdminForm
    list_display = ("salon", "brand_color", "agenda_fill", "slot_recovery")


@admin.register(DepositRule)
class DepositRuleAdmin(ModelAdmin):
    list_display = ("name", "salon", "amount_type", "amount", "priority", "active")
    list_filter = ("salon", "active")


@admin.register(ActivityLog)
class ActivityLogAdmin(ModelAdmin):
    list_display = ("type", "summary", "actor_name", "salon", "created_at")
    list_filter = ("salon", "type")
    search_fields = ("summary",)
    readonly_fields = [f.name for f in ActivityLog._meta.fields]


@admin.register(OutboxEvent)
class OutboxEventAdmin(ModelAdmin):
    list_display = (
        "event_type", "salon", "status", "attempts", "created_at", "next_attempt_at", "sent_at",
    )
    list_filter = ("status", "event_type")
    search_fields = ("coalesce_key",)


@admin.register(ExternalRef)
class ExternalRefAdmin(ModelAdmin):
    list_display = ("source", "kind", "external_id", "content_type", "object_id", "salon", "created_at")
    list_filter = ("salon", "source", "kind")
    search_fields = ("external_id",)
