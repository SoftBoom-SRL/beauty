# Ultimi cognome ed email ricevuti da Yourang per ogni cliente collegata (05-03
# della revisione del 22/12/2026). Nessun riempimento: ai contatti già collegati
# la traccia la dà il primo giro della sync, che intanto riempie solo i campi
# vuoti e non riscrive quello che il salone ha corretto.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("clients", "0010_lista_nera"),
        ("integrations", "0008_assistente_sedi"),
    ]

    operations = [
        migrations.CreateModel(
            name="YourangContactSync",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("contact_id", models.CharField(blank=True, max_length=64)),
                ("remote_last_name", models.CharField(blank=True, max_length=255)),
                ("remote_email", models.CharField(blank=True, max_length=255)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "client",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="clients.client",
                    ),
                ),
            ],
        ),
    ]
