# Il link di pagamento della caparra senza limite di lunghezza, come quello degli
# ordini online: Stripe non dice quanto può essere lungo, l'esempio nella sua
# documentazione è già di 400 caratteri e oltre i 500 PostgreSQL rifiutava di
# salvarlo. Su PostgreSQL da varchar a text non riscrive la tabella.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("agenda", "0019_rimborsi_no_show"),
    ]

    operations = [
        migrations.AlterField(
            model_name="appointment",
            name="deposit_payment_link",
            field=models.TextField(blank=True, default=""),
        ),
    ]
