# Chi ha scelto la password di un account nato da un invito non si sa: il link
# lo vede anche chi invita (04-01 della revisione del 22/12/2026). Il campo dice
# se la casella è stata dimostrata; al primo accesso con un'identità Yourang
# verificata la password di un account non dimostrato si butta
# (`accounts.credentials.claim_account`). Fino ad allora non cambia niente per
# nessuno: si entra con la password di sempre.
#
# Gli account che ci sono già partono da «dimostrata», tranne quelli per cui il
# dubbio è reale, e hanno una password da buttare:
#   - quelli la cui email risulta in un invito accettato;
#   - quelli senza nessun salone: l'invito può essere sparito con il salone
#     (una demo rifatta con --reset) o la persona essere stata tolta dal team, e
#     l'account con la sua password resta.
# Chi entra in /admin/ è escluso: quella password l'ha data chi gestisce il
# server, e nessuno la può rifare dall'interno.

from django.db import migrations, models


def forwards(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    Invitation = apps.get_model("accounts", "Invitation")
    Membership = apps.get_model("accounts", "Membership")

    invited = {
        email.strip().lower()
        for email in Invitation.objects.filter(status="accepted").values_list("email", flat=True)
    }
    with_salon = set(Membership.objects.values_list("user_id", flat=True))
    doubtful = [
        user_id
        # «!» in testa è la password inutilizzabile di Django: chi entra solo
        # con Yourang non ha niente da buttare.
        for user_id, email in User.objects.filter(is_staff=False, is_superuser=False)
        .exclude(password__startswith="!")
        .values_list("id", "email")
        if email.strip().lower() in invited or user_id not in with_salon
    ]
    User.objects.filter(id__in=doubtful).update(email_proven=False)


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0009_inviti_sedi"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="email_proven",
            field=models.BooleanField(
                db_default=True,
                default=True,
                help_text="Tolta agli account nati da un invito: al primo accesso con Yourang la password va rifatta.",
                verbose_name="email verificata",
            ),
        ),
        # All'indietro il campo se ne va, e con lui i valori.
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
