from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline

from .models import Cabin, Package, PackageItem, Service, ServiceCategory, ServiceLocationOverride


@admin.register(ServiceCategory)
class ServiceCategoryAdmin(ModelAdmin):
    list_display = ("name_it", "salon", "color", "order")
    list_filter = ("salon",)
    search_fields = ("name_it", "name_en")
    ordering = ("salon", "order")


class ServiceLocationOverrideInline(TabularInline):
    """Il listino del servizio nelle sedi che ne hanno uno diverso da quello del salone."""

    model = ServiceLocationOverride
    extra = 0


@admin.register(Service)
class ServiceAdmin(ModelAdmin):
    list_display = ("name_it", "salon", "category", "duration_min", "price", "active", "order")
    list_filter = ("salon", "category", "active")
    search_fields = ("name_it", "name_en")
    ordering = ("salon", "category__order", "order")
    inlines = [ServiceLocationOverrideInline]
    # gli id e basta: la tendina elencherebbe i servizi di tutti i saloni
    raw_id_fields = ("addon_for",)


class PackageItemInline(TabularInline):
    model = PackageItem
    extra = 1


@admin.register(Package)
class PackageAdmin(ModelAdmin):
    list_display = ("name", "salon", "price", "active")
    list_filter = ("salon", "active")
    search_fields = ("name",)
    inlines = [PackageItemInline]


@admin.register(Cabin)
class CabinAdmin(ModelAdmin):
    list_display = ("name", "salon", "location", "quantity", "active", "order")
    list_filter = ("salon", "active")
    search_fields = ("name",)
