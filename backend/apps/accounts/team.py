"""Team e ruoli: chi può concedere quali permessi, e come si presentano membri, ruoli e inviti.

Le regole di concessione stavano in mezzo agli endpoint di accounts/api.py:
qui sono tutte insieme, perché valgono allo stesso modo per i ruoli, per i
membri e per gli inviti (un invito è un account con un ruolo). Il titolare ne
è esente: i permessi sono suoi per definizione.
"""

from django.conf import settings
from django.db import transaction
from ninja.errors import HttpError

from common.permissions import (
    SCOPES,
    allowed_location_ids,
    require_within_my_locations,
    within_my_locations,
)

from .sessions import SUPPORT_ROLE, is_support_role, membership_location_ids, user_out


def role_out(role) -> dict | None:
    if role is None:
        return None
    return {
        "id": role.id,
        "name": role.name,
        "scopes": role.scopes or [],
        "is_system": role.is_system,
    }


def operator_brief(operator) -> dict | None:
    if operator is None:
        return None
    return {"id": operator.id, "name": f"{operator.first_name} {operator.last_name}".strip()}


def member_out(membership, operator=None) -> dict:
    """`operator` = la sua scheda Staff, se collegata (Operator.user)."""
    return {
        "id": membership.id,
        "user": user_out(membership.user),
        "role": role_out(membership.role),
        "is_owner": membership.is_owner,
        "operator": operator_brief(operator),
        # Le sedi scritte sul membro (vuota = tutte). Si legge con
        # `prefetch_related("locations")` nell'elenco.
        "location_ids": sorted(location.id for location in membership.locations.all()),
    }


def invitation_out(invitation, *, with_token: bool, email_sent: bool | None = None) -> dict:
    from .invitations import invite_link  # gli inviti usano queste regole

    return {
        "id": invitation.id,
        "email": invitation.email,
        "role": role_out(invitation.role),
        "operator": operator_brief(invitation.operator),
        "location_ids": sorted(invitation_location_ids(invitation) or []),
        "token": invitation.token if with_token else None,
        # il link è il codice: stessa regola
        "link": invite_link(invitation) if with_token else None,
        "status": invitation.status,
        "expires_at": invitation.expires_at,
        "created_at": invitation.created_at,
        "sent_at": invitation.sent_at,
        "send_error": invitation.send_error,
        "can_email": settings.EMAIL_ENABLED,
        "email_sent": email_sent,
    }


def validate_scopes(scopes: list[str]) -> None:
    for scope in scopes:
        if scope not in SCOPES:
            raise HttpError(400, f"Scope non valido: {scope}")


def require_grantable(ctx, scopes) -> None:
    """Nessuno regala permessi che non ha.

    Lo scope `team` serve a gestire il personale, non a diventare titolari: chi
    l'aveva poteva creare un ruolo con tutti e nove i permessi e assegnarselo,
    ottenendo al primo rinnovo incassi, listino, magazzino e analisi che il
    titolare gli aveva negato. Il titolare resta esente: i permessi sono suoi
    per definizione.
    """
    if ctx.is_owner:
        return
    missing = sorted(s for s in (scopes or []) if s not in ctx.scopes)
    if missing:
        raise HttpError(
            403,
            "Non puoi assegnare permessi che non hai: " + ", ".join(missing),
        )


def require_assignable(role) -> None:
    """Il ruolo «Supporto Yourang» non si assegna a mano, nemmeno dal titolare.

    Con un'email dei domini del supporto vale le funzioni del titolare
    (`sessions.acts_as_owner`): lo dà solo l'accesso con un'identità Yourang
    verificata. Assegnato da qui, una responsabile con tutti i permessi si
    invitava con un indirizzo inventato del dominio e si ritrovava titolare
    (04-02 della revisione del 22/12/2026).
    """
    if is_support_role(role):
        raise HttpError(400, f"Il ruolo «{SUPPORT_ROLE}» non si assegna a mano: arriva con «Accedi con Yourang»")


def require_free_role_name(name: str) -> None:
    """«Supporto Yourang» è riservato: al primo accesso del supporto il ruolo con
    quel nome riceve tutti i permessi, e con lui chi ce l'aveva già."""
    if name.strip().lower() == SUPPORT_ROLE.lower():
        raise HttpError(400, "Questo nome è riservato: scegline un altro")


def require_can_touch_role(ctx, role) -> None:
    """Un ruolo si modifica o si elimina solo se non è più potente di chi lo tocca.

    Senza questo, chi ha il solo `team` poteva riscrivere il ruolo del collega
    responsabile magazzino: non gli dava permessi nuovi, ma gli lasciava
    togliere a chiunque quelli che aveva.
    """
    require_grantable(ctx, role.scopes or [])


