"""Storico di una visita: chi l'ha creata, spostata, modificata, annullata, incassata, e quando.

Non c'è una tabella nuova: ogni gesto sull'appuntamento scrive già una riga
nel registro attività (`core.services.log_activity`) con l'id della visita nel
payload. Qui si rileggono quelle righe:

- `appointment_id`: quasi tutte (creazione, modifica, spostamento, stacco,
  check-in, inizio, no-show, annullamento, incasso, caparra, Treatwell…);
- `created_id`: lo stacco, per la visita NATA dallo stacco di un servizio;
- `appointment_ids`: «torna indietro», che può toccare più visite insieme.

Le righe scritte prima di oggi si trovano con le stesse chiavi: lo storico vale
anche per le visite già in agenda.

Chi guarda vede le righe che vedrebbe nel feed dal vivo (`core.livefeed`):
l'addebito di un no-show (`sale.*`) con l'importo resta a chi ha la cassa.
"""

import datetime as dt

from django.db.models import Q

from apps.core.livefeed import allowed_prefixes
from apps.core.models import ActivityLog

from ..models import Appointment

# Margine sull'inizio della ricerca: la riga di creazione si scrive un istante
# dopo l'appuntamento, ma orologi e transazioni non sono al microsecondo.
_SINCE_MARGIN = dt.timedelta(minutes=1)
UNDO_TYPE = "appointment.undone"


def appointment_history(appointment: Appointment, *, is_owner: bool, scopes) -> list[dict]:
    """Le righe del registro su questa visita, dalla più vecchia, visibili a chi chiede."""
    rows = ActivityLog.objects.filter(
        salon_id=appointment.salon_id,
        # Prima della visita non può esserci niente su di lei: il limite fa
        # usare l'indice (salone, data) invece di scorrere tutto il registro.
        created_at__gte=appointment.created_at - _SINCE_MARGIN,
    )
    direct = rows.filter(
        Q(payload__appointment_id=appointment.id) | Q(payload__created_id=appointment.id)
    )
    # `appointment_ids` è un elenco: «contiene» sui JSON non c'è su ogni
    # database, e le righe di «torna indietro» sono poche. Si filtrano qui.
    undone = [
        row
        for row in rows.filter(type=UNDO_TYPE)
        if appointment.id in (row.payload or {}).get("appointment_ids", [])
    ]
    prefixes = allowed_prefixes(is_owner, scopes)
    found = {row.id: row for row in list(direct) + undone}
    return [
        {
            "id": row.id,
            "type": row.type,
            "summary": row.summary,
            "actor_name": row.actor_name,
            "created_at": row.created_at,
            # «treatwell», «yourang», …: da dove è arrivato il gesto, se non dalla dashboard
            "source": str((row.payload or {}).get("source") or ""),
        }
        for row in sorted(found.values(), key=lambda r: (r.created_at, r.id))
        if row.type.startswith(prefixes)
    ]
