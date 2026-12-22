"""Le credenziali di un account quando non si sa ancora di chi è l'email.

L'account nasce anche da un invito al team: chi apre il link sceglie la
password. Ma il link lo vede chi invita (deve poterlo mandare a mano quando la
mail non parte), quindi l'invitante poteva accettarlo al posto dell'altra
persona e tenersi un account con la SUA email e una password scelta da lui.
Quando poi la persona entrava per davvero con Yourang, il codice riusava
quell'account senza toccare la password: chi l'aveva preparata entrava nel
salone di lei da titolare (04-01 della revisione del 22/12/2026).

`User.email_proven` dice se qualcuno ha dimostrato che la casella è sua; qui
c'è che cosa succede quando arriva chi lo dimostra.
"""

import logging

from django.db import transaction
from django.utils import timezone

from .models import StaffRefreshToken, User

logger = logging.getLogger("youty.accounts")


@transaction.atomic
def claim_account(user) -> bool:
    """L'account passa a chi ha dimostrato di avere quella email.

    Password inutilizzabile, sessioni chiuse ovunque (`token_version` e refresh
    revocati), email segnata come verificata. Le appartenenze ai saloni
    restano: chi era stata invitata davvero ritrova il suo team, e una password
    può averla di nuovo dall'admin. Ritorna True se c'era qualcosa da buttare.

    Si rilegge la riga sotto lock: due primi accessi insieme non devono
    revocare la sessione appena aperta dall'altro.
    """
    locked = User.objects.select_for_update().filter(pk=user.pk, email_proven=False).first()
    if locked is None:
        return False
    had_password = locked.has_usable_password()
    locked.set_password(None)   # incrementa token_version: vedi User.set_password
    locked.email_proven = True
    locked.save(update_fields=["password", "token_version", "email_proven"])
    StaffRefreshToken.objects.filter(user=locked).update(revoked_at=timezone.now(), rotated=False)
    # Chi chiama ha in mano l'istanza letta prima: un suo `save()` rimetterebbe
    # la password vecchia.
    user.password, user.token_version, user.email_proven = locked.password, locked.token_version, True
    logger.info("Account %s verificato: password e sessioni di prima azzerate", locked.pk)
    return had_password
