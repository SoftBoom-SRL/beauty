from django.apps import AppConfig


class ClientsConfig(AppConfig):
    name = "apps.clients"
    verbose_name = "Clienti (anagrafica, etichette, note, schede tecniche)"

    def ready(self):
        # La cliente eliminata (diritto all'oblio) porta via note e schede in
        # cascata: con le righe se ne vanno dal disco allegati e foto.
        from common.media import delete_files_with_rows

        from .models import ClientNoteAttachment, TechnicalSheet

        delete_files_with_rows(ClientNoteAttachment, "file")
        delete_files_with_rows(TechnicalSheet, "photo")
