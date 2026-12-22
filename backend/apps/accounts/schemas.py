from datetime import datetime
from typing import Optional
from uuid import UUID

from ninja import Schema
from pydantic import Field

from common.schemas import OptionalEmail


# ---- Staff auth --------------------------------------------------------------


class StaffLoginIn(Schema):
    email: str
    password: str


class PasswordChangeIn(Schema):
    current_password: str
    new_password: str


class RefreshIn(Schema):
    refresh: str


class UserBriefOut(Schema):
    id: int
    email: str
    name: str


class SalonBriefOut(Schema):
    id: int
    name: str
    slug: str


class MeOut(Schema):
    user: UserBriefOut
    salon: SalonBriefOut
    scopes: list[str]
    is_owner: bool
    location_ids: Optional[list[int]] = Field(
        None,
        description="Sedi di cui si vedono i dati operativi (agenda, cassa, staff, analisi); "
        "null = tutte le sedi (il titolare, e chi non ha sedi assegnate)",
    )
    salons_count: int = Field(
        1, description="In quanti saloni entra l'utente: con più di uno si cambia salone "
        "con POST /staff/switch-salon"
    )
    needs_role: bool = Field(
        False, description="Vero se l'utente non è titolare e in questo salone non ha un ruolo: "
        "finché chi gestisce il team non gliene dà uno, tutto quello che non riguarda la sua "
        "sessione risponde 403"
    )


class StaffAuthOut(MeOut):
    access: str
    refresh: str


# ---- Ruoli e membri ----------------------------------------------------------


class RoleIn(Schema):
    name: str = Field(max_length=80)
    scopes: list[str] = []


class RoleOut(Schema):
    id: int
    name: str
    scopes: list[str]
    is_system: bool


class OperatorBriefOut(Schema):
    """La scheda Staff collegata a un accesso (o da collegare con un invito)."""

    id: int
    name: str


class MemberOut(Schema):
    id: int  # id della membership
    user: UserBriefOut
    role: Optional[RoleOut] = None
    is_owner: bool
    # la sua scheda Staff, se è collegata (Operator.user)
    operator: Optional[OperatorBriefOut] = None
    location_ids: list[int] = Field(
        [], description="Sedi assegnate al membro; vuota = tutte le sedi (il titolare le vede sempre tutte)"
    )


class MemberRoleIn(Schema):
    role_id: Optional[int] = None  # None = rimuove il ruolo


class MemberLocationsIn(Schema):
    """Le sedi del membro: lista vuota = tutte le sedi (com'è per chi non ne ha mai avute)."""

    location_ids: list[int] = []


class SalonChoiceOut(Schema):
    """Un salone in cui l'utente entra, per il selettore della dashboard."""

    id: int
    name: str
    slug: str
    is_owner: bool
    role: Optional[str] = Field(None, description="Nome del ruolo; null per il titolare senza ruolo")
    current: bool = Field(False, description="È il salone della sessione da cui si chiede")


class SwitchSalonIn(Schema):
    salon_id: int
    # Il refresh della sessione da cui si parte: se c'è, si chiude (come nel
    # rinnovo), così il cambio non lascia un secondo accesso vivo per 30 giorni.
    refresh: Optional[str] = None


# ---- Inviti ------------------------------------------------------------------


class InvitationIn(Schema):
    email: str = Field(max_length=254)
    role_id: int
    # la scheda Staff da collegare a chi accetta (facoltativa)
    operator_id: Optional[int] = None
    location_ids: Optional[list[int]] = Field(
        None,
        description="Le sedi che vedrà chi accetta; assente o vuota = tutte (com'era). Chi è "
        "limitato ad alcune sedi deve indicarne almeno una, fra le sue.",
    )


class InvitationOut(Schema):
    id: int
    email: str
    role: RoleOut
    operator: Optional[OperatorBriefOut] = None
    location_ids: list[int] = Field([], description="Le sedi che vedrà chi accetta; vuota = tutte")
    # None per chi non potrebbe concedere il ruolo dell'invito (e per gli inviti
    # non più accettabili): il codice È l'account, vedi `list_invitations`.
    token: Optional[UUID] = None
    # La pagina dove si accetta (/invito/<codice>), con la stessa regola del codice.
    link: Optional[str] = None
    status: str
    expires_at: datetime
    created_at: datetime
    sent_at: Optional[datetime] = Field(None, description="Quando è partita l'ultima mail")
    send_error: str = Field("", description="Perché l'ultima mail non è partita")
    # Il server può mandare mail? Senza, il link lo manda il titolare.
    can_email: bool = False
    # Solo nella risposta di creazione e reinvio: la mail è partita adesso?
    email_sent: Optional[bool] = None


class InvitationAcceptIn(Schema):
    """Account nuovo: nome, cognome e password scelti qui. Account già
    esistente con l'email dell'invito: la sua password (nome e cognome si
    ignorano)."""

    token: str
    password: str
    first_name: str = Field("", max_length=150)
    last_name: str = Field("", max_length=150)


class InvitationTokenIn(Schema):
    token: str


class InvitationPreviewOut(Schema):
    """La pagina dell'invito, prima di accettare."""

    email: str
    salon_name: str
    role_name: str
    invited_by: str = ""
    status: str
    expires_at: datetime
    # c'è già un account con questa email (allora si accetta con la sua password)
    has_account: bool
    # …e ha una password (chi entra con Yourang no: accetta con la sessione)
    has_password: bool
    location_names: list[str] = Field(
        default_factory=list,
        description=(
            "I nomi delle sedi a cui dà accesso l'invito (solo i nomi); vuoto se vale per "
            "tutte le sedi o il salone ne ha una sola"
        ),
    )


# ---- Cliente (web app) -------------------------------------------------------


class ClientRegisterIn(Schema):
    salon_slug: str
    # Come le colonne della scheda: oltre, l'iscrizione rispondeva «errore del
    # server» (04-13 della revisione del 22/12/2026).
    first_name: str = Field(max_length=80)
    last_name: str = Field(max_length=80)
    phone: str = Field(max_length=32)
    email: OptionalEmail = ""
    lang: str = "it"


class OTPRequestIn(Schema):
    salon_slug: str
    phone: str


class OTPVerifyIn(Schema):
    salon_slug: str
    phone: str
    code: str


class ClientBriefOut(Schema):
    id: int
    first_name: str
    last_name: str
    lang: str


class ClientAuthOut(Schema):
    access: str
    client: ClientBriefOut


class ClientMeOut(Schema):
    id: int
    first_name: str
    last_name: str
    phone: str
    email: str
    lang: str
    whatsapp_reminders: bool
    # Lo si cambia con POST /api/marketing/client/marketing-consent {accepted}.
    marketing_consent: bool = False


class ClientMeIn(Schema):
    lang: Optional[str] = None
    email: Optional[OptionalEmail] = None
    whatsapp_reminders: Optional[bool] = None
