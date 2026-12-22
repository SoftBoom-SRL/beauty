# Due gesti in più che «Indietro» sa disfare, sulla lista «da richiamare»: il ripristino di
# una visita liberata e «Fatto» (09-11 della revisione del 22/12/2026). Cambiano solo le
# scelte: la tabella resta com'è.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("agenda", "0022_chiave_import"),
    ]

    operations = [
        migrations.AlterField(
            model_name="undoentry",
            name="kind",
            field=models.CharField(
                choices=[
                    ("create", "Creazione"), ("move", "Spostamento"), ("edit", "Modifica"), ("split", "Stacco"),
                    ("cancel", "Annullamento"), ("no_show", "No-show"), ("status", "Cambio stato"),
                    ("restore", "Ripristino"), ("called_back", "Cliente richiamata"),
                    ("pause_create", "Pausa aggiunta"), ("pause_update", "Pausa spostata"),
                    ("pause_delete", "Pausa rimossa"),
                ],
                max_length=20,
            ),
        ),
    ]
