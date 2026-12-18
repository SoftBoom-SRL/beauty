# Interruttori dei consensi nella web app: una tabella nuova, vuota.
# Solo additiva: senza riga valgono i default (tutto spento), cioè la web app
# di prima per ogni salone esistente.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("consents", "0001_consensi_firme_salute"),
        ("core", "0023_settings_new_client_badge"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ConsentSettings",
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
                ("app_enabled", models.BooleanField(db_default=False, default=False)),
                ("app_health", models.BooleanField(db_default=False, default=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "salon",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="consent_settings",
                        to="core.salon",
                    ),
                ),
                (
                    "updated_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "impostazioni dei consensi",
                "verbose_name_plural": "impostazioni dei consensi",
            },
        ),
    ]
