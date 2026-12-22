# La sede in cui entra il denaro di un saldo, quando non è quella della vendita: un conto
# di Africano pagato a Prati sta nella cassa di Prati (03-05 della revisione del 22/12/2026).
# Null = la sede della vendita: è il caso di tutti i pagamenti che ci sono.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0028_assistente_spento"),
        ("sales", "0014_punti_della_vendita"),
    ]

    operations = [
        migrations.AddField(
            model_name="payment",
            name="location",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="core.location",
            ),
        ),
    ]
