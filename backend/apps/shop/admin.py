from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline

from .models import ShopListing, ShopOrder, ShopOrderLine, ShopSettings


@admin.register(ShopSettings)
class ShopSettingsAdmin(ModelAdmin):
    list_display = ("salon", "enabled", "pickup_enabled", "shipping_enabled", "shipping_cost")
    list_filter = ("enabled",)


@admin.register(ShopListing)
class ShopListingAdmin(ModelAdmin):
    list_display = ("__str__", "salon", "product", "online_price", "active", "order")
    list_filter = ("salon", "active")
    search_fields = ("title_it", "product__name")
    raw_id_fields = ("product",)


class ShopOrderLineInline(TabularInline):
    model = ShopOrderLine
    extra = 0
    raw_id_fields = ("listing", "product")


@admin.register(ShopOrder)
class ShopOrderAdmin(ModelAdmin):
    list_display = ("code", "salon", "client", "status", "fulfilment", "total", "created_at")
    list_filter = ("salon", "status", "fulfilment")
    search_fields = ("client__first_name", "client__last_name", "stripe_payment_intent_id")
    raw_id_fields = ("client", "sale", "location")
    inlines = [ShopOrderLineInline]
