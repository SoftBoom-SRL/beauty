from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import TreatwellAppointment, TreatwellConnection, TreatwellOp


@admin.register(TreatwellConnection)
class TreatwellConnectionAdmin(ModelAdmin):
    list_display = ("salon", "location", "online", "treatwell_logged_in", "writes_enabled", "last_seen_at", "plugin_version")
    readonly_fields = ("bridge_key_hash", "bridge_key_created_at", "pairing_code_hash", "pairing_expires_at", "ref_source")
    search_fields = ("salon__name",)


@admin.register(TreatwellAppointment)
class TreatwellAppointmentAdmin(ModelAdmin):
    list_display = ("treatwell_id", "salon", "appointment", "origin", "remote_start", "remote_state")
    list_filter = ("salon", "origin", "remote_state")
    search_fields = ("treatwell_id",)


@admin.register(TreatwellOp)
class TreatwellOpAdmin(ModelAdmin):
    list_display = ("id", "salon", "kind", "status", "appointment", "attempts", "created_at", "last_error")
    list_filter = ("salon", "kind", "status")
