# I rimborsi Stripe di un ordine online si tengono uno per id, come quelli della
# caparra (02-01 e 02-02 della revisione del 22/12/2026). La colonna ha il
# default anche nel database: durante il deploy il codice di prima crea ordini
# senza conoscerla. Agli ordini già rimborsati si scrive il rimborso che hanno:
# senza, un evento vecchio di un altro tentativo li faceva tornare «da rimborsare».

from decimal import Decimal

from django.db import migrations, models


def forwards(apps, schema_editor):
    ShopOrder = apps.get_model("shop", "ShopOrder")
    for order in ShopOrder.objects.filter(status="refunded", stripe_refunds={}).exclude(refund_id=""):
        order.stripe_refunds = {
            order.refund_id: {
                "amount_cents": int(order.total * Decimal(100)),
                "status": order.refund_status or "succeeded",
            },
        }
        order.save(update_fields=["stripe_refunds"])


class Migration(migrations.Migration):

    dependencies = [
        ("shop", "0001_negozio_online"),
    ]

    operations = [
        migrations.AddField(
            model_name="shoporder",
            name="stripe_refunds",
            field=models.JSONField(
                blank=True,
                db_default=models.Value({}, models.JSONField()),
                default=dict,
            ),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
