# Registro dei consensi: due tipi nuovi (flag privacy, promemoria WhatsApp) e
# la fonte «modulo contatti». Solo le choices: nessun SQL (no-op su
# PostgreSQL), nessuna riga toccata.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("consents", "0002_impostazioni_app"),
    ]

    operations = [
        migrations.AlterField(
            model_name="consentevent",
            name="kind",
            field=models.CharField(
                choices=[
                    ("marketing", "Consenso marketing"),
                    ("channel", "Canale marketing"),
                    ("document", "Modulo"),
                    ("privacy", "Informativa privacy"),
                    ("reminders", "Promemoria WhatsApp"),
                ],
                max_length=12,
            ),
        ),
        migrations.AlterField(
            model_name="consentevent",
            name="source",
            field=models.CharField(
                blank=True,
                choices=[
                    ("", "Non indicata"),
                    ("dashboard", "Dashboard"),
                    ("app", "App cliente"),
                    ("signature", "Firma di un modulo"),
                    ("import", "Import"),
                    ("form", "Modulo contatti"),
                ],
                default="",
                max_length=12,
            ),
        ),
    ]
