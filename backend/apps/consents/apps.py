from django.apps import AppConfig


class ConsentsConfig(AppConfig):
    name = "apps.consents"
    verbose_name = "Consensi (moduli firmati, dichiarazione di salute, preferenze marketing)"

    def ready(self):
        # Diritto all'oblio: le firme se ne vanno con i dati personali della
        # cliente (`clients.erasure`), o in cascata con lei o col salone eliminati
        # dall'admin, e con le righe i PNG della firma su disco.
        from common.media import delete_files_with_rows

        from .models import ConsentSignature

        delete_files_with_rows(ConsentSignature, "signature_image")
