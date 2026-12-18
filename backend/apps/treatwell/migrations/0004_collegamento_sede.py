# La sede del collegamento con Treatwell. Colonna nuova, vuota per tutti: vuota
# vuol dire «come prima» (prenotazioni da Treatwell nella sede principale, verso
# Treatwell le visite di tutte le sedi), quindi il salone già collegato non vede
# differenze finché il titolare non sceglie la sede. Nessun dato esistente cambia;
# il codice vecchio, durante il deploy, ignora la colonna (nullable).

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0021_settings_exclusive_card"),
        ("treatwell", "0003_testi_generici"),
    ]

    operations = [
        migrations.AddField(
            model_name="treatwellconnection",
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