def can_grant(ctx, role) -> bool:
    """Vero se chi chiama potrebbe assegnare `role` (stessa regola di `require_grantable`)."""
    return ctx.is_owner or all(s in ctx.scopes for s in (role.scopes or []))


# ---- Profili sede: chi è limitato tocca solo ciò che sta nelle sue sedi -----------
#
# Una manager limitata a Nord, con «team», poteva dare il proprio ruolo alla
# receptionist che vede tutte le sedi (che così leggeva la cassa di Sud),
# togliere il ruolo o rimuovere dal team la receptionist di Sud, e riscrivere un
# ruolo usato solo a Sud: lo stesso aggiramento chiuso per le sedi del membro.
# La regola è una sola (`common.permissions.within_my_locations`); qui si dice
# quali sedi «vede» un membro, un ruolo e un invito.

OTHER_LOCATIONS_MEMBER = "Questa persona vede anche sedi a cui non hai accesso: può gestirla il titolare"
OTHER_LOCATIONS_ROLE = "Questo ruolo è usato anche in sedi a cui non hai accesso: può modificarlo il titolare"
OTHER_LOCATIONS_INVITATION = "Questo invito apre anche sedi a cui non hai accesso: può gestirlo il titolare"


def invitation_location_ids(invitation) -> frozenset | None:
    """Le sedi che vedrà chi accetta l'invito; None = tutte.

    Da `locations.all()`: l'elenco degli inviti le legge con `prefetch_related`.
    """
    ids = frozenset(location.id for location in invitation.locations.all())
    return ids or None


def _require_an_open_location(locations) -> None:
    """400 se le sedi scelte sono tutte chiuse: chi le ha non potrebbe lavorare da nessuna parte.

    Una chiusa insieme a quelle aperte si accetta: è la sede di prima di chi
    aveva Nord e Mare, e ne vede ancora lo storico.
    """
    if locations and all(location.closed_at is not None for location in locations):
        raise HttpError(400, "Scegli almeno una sede aperta")


def invitation_locations(ctx, location_ids) -> list:
    """Le sedi da scrivere su un invito nuovo (lista vuota = tutte), con le regole di
    `set_member_locations`: sedi del salone (400), e chi è limitato ad alcune sedi
    invita solo dentro le sue e con almeno una (403). Così anche una manager di
    sede invita la sua receptionist, e chi entra non vede le altre sedi.
    """
    from apps.core.models import Location  # lazy: core non dipende dagli account

    wanted = set(location_ids or [])
    found = list(Location.objects.filter(salon=ctx.salon, id__in=wanted).order_by("id"))
    if len(found) != len(wanted):
        raise HttpError(400, "Sede non valida")
    _require_an_open_location(found)
    require_within_my_locations(ctx, wanted, "Scegli le sedi dell'invito fra quelle a cui hai accesso tu")
    return found


def require_member_within(ctx, membership) -> None:
    """403 se chi chiama è limitato e il membro vede anche altre sedi (o tutte, o è titolare)."""
    require_within_my_locations(ctx, membership_location_ids(membership), OTHER_LOCATIONS_MEMBER)


def within_invitation(ctx, invitation) -> bool:
    """Vero se chi chiama può gestire l'invito per le sedi (vedi `require_invitation_within`)."""
    return within_my_locations(ctx, invitation_location_ids(invitation))


def require_invitation_within(ctx, invitation) -> None:
    """403 se chi chiama è limitato e l'invito apre anche altre sedi (o tutte)."""
    require_within_my_locations(ctx, invitation_location_ids(invitation), OTHER_LOCATIONS_INVITATION)


def require_role_within(ctx, role) -> None:
    """403 se chi chiama è limitato e il ruolo lo usa chi vede altre sedi.

    Cambiare i permessi di un ruolo li cambia a tutti quelli che ce l'hanno,
    compresi gli inviti ancora aperti.
    """
    from .models import Invitation, Membership

    if allowed_location_ids(ctx) is None:
        return
    for membership in Membership.objects.filter(role=role).select_related("user", "role"):
        require_within_my_locations(ctx, membership_location_ids(membership), OTHER_LOCATIONS_ROLE)
    for invitation in Invitation.objects.filter(role=role, status=Invitation.Status.PENDING):
        require_within_my_locations(ctx, invitation_location_ids(invitation), OTHER_LOCATIONS_ROLE)


