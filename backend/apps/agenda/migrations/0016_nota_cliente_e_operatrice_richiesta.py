# Nota della cliente sulla visita e operatrice scelta o assegnata: due colonne
# nuove, con db_default o nullable. Le visite di prima restano come sono
# (nota vuota, operatrice «non si sa»: nessun segno in agenda).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("agenda", "0015_testi_generici"),
    ]

    operations = [
        migrations.AddField(
            model_name="appointment",
            name="client_note",
            field=models.TextField(blank=True, db_default="", default=""),
        ),
        migrations.AddField(
            model_name="appointmentservice",
            name="operator_requested",
            field=models.BooleanField(blank=True, default=None, null=True),
        ),
    ]
