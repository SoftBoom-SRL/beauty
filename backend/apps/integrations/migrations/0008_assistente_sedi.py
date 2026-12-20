# Gli strumenti dell'assistente vocale si installano su Yourang e lì restano come
# li ha lasciati l'ultima installazione: un salone che passa a più sedi deve
# reinstallarli perché l'agente possa scegliere la sede. Questo campo dice se gli
# strumenti installati conoscono le sedi. Solo una colonna nuova con default anche
# nel database (db_default): il codice vecchio, che durante il deploy gira già
# sullo schema nuovo, non la conosce e i suoi INSERT la lasciano a False.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("integrations", "0007_caccia22_integrazioni_segnaposto_idoneo"),
    ]

    operations = [
        migrations.AddField(
            model_name="yourangconnection",
            name="voice_locations",
            field=models.BooleanField(db_default=False, default=False),
        ),
    ]
