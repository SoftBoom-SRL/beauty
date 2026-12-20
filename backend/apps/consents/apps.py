from django.apps import AppConfig


class ConsentsConfig(AppConfig):
    name = "apps.consents"
    verbose_name = "Consensi (moduli firmati, dichiarazione di salute, preferenze marketing)"

    def ready(self):
        # Diritto all'oblio: eliminata la cliente (o il salone), le righe delle
        # firme spariscono in cascata, e con loro i PNG della firma su disco.
        from common.media import delete_files_with_rows

        from .models import ConsentSignature

        delete_files_with_rows(ConsentSignature, "signature_image")
