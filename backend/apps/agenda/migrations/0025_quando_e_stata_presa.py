# Quando era stata presa una visita nata staccando un servizio da un'altra (n. 4 della
# revisione del 23/12/2026): la lista d'attesa non la conta come un posto nuovo.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("agenda", "0024_lista_attesa_contattata_il"),
    ]

    operations = [
        migrations.AddField(
            model_name="appointment",
            name="booked_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
