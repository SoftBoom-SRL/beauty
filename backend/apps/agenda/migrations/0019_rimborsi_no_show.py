# I rimborsi dell'addebito no-show fatti dalla dashboard di Stripe, uno per id come
# quelli della caparra (02-08 della revisione del 22/12/2026): restavano negli
# incassi. Il default è anche nel database: durante il deploy il codice di prima
# crea visite senza conoscere la colonna.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("agenda", "0018_origine_importata"),
    ]

    operations = [
        migrations.AddField(
            model_name="appointment",
            name="no_show_refunds",
            field=models.JSONField(
                blank=True,
                db_default=models.Value({}, models.JSONField()),
                default=dict,
            ),
        ),
    ]
