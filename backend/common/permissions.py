"""Permessi per ambito (scope), come da manuale: ruoli con permessi per area.

Il titolare (Membership.is_owner) bypassa ogni controllo.
"""

from django.db.models import Q
from django.http import Http404
from ninja.errors import HttpError

from common.auth import LOCATIONS_UNREAD
from common.utils import salon_get

SCOPES = [
    "agenda",        # Agenda
    "clients",       # Schede cliente
    "sales",         # Vendite & checkout
    "inventory",     # Magazzino & rettifiche
    "pricing",       # Listino & prezzi
    "marketing",     # Coupon / fedeltà / marketing / comunicazioni / automazioni
    "team",          # Team & permessi / staff
    "activity_log",  # Registro attività
    "insights",      # Analisi dati
    "integrations",  # Integrazione Yourang e assistente vocale (non lo scollegamento)
]


def has_scope(ctx, scope: str) -> bool:
    """Vero se chi chiama ha il permesso `scope`; il titolare li ha tutti.

    È la regola di `require_scope` per chi non deve rifiutare la richiesta ma
    solo decidere cosa mostrare: incassi a zero nella scheda cliente, costo
    orario nascosto, token dei webhook mascherati. Le viste la riscrivevano a
    mano (`ctx.is_owner or "sales" in ctx.scopes`) in sei punti, e una regola
    del titolare cambiata qui non sarebbe arrivata a nessuna delle copie.

    Stessa espressione e stesso ordine di valutazione delle copie: `scopes` non
    si legge nemmeno quando chi chiama è il titolare.
    """
    return ctx.is_owner or scope in ctx.scopes


def require_scope(ctx, scope: str) -> None:
    if has_scope(ctx, scope):
        return
    raise HttpError(403, f"Permesso mancante: {scope}")


def require_owner(ctx) -> None:
    """Titolare o supporto Yourang (vedi `accounts.sessions.acts_as_owner`)."""
    if not ctx.is_owner:
        raise HttpError(403, "Funzione riservata al titolare")

# ---- Sedi --------------------------------------------------------------------
#
# Un membro può essere limitato ad alcune sedi (`Membership.locations`): vede e
# tocca solo i dati operativi di quelle (agenda, cassa, operatrici, analisi).
# Le clienti restano del salone. Senza sedi assegnate, e per il titolare, vale
# «tutte»: per chi c'era prima non cambia niente. Ciò che non ha sede (una
# visita importata, una vendita al banco) resta visibile a tutti, come in
# agenda col filtro della sede.


def allowed_location_ids(ctx):
    """Le sedi consentite a chi chiama: un frozenset di id, o None = tutte.

    Letta una volta per richiesta e tenuta nel contesto. Un contesto senza
    membership (i test che chiamano le viste a mano) vede tutto, come prima.
    """
    ids = getattr(ctx, "location_ids", None)
    if ids is LOCATIONS_UNREAD:
        from apps.accounts.sessions import membership_location_ids  # lazy: evita cicli

        ids = None if ctx.is_owner else membership_location_ids(ctx.membership)
        ctx.location_ids = ids
    return ids


def can_see_location(ctx, location_id) -> bool:
    """Vero se chi chiama vede i dati della sede; quelli senza sede li vedono tutti."""
    if location_id is None:
        return True
    ids = allowed_location_ids(ctx)
    return ids is None or location_id in ids


def require_location(ctx, location_id) -> None:
    """403 se la sede chiesta non è fra quelle di chi chiama (None = nessuna sede: passa)."""
    if not can_see_location(ctx, location_id):
        raise HttpError(403, "Non hai accesso a questa sede")


def open_location(ctx, location_id):
    """La sede del salone con quell'id (404 se non lo è) per scriverci qualcosa di nuovo: 400 se è chiusa.

    Una sede chiusa (`core.locations`) tiene la sua storia ma non riceve più
    niente: con una pagina rimasta aperta si prenotava o si incassava in una
    sede che l'agenda non mostra più. Chi legge lo storico di una sede passa
    invece da `location_scope`, che le accetta tutte.
    """
    from apps.core.models import Location  # lazy: common non dipende dalle app

    location = salon_get(Location, ctx, location_id)
    if location.closed_at is not None:
        raise HttpError(400, f"La sede {location.name} è chiusa: scegline un'altra")
    return location


