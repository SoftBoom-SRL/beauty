# L'origine «Importato da un altro gestionale» (05-01 della revisione del
# 22/12/2026): solo l'elenco delle scelte, la colonna non cambia. Le visite
# importate prima restano «Dashboard»: la loro conferma sbagliata è già passata.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("agenda", "0017_lista_attesa_sede"),
    ]

    operations = [
        migrations.AlterField(
            model_name="appointment",
            name="created_via",
            field=models.CharField(
                choices=[
                    ("dashboard", "Dashboard"),
                    ("app", "App cliente"),
                    ("yourang", "Yourang"),
                    ("treatwell", "Gestionale esterno"),
                    ("import", "Importato da un altro gestionale"),
                ],
                default="dashboard",
                max_length=10,
            ),
        ),
    ]
