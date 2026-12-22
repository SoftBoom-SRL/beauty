# Le carte premio della fedeltà ricaricate con denaro vero, che da ora non si ricaricano più
# (03-06 della revisione del 22/12/2026): chi ci ha messo 500 € non maturava più punti,
# perché la spesa con una carta premio non ne dà. Prendono il metodo della prima ricarica
# e diventano carte come le altre; il resto del premio che c'era sopra darà i suoi punti.

from django.db import migrations


def paid_cards(apps, schema_editor):
    GiftCard = apps.get_model("marketing", "GiftCard")
    Payment = apps.get_model("sales", "Payment")
    SaleLine = apps.get_model("sales", "SaleLine")
    topped_up = SaleLine.objects.filter(gift_card__paid_method="loyalty").order_by("id")
    done = set()
    for card_id, sale_id in topped_up.values_list("gift_card_id", "sale_id"):
        if card_id in done:
            continue
        done.add(card_id)
        method = Payment.objects.filter(sale_id=sale_id).order_by("id").values_list("method", flat=True).first()
        GiftCard.objects.filter(pk=card_id).update(paid_method=method or "other")


class Migration(migrations.Migration):

    dependencies = [
        ("marketing", "0010_exclusive_card"),
        ("sales", "0015_sede_del_pagamento"),
    ]

    operations = [migrations.RunPython(paid_cards, migrations.RunPython.noop)]
