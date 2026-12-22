"""Sessione staff: quando vale, con quali permessi, che cosa ne riceve la dashboard.

Le stesse regole erano scritte a mano in quattro posti — l'autenticazione di
ogni richiesta (`common.auth.StaffAuth`), il rinnovo del refresh, lo stream
live (`core.views.stream_access`) e l'accesso con Yourang — e bastava
cambiarne uno per avere una sessione valida per l'API e non per lo stream, o
un payload di login diverso dall'altro. Qui ci sono una volta sola; ciascun
chiamante decide cosa rispondere quando la sessione non vale (None, un 401 con
il suo messaggio, lo stream che si chiude) e come legge i claim del token.
"""

from django.conf import settings
from django.db.models import Case, IntegerField, Q, Value, When

from .models import Membership


def find_membership(user_id, salon_id, *, related=("user", "salon", "role")) -> Membership | None:
    """Membership dell'utente nel salone, se l'utente è ancora attivo; None altrimenti.

    Una sessione vale finché la persona fa parte del salone e il suo account
    non è stato disattivato: tolta dal team o disattivata da /admin/, i suoi
    token smettono di valere alla richiesta successiva. `related` sono le
    relazioni lette insieme (lo stream non ha bisogno del salone).
    """
    return (
        Membership.objects.select_related(*related)
        .filter(
            user_id=user_id,
            salon_id=salon_id,
            user__is_active=True,
        )
        .first()
    )


def tv_matches(membership, claimed_tv) -> bool:
    """Vero se il token porta la versione della password attuale dell'utente.

    `User.set_password` incrementa `token_version`: un token emesso prima di un
    cambio password non vale più. Chi chiama legge il claim con il suo default
    (`payload.get("tv", 0)`): i token emessi prima dell'introduzione di "tv"
    valgono 0, come il default sull'utente, e restano validi finché la
    password non cambia.
    """
    return claimed_tv == (membership.user.token_version or 0)


def membership_scopes(membership) -> list:
    """Permessi della membership: quelli del suo ruolo, nessuno senza ruolo.

    La lista del ruolo così com'è: chi la usa ne fa un insieme (StaffContext)
    o la ordina (payload di sessione, stream), e non la modifica.
    """
    return (membership.role.scopes or []) if membership.role else []


SUPPORT_ROLE = "Supporto Yourang"


def is_support_role(role) -> bool:
    """Il ruolo di sistema del supporto: lo dà solo «Accedi con Yourang» (integrations.login)."""
    return role is not None and role.is_system and role.name == SUPPORT_ROLE


def is_support_email(email: str) -> bool:
    """Un dominio della lista (yourang.ai) o un indirizzo intero (nome@gmail.com)."""
    email = email.lower()
    allowed = settings.YOURANG_SUPPORT_EMAIL_DOMAINS
    return email in allowed or email.rpartition("@")[2] in allowed


def acts_as_owner(membership) -> bool:
    """Titolare, oppure supporto Yourang: TUTTI i permessi, anche quelli del titolare.

    Il ruolo «Supporto Yourang» dava tutti gli scope ma non le funzioni del
    titolare (impostazioni del salone, sedi, caparre, brand, bonus, Stripe,
    Yourang, cessione…): il collega entrato dopo il cliente si fermava a
    «Funzione riservata al titolare». Serve il ruolo di sistema E un'email dei
    domini del supporto: il salone che assegna quel ruolo a una dipendente non
    la fa titolare. E l'email dev'essere dimostrata (`User.email_proven`): un
    invito crea un account con l'indirizzo che si scrive, e un
    «inventato@» del dominio del supporto non è un collega di Yourang (04-02
    della revisione del 22/12/2026).
    """
    if membership.is_owner:
        return True
    return (
        is_support_role(membership.role)
        and membership.user.email_proven
        and is_support_email(membership.user.email)
    )


def membership_location_ids(membership) -> frozenset | None:
    """Le sedi di cui la membership vede i dati operativi; None = tutte.

    Il titolare (e il supporto Yourang) le vede sempre tutte, qualunque cosa
    ci sia scritto: una sede scelta per sbaglio non deve chiudere fuori chi
    risponde del salone. Per gli altri, nessuna sede assegnata vuol dire
    tutte: è lo stato di ogni membro che c'era prima delle sedi per membro, e
    deve continuare a vedere quello che vedeva.
    """
    if membership is None or acts_as_owner(membership):
        return None
    ids = frozenset(membership.locations.values_list("id", flat=True))
    return ids or None


