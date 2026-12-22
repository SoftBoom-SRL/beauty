from django.apps import AppConfig


class ClientsConfig(AppConfig):
    name = "apps.clients"
    verbose_name = "Clienti (anagrafica, etichette, note, schede tecniche)"

    def ready(self):
        # Note e schede se ne vanno con la cliente eliminata dall'admin o con i
        # suoi dati personali (`erasure`): con le righe, dal disco, allegati e foto.
        from common.media import delete_files_with_rows

        from .models import ClientNoteAttachment, TechnicalSheet

        delete_files_with_rows(ClientNoteAttachment, "file")
        delete_files_with_rows(TechnicalSheet, "photo")
