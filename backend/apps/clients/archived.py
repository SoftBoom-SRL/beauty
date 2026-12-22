"""La cliente con la scheda archiviata che si fa viva: il salone lo viene a sapere.

Una scheda archiviata non torna attiva da sola perché qualcuno conosce il suo
numero: può essere passato a un'altra persona, che si troverebbe nello storico
di chi non è più cliente. Chi prova a entrare dall'app o compila il modulo dei
contatti fa nascere solo una segnalazione (`knocked`): la dashboard la mostra
in cima ai clienti, con la scheda da riattivare.

Con una prenotazione la visita invece c'è già, e la scheda deve seguirla
(`booked`).
"""

from apps.core.services import log_activity
from common import ratelimit

from .models import Client
from .search import name_fits

# Una segnalazione al giorno per scheda: app e modulo nello stesso giorno sono
# un avviso solo.
NOTICE_WINDOW_SECONDS = 24 * 3600


def knocked(client: Client, what: str, **payload) -> None:
    """Segnala al salone (feed, scope clienti) che la cliente archiviata ha provato a rientrare.

    `what` completa la frase («ha compilato il modulo contatti»).
    """
    if not ratelimit.hit(f"archived-notice:{client.id}", 1, NOTICE_WINDOW_SECONDS):
        return
    _notice(client, f"{what}. Riattivala se vuoi che entri.", payload)


def booked(client: Client, name: str, *, how: str, source: str) -> None:
    """Una prenotazione arrivata da fuori è di questa cliente: se è archiviata non ci resta in silenzio.

    La reception, con la cliente archiviata che richiama, riattiva la scheda e
    prenota (il 409 «Riattivala» di api.py). L'assistente al telefono, Yourang
    e il gestionale esterno mettevano la visita sulla scheda archiviata e basta:
    fuori dalle liste, e i promemoria la saltavano (05-16 della revisione del
    22/12/2026). Se il nome può essere il suo è lei che è tornata, e la scheda
    si riattiva. Con il nome di un'altra il numero può aver cambiato mano:
    decide il salone, che trova la segnalazione.

    `name` è il nome per intero della prenotazione, `how` da dove arriva («al
    telefono»). Va chiamata nella transazione della prenotazione: se non riesce,
    la scheda resta com'era.
    """
    if client.is_active:
        return
    if not name_fits(client, name):
        _notice(
            client,
            f"ci è finita la prenotazione di {name}, arrivata {how}. Riattivala se è la stessa persona.",
            {"source": source},
        )
        return
    client.is_active = True
    client.save(update_fields=["is_active"])
    log_activity(
        client.salon,
        "client.updated",
        f"Cliente riattivato: {client.full_name} ha prenotato {how}",
        payload={"client_id": client.id, "fields": ["is_active"], "source": source},
    )


def _notice(client: Client, what: str, payload: dict) -> None:
    log_activity(
        client.salon,
        "client.reactivation_requested",
        f"{client.full_name}: scheda archiviata, {what}",
        payload={"client_id": client.id, **payload},
    )
