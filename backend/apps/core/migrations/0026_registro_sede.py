# Il registro attività ha la sede da sempre, ma quasi nessuno la scriveva: una
# riga senza sede è di tutto il salone, e la legge anche chi è limitata a
# un'altra (04-03 della revisione del 22/12/2026). Da ora la scrive chi
# registra; questa migrazione la mette sulle righe già scritte, ricavandola
# dall'oggetto di cui parlano (la visita, la vendita, l'operatrice…), il cui id
# è nel payload.
#
# In tutti i saloni, anche quelli con una sede sola: il giorno in cui ne aprono
# una seconda, lo storico della prima è già al suo posto. Solo sulle righe senza
# sede: una già scritta non si tocca. Se l'oggetto non c'è più, o non ha una
# sede, la riga resta di tutto il salone, com'è oggi. Rilanciata non cambia niente.

from collections import defaultdict

from django.db import migrations

BATCH = 1000

# (inizio del tipo, chiave nel payload, modello, campo con la sede)
SOURCES = [
    ("appointment.", "appointment_id", ("agenda", "Appointment"), "location_id"),
    ("appointment.undone", "appointment_ids", ("agenda", "Appointment"), "location_id"),
    ("deposit.", "appointment_id", ("agenda", "Appointment"), "location_id"),
    ("treatwell.", "appointment_id", ("agenda", "Appointment"), "location_id"),
    ("automation.send_failed", "appointment_id", ("agenda", "Appointment"), "location_id"),
    ("sale.", "sale_id", ("sales", "Sale"), "location_id"),
    # una vendita annullata non c'è più: resta la visita che pagava
    ("sale.", "appointment_id", ("agenda", "Appointment"), "location_id"),
    ("sale.voided", "appointment_ids", ("agenda", "Appointment"), "location_id"),
    ("giftcard.", "sale_id", ("sales", "Sale"), "location_id"),
    ("loyalty.", "sale_id", ("sales", "Sale"), "location_id"),
    ("coupon.redeemed", "sale_id", ("sales", "Sale"), "location_id"),
    ("sales_note.", "note_id", ("sales", "SalesNote"), "operator__location_id"),
    ("pause.", "pause_id", ("agenda", "Pause"), "operator__location_id"),
    ("waitlist.", "entry_id", ("agenda", "WaitlistEntry"), "location_id"),
    ("operator.", "operator_id", ("staff", "Operator"), "location_id"),
    ("hr.", "operator_id", ("staff", "Operator"), "location_id"),
    ("cabin.", "cabin_id", ("catalog", "Cabin"), "location_id"),
]


def _object_id(payload, key):
    value = (payload or {}).get(key)
    if isinstance(value, list):   # più visite nello stesso gesto: la sede è quella della prima
        value = value[0] if value else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def forwards(apps, schema_editor):
    ActivityLog = apps.get_model("core", "ActivityLog")
    orphans = ActivityLog.objects.filter(location__isnull=True)
    for salon_id in list(orphans.order_by("salon_id").values_list("salon_id", flat=True).distinct()):
        for prefix, key, model, field in SOURCES:
            wanted = defaultdict(list)   # id dell'oggetto → righe del registro che ne parlano
            rows = orphans.filter(salon_id=salon_id, type__startswith=prefix).values_list("id", "payload")
            for log_id, payload in rows.iterator(chunk_size=BATCH):
                object_id = _object_id(payload, key)
                if object_id is not None:
                    wanted[object_id].append(log_id)
            ids = list(wanted)
            by_location = defaultdict(list)
            for i in range(0, len(ids), BATCH):
                found = apps.get_model(*model).objects.filter(
                    id__in=ids[i:i + BATCH], salon_id=salon_id, **{f"{field}__isnull": False}
                ).values_list("id", field)
                for object_id, location_id in found:
                    by_location[location_id] += wanted[object_id]
            for location_id, log_ids in by_location.items():
                for i in range(0, len(log_ids), BATCH):
                    ActivityLog.objects.filter(id__in=log_ids[i:i + BATCH]).update(location_id=location_id)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0025_outbox_salone_dimostrativo"),
        ("agenda", "0017_lista_attesa_sede"),
        ("catalog", "0011_aggiuntivi_per_servizio"),
        ("sales", "0013_rimborsi_di_vendita"),
        ("staff", "0010_turni_per_sede"),
    ]

    operations = [
        # All'indietro la sede resta: non dà fastidio a nessuno, e non si sa più
        # quali righe l'avessero ricevuta qui.
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
