from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline

from .models import CashAdjustment, CashCorrection, DepositRefund, Payment, Sale, SaleLine, SaleRefund


class SaleLineInline(TabularInline):
    model = SaleLine
    extra = 0
    raw_id_fields = ("operator", "service", "product", "gift_card")


class PaymentInline(TabularInline):
    model = Payment
    extra = 0
    raw_id_fields = ("gift_card",)


@admin.register(Sale)
class SaleAdmin(ModelAdmin):
    list_display = ("id", "salon", "kind", "client", "total", "deposit_deducted", "created_at")
    list_filter = ("salon", "kind")
    date_hierarchy = "created_at"
    raw_id_fields = ("salon", "location", "appointment", "client", "created_by")
    inlines = [SaleLineInline, PaymentInline]


@admin.register(SaleLine)
class SaleLineAdmin(ModelAdmin):
    list_display = ("sale", "line_type", "operator", "qty", "unit_price", "discount_pct", "is_gift", "amount")
    list_filter = ("line_type", "is_gift")
    raw_id_fields = ("sale", "operator", "service", "product", "gift_card")


@admin.register(Payment)
class PaymentAdmin(ModelAdmin):
    list_display = ("sale", "method", "amount", "gift_card")
    list_filter = ("method",)
    raw_id_fields = ("sale", "gift_card")


@admin.register(DepositRefund)
class DepositRefundAdmin(ModelAdmin):
    list_display = ("created_at", "salon", "appointment", "amount", "method", "key")
    list_filter = ("salon", "method")
    date_hierarchy = "created_at"
    raw_id_fields = ("salon", "appointment", "deposit_sale")


class _ReadOnlyAdmin(ModelAdmin):
    """Registri delle rettifiche di cassa: dall'admin si leggono, non si scrivono.

    Una riga cambiata qui farebbe tornare una cassa che non torna senza lasciare
    traccia: un errore si corregge con un'altra rettifica dalla dashboard. La
    cancellazione resta quella di Django, perché eliminare un salone di prova
    porta via anche i suoi registri.
    """

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(CashAdjustment)
class CashAdjustmentAdmin(_ReadOnlyAdmin):
    list_display = ("day", "salon", "amount", "method", "reason", "created_by", "created_at")
    list_filter = ("salon", "method")
    date_hierarchy = "day"
    raw_id_fields = ("salon", "location", "created_by")


@admin.register(SaleRefund)
class SaleRefundAdmin(_ReadOnlyAdmin):
    list_display = ("created_at", "salon", "sale", "amount", "method", "reason")
    list_filter = ("salon", "method")
    date_hierarchy = "created_at"
    raw_id_fields = ("salon", "sale", "location", "created_by")


@admin.register(CashCorrection)
class CashCorrectionAdmin(_ReadOnlyAdmin):
    list_display = ("created_at", "salon", "kind", "sale", "adjustment", "actor_name", "reason")
    list_filter = ("salon", "kind")
    date_hierarchy = "created_at"
    raw_id_fields = ("salon", "sale", "adjustment", "actor")