def _enterable(qs, current_salon_id=None):
    """Le membership che aprono un salone: titolare o con un ruolo.

    Il supporto Yourang ha il suo ruolo, quindi c'è. Una membership SENZA ruolo
    non apre niente: la collaboratrice che ha lasciato il salone A, e a cui la
    titolare di A ha messo «Nessun ruolo», col selettore rientrava in A e
    leggeva clienti, magazzino e gift card (il login la portava sempre nel suo
    salone B, quindi prima A le era irraggiungibile). Il salone in cui la
    sessione è già resta nell'elenco, per sapere dove si è.
    """
    q = Q(is_owner=True) | Q(role__isnull=False)
    if current_salon_id is not None:
        q |= Q(salon_id=current_salon_id)
    return qs.filter(q)


def can_enter(membership) -> bool:
    """Vero se la membership apre il salone (vedi `_enterable`): titolare o con un ruolo.

    Vale per il selettore e per ogni richiesta: chi entrava con «Accedi con
    Yourang» in un salone già collegato ne diventava membro senza ruolo e senza
    permessi, ma leggeva quello che è aperto a tutto lo staff, clienti e
    telefoni compresi (04-14 della revisione del 22/12/2026). La sessione c'è,
    perché dica chi è e che cosa gli manca: vedi `common.auth.session_auth`.
    """
    return membership.is_owner or membership.role_id is not None


def salons_count(user, current_salon_id=None) -> int:
    """In quanti saloni entra l'utente: con più di uno la dashboard mostra il selettore."""
    return _enterable(Membership.objects.filter(user=user), current_salon_id).count()


def user_out(user) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.get_full_name() or user.email,
    }


def session_payload(membership, tokens: dict | None = None) -> dict:
    """Chi è entrato e dove: la risposta di login, rinnovo, /me e accesso con Yourang.

    Con `tokens` (access e refresh appena coniati) diventa la risposta di un
    accesso; senza, è quella di /me.
    """
    salon = membership.salon
    location_ids = membership_location_ids(membership)
    out = {
        "user": user_out(membership.user),
        "salon": {"id": salon.id, "name": salon.name, "slug": salon.slug},
        "scopes": sorted(membership_scopes(membership)),
        "is_owner": acts_as_owner(membership),
        # null = tutte le sedi: la dashboard limita il selettore della sede
        # solo quando c'è una lista (il server filtra comunque da sé).
        "location_ids": sorted(location_ids) if location_ids is not None else None,
        "salons_count": salons_count(membership.user, membership.salon_id),
        # La dashboard dice che manca il ruolo invece di aprirsi vuota, con un
        # errore per ogni chiamata.
        "needs_role": not can_enter(membership),
    }
    if tokens:
        out.update(tokens)
    return out


def _membership_order(qs):
    """Titolare prima, poi dove ha un ruolo, poi la più vecchia (vedi `first_membership`)."""
    return qs.annotate(
        senza_ruolo=Case(
            When(role__isnull=True, then=Value(1)), default=Value(0), output_field=IntegerField()
        )
    ).order_by("-is_owner", "senza_ruolo", "id")


def user_salons(user, current_salon_id=None) -> list[dict]:
    """I saloni in cui l'utente entra, per il selettore della dashboard: dove è
    titolare o ha un ruolo, più quello della sessione (vedi `_enterable`).

    Nello stesso ordine della scelta al login (`first_membership`): il primo
    della lista è quello in cui si entra facendo login.
    """
    memberships = _membership_order(
        _enterable(
            Membership.objects.select_related("user", "salon", "role").filter(
                user=user, user__is_active=True
            ),
            current_salon_id,
        )
    )
    return [
        {
            "id": m.salon_id,
            "name": m.salon.name,
            "slug": m.salon.slug,
            "is_owner": acts_as_owner(m),
            "role": m.role.name if m.role else None,
            "current": m.salon_id == current_salon_id,
        }
        for m in memberships
    ]


def first_membership(user) -> Membership | None:
    """Il salone in cui entra chi fa login (un salone per sessione; si cambia col selettore).

    Con più membership prendeva la più vecchia e basta: la ex collaboratrice
    che apre il suo salone con la stessa email (create_salon) entrava sempre
    in quello di prima, dove magari non ha più nemmeno un ruolo, e il suo non
    lo raggiungeva mai (08-08). Ora l'ordine è: dove è titolare, poi dove ha
    un ruolo (una membership senza ruolo non apre nulla), poi la più vecchia.
    A parità di dati la scelta è sempre la stessa; per il titolare di due
    saloni resta il primo, come prima: agli altri si passa dal selettore della
    dashboard (`user_salons`, POST /staff/switch-salon).
    """
    return _membership_order(
        Membership.objects.select_related("user", "salon", "role").filter(user=user)
    ).first()
