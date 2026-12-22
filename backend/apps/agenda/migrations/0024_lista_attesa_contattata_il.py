# Quando una cliente in lista d'attesa è stata contattata (09-14 della revisione del
# 22/12/2026): la reception la vede ancora per qualche giorno, invece di perderla appena
# segnata. Le contattate di prima restano senza data, e fuori dall'elenco com'erano.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("agenda", "0023_gesti_da_richiamare"),
    ]

    operations = [
        migrations.AddField(
            model_name="waitlistentry",
            name="contacted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
