from django.apps import AppConfig


class StaffConfig(AppConfig):
    name = "apps.staff"
    verbose_name = "Staff (operatrici, turni, assenze)"

    def ready(self):
        # Un contratto cancellato (anche in cascata con l'operatrice o il
        # salone) porta via dal disco il suo documento: dati salariali.
        from common.media import delete_files_with_rows

        from .models import OperatorContract

        delete_files_with_rows(OperatorContract, "document")
