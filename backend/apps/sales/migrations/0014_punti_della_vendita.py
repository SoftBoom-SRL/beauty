# Quanti punti e timbri ha dato ogni vendita: annullandola se ne tolgono altrettanti
# (03-02 della revisione del 22/12/2026). Null per le vendite che ci sono: non si sa, e
# si ricalcolano come prima. Ammettendo null, il codice di prima continua a vendere
# durante il deploy.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0013_rimborsi_di_vendita"),
    ]

    operations = [
        migrations.AddField(
            model_name="sale",
            name="loyalty_points",
            field=models.JSONField(blank=True, editable=False, null=True),
        ),
    ]