def requested_location(ctx, location_id):
    """La sede in cui una richiesta scrive (facoltativa): 404 se non è del salone,
    403 se chi chiama non la vede, 400 se è chiusa, None se la richiesta non la dice."""
    if not location_id:
        return None
    location = open_location(ctx, location_id)
    require_location(ctx, location.id)
    return location


def writing_location(ctx, location_id, missing: str):
    """La sede di qualcosa di nuovo che senza sede finirebbe in tutte: una visita, un incasso.

    Con `location_id` è `requested_location`. Senza, per chi vede tutte le sedi
    resta None, come prima; per chi è limitato ad alcune sedi è la sua, se ne ha
    una sola aperta, altrimenti 400 con `missing`. Una visita senza sede compare
    in ogni agenda, e una vendita senza sede nella cassa di ogni sede: con una
    chiamata fatta a mano la receptionist di Nord prenotava un'operatrice di Sud
    (rilievo 18), o incassava nella cassa di tutte (04-12 della revisione del
    22/12/2026).
    """
    if location_id:
        return requested_location(ctx, location_id)
    mine = allowed_location_ids(ctx)
    if mine is None:
        return None
    from apps.core.models import Location  # lazy: common non dipende dalle app

    # una sede chiusa fra le sue non conta: lì non si scrive più
    places = list(Location.objects.filter(salon=ctx.salon, id__in=mine, closed_at__isnull=True)[:2])
    if len(places) == 1:
        return places[0]
    raise HttpError(400, missing)


def visible_or_404(ctx, obj, field: str = "location_id"):
    """`obj` se chi chiama ne vede la sede, altrimenti 404 come se non esistesse.

    È il gemello di `salon_get` per le sedi: la visita, la vendita o
    l'operatrice di una sede che non è tua non si legge e non si tocca, e la
    risposta non dice nemmeno che c'è.
    """
    if not can_see_location(ctx, getattr(obj, field)):
        raise Http404
    return obj


def location_scope(ctx, location_id=None):
    """Le sedi da mostrare a una vista con il filtro facoltativo `location_id`.

    - con `location_id`: quella sola (403 se non è fra le consentite);
    - senza, per chi è limitato: le sue sedi;
    - senza, per chi le vede tutte: None, cioè nessun filtro (com'era).
    """
    if location_id:
        require_location(ctx, location_id)
        return frozenset({location_id})
    return allowed_location_ids(ctx)


def location_reach(location_id):
    """Le sedi di un oggetto che ne ha al più una (un'operatrice): quella, o None = tutte.

    Un'operatrice senza sede gira su tutte: per le regole qui sotto vale come
    «tutte le sedi», non come «nessuna».
    """
    return frozenset({location_id}) if location_id else None


def within_my_locations(ctx, location_ids) -> bool:
    """Vero se chi chiama può toccare qualcosa che vede le sedi `location_ids` (vuoto o None = tutte).

    Chi vede tutte le sedi tocca tutto, come prima. Chi è limitato tocca solo
    ciò che sta per intero dentro le sue: un membro, un ruolo, un invito o
    un'operatrice che vede anche un'altra sede (o «tutte») cambia l'agenda, la
    cassa o gli accessi di sedi che non sono sue. È la regola di
    `accounts.team.set_member_locations` e del collegamento Treatwell, scritta
    una volta per membri, ruoli, inviti e operatrici.
    """
    mine = allowed_location_ids(ctx)
    if mine is None:
        return True
    return bool(location_ids) and set(location_ids) <= mine


def require_within_my_locations(ctx, location_ids, message: str = "Non hai accesso a questa sede") -> None:
    """403 con `message` se chi chiama è limitato e `location_ids` esce dalle sue sedi (vedi sopra)."""
    if not within_my_locations(ctx, location_ids):
        raise HttpError(403, message)


def location_q(location_ids, field: str = "location") -> Q:
    """Filtro «delle sedi indicate, o senza sede» su `field` (None = nessun filtro).

    La regola dell'agenda: visite e operatrici senza sede si vedono in ogni sede,
    altrimenti sparirebbero (prenotazioni importate, operatrici che girano).
    """
    if location_ids is None:
        return Q()
    return Q(**{f"{field}__in": list(location_ids)}) | Q(**{f"{field}__isnull": True})


# Nota: la mappa «quale permesso serve per vedere quale evento del feed live»
# vive in apps.core.livefeed (LIVE_FEED_SCOPES), accanto al codice che consegna gli
# eventi. Qui ne esisteva una seconda copia, mai chiamata da nessuno e già
# divergente dalla prima: due verità sullo stesso argomento, di cui una falsa.
