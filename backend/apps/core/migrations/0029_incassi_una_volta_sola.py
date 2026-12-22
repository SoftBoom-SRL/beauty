# Un incasso mandato due volte dopo un errore di rete si registrava due volte (03-17
# e 10-03 della revisione del 22/12/2026): qui stanno le chiavi degli invii, uniche
# per salone. Vedi `core/once.py`.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0028_assistente_spento"),
    ]

    operations = [
        migrations.CreateModel(
            name="SubmittedRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(max_length=64)),
                ("kind", models.CharField(max_length=40)),
                ("fingerprint", models.CharField(max_length=64)),
                ("result_id", models.BigIntegerField(null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "salon",
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="core.salon"),
                ),
            ],
            options={
                "indexes": [models.Index(fields=["created_at"], name="core_submit_created_efee4d_idx")],
                "constraints": [
                    models.UniqueConstraint(fields=("salon", "key"), name="submitted_request_once"),
                ],
            },
        ),
    ]
