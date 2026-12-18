from django.apps import AppConfig


class InventoryConfig(AppConfig):
    name = "apps.inventory"
    verbose_name = "Inventory (prodotti, fornitori, movimenti, ordini)"

    def ready(self):
        from . import signals  # noqa: F401  (la sede eliminata lascia la merce alla predefinita)
