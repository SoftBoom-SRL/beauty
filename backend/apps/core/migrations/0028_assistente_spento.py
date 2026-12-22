# L'assistente vocale spento dal salone resta spento (05-07 della revisione del
# 22/12/2026): ricollegando Yourang si riaccendeva da solo. Chi l'ha già spento lo
# dice il registro attività: l'ultima riga sulla chiave è «disattivato», e una chiave
# non c'è. `db_default`: durante il deploy il codice di prima crea saloni senza
# conoscere la colonna.

from django.db import migrations, models


def mark_switched_off(apps, schema_editor):
    ActivityLog = apps.get_model("core", "ActivityLog")
    Salon = apps.get_model("core", "Salon")
    off = Salon.objects.filter(voice_api_key_hash__isnull=True).values_list("id", flat=True)
    last = dict(
        ActivityLog.objects.filter(salon_id__in=list(off), type="integration.voice_key")
        .order_by("id")
        .values_list("salon_id", "summary")
    )
    Salon.objects.filter(
        id__in=[salon_id for salon_id, summary in last.items() if summary == "Assistente vocale disattivato"]
    ).update(voice_switched_off=True)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0027_sede_chiusa"),
    ]

    operations = [
        migrations.AddField(
            model_name="salon",
            name="voice_switched_off",
            field=models.BooleanField(db_default=False, default=False, editable=False),
        ),
        migrations.RunPython(mark_switched_off, migrations.RunPython.noop),
    ]
