from django.apps import AppConfig


class TreatwellConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.treatwell"
    verbose_name = "Collegamento Treatwell"

    def ready(self):
        # Le modifiche all'agenda dei saloni collegati vanno anche su Treatwell,
        # e il segnaposto «Prenotazione Treatwell» resta idoneo per ogni operatrice.
        from . import signals  # noqa: F401
