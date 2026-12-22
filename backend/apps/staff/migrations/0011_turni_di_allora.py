# Il turno dei giorni di assenza già passati, com'era quando è stato cambiato:
# una colonna nullable, le assenze che ci sono si contano come prima.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("staff", "0010_turni_per_sede")]

    operations = [
        migrations.AddField(
            model_name="absence",
            name="past_shifts",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
