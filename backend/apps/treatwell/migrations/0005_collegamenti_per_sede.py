# Treatwell su più sedi: un collegamento per sede (rilievo #3).
#
# Solo aggiunte, nessun dato esistente cambia:
# - `ref_source` nuova, con default anche nel database (`db_default`): la riga di
#   chi è già collegato vale «treatwell», la sorgente dei suoi abbinamenti di
#   sempre, e il codice di prima, durante il deploy, crea collegamenti senza
#   conoscere il campo. Su PostgreSQL 11+ una colonna con un default costante non
#   riscrive la tabella.
# - `connection` nuova e vuota su visite collegate e operazioni: vuota vuol dire
#   «il primo collegamento del salone», cioè tutte le righe di oggi.
# - Il salone smette di essere unico (OneToOne → FK). Su PostgreSQL si toglie
#   SOLO il vincolo unico su `salon_id` e si mette l'indice semplice:
#   l'`AlterField` di Django toglierebbe e rimetterebbe anche la chiave esterna
#   verso `core_salon`, che si riconvalida bloccando le scritture sui saloni.
#   Il codice di prima legge la riga del salone come OneToOne: finché ce n'è una
#   sola (fino a quando il titolare collega una seconda sede) funziona uguale.
# - I vincoli nuovi (una sede un collegamento, al più uno «per tutte le sedi»,
#   una sola sorgente per salone) li rispetta già ogni salone di oggi, che di
#   collegamenti ne ha al più uno.

import django.db.models.deletion
from django.db import migrations, models


class SalonNoLongerUnique(migrations.AlterField):
    """`AlterField` del salone che su PostgreSQL non tocca la chiave esterna."""

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor != "postgresql":
            return super().database_forwards(app_label, schema_editor, from_state, to_state)
        model = to_state.apps.get_model(app_label, self.model_name)
        field = model._meta.get_field(self.name)
        for name in schema_editor._constraint_names(model, [field.column], unique=True, primary_key=False):
            schema_editor.execute(schema_editor._delete_unique_sql(model, name))
        schema_editor.execute(schema_editor._create_index_sql(model, fields=[field]))

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor != "postgresql":
            return super().database_backwards(app_label, schema_editor, from_state, to_state)
        # Si torna indietro solo con al più un collegamento per salone: con due, il
        # vincolo unico non si rimette (lo dice PostgreSQL).
        model = from_state.apps.get_model(app_label, self.model_name)
        field = model._meta.get_field(self.name)
        for name in schema_editor._constraint_names(model, [field.column], index=True, unique=False):
            schema_editor.execute(schema_editor._delete_index_sql(model, name))
        schema_editor.execute(schema_editor._create_unique_sql(model, [field]))


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0023_settings_new_client_badge"),
        ("treatwell", "0004_collegamento_sede"),
    ]

    operations = [
        migrations.AddField(
            model_name="treatwellconnection",
            name="ref_source",
            field=models.CharField(db_default="treatwell", default="treatwell", max_length=40),
        ),
        SalonNoLongerUnique(
            model_name="treatwellconnection",
            name="salon",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="treatwell_connections",
                to="core.salon",
            ),
        ),
        migrations.AddConstraint(
            model_name="treatwellconnection",
            constraint=models.UniqueConstraint(
                fields=("salon", "location"), name="uniq_treatwell_connection_location"
            ),
        ),
        migrations.AddConstraint(
            model_name="treatwellconnection",
            constraint=models.UniqueConstraint(
                condition=models.Q(("location__isnull", True)),
                fields=("salon",),
                name="uniq_treatwell_connection_all_locations",
            ),
        ),
        migrations.AddConstraint(
            model_name="treatwellconnection",
            constraint=models.UniqueConstraint(
                fields=("salon", "ref_source"), name="uniq_treatwell_connection_source"
            ),
        ),
        migrations.AddField(
            model_name="treatwellappointment",
            name="connection",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="+",
                to="treatwell.treatwellconnection",
            ),
        ),
        migrations.AddField(
            model_name="treatwellop",
            name="connection",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="+",
                to="treatwell.treatwellconnection",
            ),
        ),
    ]
