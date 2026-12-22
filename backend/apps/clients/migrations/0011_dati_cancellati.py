# Quando i dati personali di una cliente sono stati cancellati: una colonna
# nullable, nessuna scheda esistente cambia.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("clients", "0010_lista_nera")]

    operations = [
        migrations.AddField(
            model_name="client",
            name="erased_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
