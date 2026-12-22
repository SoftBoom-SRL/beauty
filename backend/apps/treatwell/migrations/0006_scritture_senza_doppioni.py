# Quello che il collegamento deve ricordare per non scrivere due volte su
# Treatwell, non rimbalzare le modifiche fatte là e non perdere prenotazioni
# (area 06 della revisione del 22/12/2026):
# - `asked` e `cancelled_by_us` sugli appuntamenti: che cosa abbiamo chiesto noi,
#   e se a toglierlo siamo stati noi;
# - `remote_pending` sugli appuntamenti: che cosa è cambiato là che la visita non ha
#   potuto seguire;
# - `unmapped_staff` sul collegamento: le operatrici con prenotazioni rimaste fuori;
# - `writes_since`: da quando le scritture sono accese. Per chi le ha già accese
#   vale «da adesso»: il recupero guarda solo le visite toccate da qui in poi.
# Colonne nuove con il default anche nel database (o che ammettono null): il codice
# di prima, durante il deploy, continua a scrivere senza conoscerle.

from django.db import migrations, models
from django.utils import timezone


def writes_on_since_now(apps, schema_editor):
    connections = apps.get_model("treatwell", "TreatwellConnection").objects
    connections.filter(writes_enabled=True, writes_since__isnull=True).update(writes_since=timezone.now())


class Migration(migrations.Migration):

    dependencies = [
        ("treatwell", "0005_collegamenti_per_sede"),
    ]

    operations = [
        migrations.AddField(
            model_name="treatwellappointment",
            name="asked",
            field=models.JSONField(blank=True, db_default=models.Value({}, models.JSONField()), default=dict),
        ),
        migrations.AddField(
            model_name="treatwellappointment",
            name="cancelled_by_us",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.AddField(
            model_name="treatwellappointment",
            name="remote_pending",
            field=models.JSONField(blank=True, db_default=models.Value({}, models.JSONField()), default=dict),
        ),
        migrations.AddField(
            model_name="treatwellconnection",
            name="unmapped_staff",
            field=models.JSONField(blank=True, db_default=models.Value([], models.JSONField()), default=list),
        ),
        migrations.AddField(
            model_name="treatwellconnection",
            name="writes_since",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(writes_on_since_now, migrations.RunPython.noop),
    ]
