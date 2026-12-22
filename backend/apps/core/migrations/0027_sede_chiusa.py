# Quando una sede è stata chiusa (null = aperta). Eliminarla dava le sue visite,
# i suoi incassi e le sue operatrici a tutte le altre sedi, perché «senza sede»
# vuol dire «di tutte» (08-01 della revisione del 22/12/2026): ora una sede con
# una storia si chiude e i suoi dati restano suoi. Le sedi che ci sono restano
# aperte; quelle già eliminate non si possono ricostruire. Il campo ammette null,
# quindi il codice di prima, durante il deploy, continua a creare sedi.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0026_registro_sede"),
    ]

    operations = [
        migrations.AddField(
            model_name="location",
            name="closed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
