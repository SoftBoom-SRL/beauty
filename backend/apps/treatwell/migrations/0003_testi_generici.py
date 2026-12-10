# Il collegamento si mostra agli utenti con un nome generico («gestionale
# esterno», «agenda esterna»): i testi già scritti nei dati dei saloni collegati
# (origine delle clienti importate, nota delle visite arrivate da lì, motivo
# delle disdette, registro attività) si rinominano allo stesso modo. Solo nei
# saloni che hanno un collegamento: altrove «Treatwell» può essere un'origine
# scritta a mano dal salone, e resta com'è.

from django.db import migrations, models

PHRASES = [
    ("Prenotazione da Treatwell", "Prenotazione dal gestionale esterno"),
    ("Importati da Treatwell", "Importati dal gestionale esterno"),
    ("Import da Treatwell", "Import dal gestionale esterno"),
    ("Su Treatwell", "Sul gestionale esterno"),
    ("su Treatwell", "sul gestionale esterno"),
    ("plugin Treatwell", "plugin dell'agenda esterna"),
    ("Plugin Treatwell", "Plugin dell'agenda esterna"),
    ("Scritture su Treatwell", "Scritture sul gestionale esterno"),
    ("con Treatwell", "con il gestionale esterno"),
    ("da Treatwell", "dal gestionale esterno"),
    ("a Treatwell", "al gestionale esterno"),
    ("Treatwell", "gestionale esterno"),
]


def _generic(text: str) -> str:
    for old, new in PHRASES:
        text = text.replace(old, new)
    return text


def rename(apps, schema_editor):
    Connection = apps.get_model("treatwell", "TreatwellConnection")
    Client = apps.get_model("clients", "Client")
    Appointment = apps.get_model("agenda", "Appointment")
    Service = apps.get_model("catalog", "Service")
    ServiceCategory = apps.get_model("catalog", "ServiceCategory")
    ActivityLog = apps.get_model("core", "ActivityLog")

    salons = list(Connection.objects.values_list("salon_id", flat=True))
    if not salons:
        return
    Client.objects.filter(salon_id__in=salons, origin="Treatwell").update(origin="Gestionale esterno")
    Appointment.objects.filter(salon_id__in=salons, created_via="treatwell", note="Da Treatwell").update(note="Dal gestionale esterno")
    Appointment.objects.filter(salon_id__in=salons, cancel_reason="Annullato su Treatwell").update(cancel_reason="Annullato sul gestionale esterno")
    Service.objects.filter(salon_id__in=salons, name_it="Prenotazione Treatwell").update(name_it="Prenotazione da gestionale esterno")
    ServiceCategory.objects.filter(salon_id__in=salons, name_it="Treatwell").update(name_it="Gestionale esterno")

    rows = list(ActivityLog.objects.filter(salon_id__in=salons, summary__contains="Treatwell").only("id", "summary"))
    for row in rows:
        row.summary = _generic(row.summary)
    ActivityLog.objects.bulk_update(rows, ["summary"], batch_size=500)


class Migration(migrations.Migration):

    dependencies = [
        ("treatwell", "0002_venue_cursor_reference"),
        ("agenda", "0015_testi_generici"),
        ("clients", "0009_telefono_facoltativo_e_contatto"),
        ("catalog", "0007_servizi_archiviati"),
        ("core", "0021_settings_exclusive_card"),
    ]

    operations = [
        migrations.AlterField(
            model_name="treatwellappointment",
            name="origin",
            field=models.CharField(choices=[("treatwell", "Gestionale esterno"), ("youty", "Agenda del portale")], max_length=10),
        ),
        migrations.RunPython(rename, migrations.RunPython.noop),
    ]
