# La visita com'era nel file da cui è stata importata (01-05 della revisione del 22/12/2026):
# spostata dalla reception, ricaricando il file si raddoppiava. Vuota per le visite di prima,
# di cui non si sa più com'erano. Il default nel database serve durante il deploy, quando il
# codice di prima crea visite senza conoscere la colonna.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("agenda", "0021_stati_lista_attesa"),
    ]

    operations = [
        migrations.AddField(
            model_name="appointment",
            name="import_key",
            field=models.CharField(blank=True, db_default="", default="", max_length=64),
        ),
    ]
