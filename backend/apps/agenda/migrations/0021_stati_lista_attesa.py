# Via «Prenotata» e «Scaduta» dagli stati della lista d'attesa: nessuna riga di codice li ha
# mai scritti, e chi ha preso il posto lo dice l'agenda (01-03 della revisione del 22/12/2026).
# Cambiano solo le scelte: la tabella resta com'è.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("agenda", "0020_link_caparra_senza_limite"),
    ]

    operations = [
        migrations.AlterField(
            model_name="waitlistentry",
            name="status",
            field=models.CharField(
                choices=[("active", "Attiva"), ("contacted", "Contattata")], default="active", max_length=10,
            ),
        ),
    ]