def set_member_locations(ctx, membership, location_ids) -> list:
    """Assegna le sedi del membro (lista vuota = tutte). Restituisce le sedi scelte.

    Vale la regola dei ruoli: nessuno allarga a sé o agli altri quello che non
    ha. Chi è limitato ad alcune sedi non può togliersi il limite da solo, non
    può dare «tutte le sedi» (sarebbe più di quanto ha lui) né sedi che non
    vede, e non tocca la collega che ne ha di più. Il titolare vede sempre
    tutto: scrivergli delle sedi non lo limiterebbe e confonderebbe chi legge.
    """
    from apps.core.models import Location  # lazy: core non dipende dagli account

    if membership.is_owner:
        raise HttpError(400, "Il titolare vede sempre tutte le sedi")
    wanted = set(location_ids or [])
    found = list(Location.objects.filter(salon=ctx.salon, id__in=wanted).order_by("id"))
    if len(found) != len(wanted):
        raise HttpError(400, "Sede non valida")
    _require_an_open_location(found)
    if not ctx.is_owner:
        if membership.user_id == ctx.user.id:
            raise HttpError(403, "Non puoi modificare le tue sedi")
        if membership.role is not None:
            require_can_touch_role(ctx, membership.role)
        require_member_within(ctx, membership)
        require_within_my_locations(ctx, wanted, "Puoi assegnare solo le sedi a cui hai accesso tu")
    membership.locations.set(found)
    return found


def members_only_in(location, together=()) -> list[str]:
    """Le email dei membri, e degli inviti in attesa, che hanno SOLO questa sede.

    Eliminandola resterebbero senza sedi, cioè con tutte: la receptionist
    limitata a una sede si ritroverebbe a vedere le altre senza che nessuno
    l'abbia deciso. Lo stesso per chi accetta dopo un invito per quella sede.

    `together`: gli id delle sedi eliminate insieme a questa (l'azione
    «elimina» sull'elenco dell'admin). Contano come già andate, e così le sedi
    chiuse: chi ha Nord e Sud, eliminate insieme, resterebbe senza sedi anche se
    nessuna delle due era la sua unica, e chi ha Nord e Mare, già chiusa, non
    potrebbe più lavorare da nessuna parte.
    """
    from django.db.models import Count, F, Q

    from .models import Invitation, Membership

    gone = Q(locations__in={location.id, *together}) | Q(locations__closed_at__isnull=False)
    # Tutte le sue sedi (`n`) sono fra quelle che se ne vanno (`n_gone`): con
    # la sola sede eliminata è «ha solo questa», come prima. Sottoquery e non
    # `locations=location`: il filtro sulla stessa relazione restringerebbe
    # anche il conteggio, che verrebbe sempre 1.
    counts = {"n": Count("locations"), "n_gone": Count("locations", filter=gone)}
    with_location = Membership.locations.through.objects.filter(location_id=location.id)
    members = list(
        Membership.objects.filter(
            salon_id=location.salon_id,
            is_owner=False,
            id__in=with_location.values("membership_id"),
        )
        .annotate(**counts)
        .filter(n=F("n_gone"))
        .order_by("id")
        .values_list("user__email", flat=True)
    )
    invited = Invitation.locations.through.objects.filter(location_id=location.id)
    invitations = (
        Invitation.objects.filter(
            salon_id=location.salon_id,
            # anche gli scaduti: si rimandano, e tornano validi con le sedi di allora
            status__in=[Invitation.Status.PENDING, Invitation.Status.EXPIRED],
            id__in=invited.values("invitation_id"),
        )
        .annotate(**counts)
        .filter(n=F("n_gone"))
        .order_by("id")
        .values_list("email", flat=True)
    )
    return members + [f"{email} (invito)" for email in invitations]


class NotOwner(Exception):
    """Chi doveva cedere la titolarità non è (più) il titolare."""


@transaction.atomic
def make_owner(target, *, from_membership=None) -> None:
    """Rende `target` l'unico titolare del suo salone.

    La usano la cessione dalla dashboard e «Accedi con Yourang» (il titolare
    dell'org Yourang diventa titolare del salone). I titolari attuali vengono
    letti sotto lock: due passaggi simultanei non lasciano due titolari. Chi
    smette di esserlo resta nel team; se non aveva un ruolo riceve «Manager»,
    così non si ritrova chiuso fuori. Con `from_membership` si cede solo se
    quella membership è ancora titolare (altrimenti NotOwner).
    """
    from .models import Membership, Role

    owners = list(
        Membership.objects.select_for_update().filter(salon_id=target.salon_id, is_owner=True)
    )
    if from_membership is not None and from_membership.pk not in {m.pk for m in owners}:
        raise NotOwner
    manager = None
    for m in owners:
        if m.pk == target.pk:
            continue
        m.is_owner = False
        if m.role_id is None:
            manager = manager or Role.objects.filter(
                salon_id=target.salon_id, name="Manager", is_system=True
            ).first()
            m.role = manager
        m.save(update_fields=["is_owner", "role"])
    if not target.is_owner:
        target.is_owner = True
        target.save(update_fields=["is_owner"])
