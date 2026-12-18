import datetime as dt

from ninja import Schema


class OpsCountOut(Schema):
    pending: int = 0
    blocked: int = 0
    failed: int = 0


class TreatwellConnectionOut(Schema):
    """Un collegamento del salone con Treatwell: uno per sede collegata."""

    id: int
    # Il primo collegamento del salone, quello di prima delle sedi.
    primary: bool
    location_id: int | None = None
    paired: bool
    online: bool
    treatwell_logged_in: bool = False
    writes_enabled: bool = False
    last_error: str = ""
    ops: OpsCountOut | None = None


class StatusOut(Schema):
    """Stato del collegamento con Treatwell Pro del salone.

    I campi descrivono il collegamento chiesto con `?connection_id=` (senza: il
    primo del salone, quello di sempre); `connections` li elenca tutti, uno per
    sede collegata, fra quelli delle sedi di chi chiama.
    """

    paired: bool
    online: bool
    pairing_active: bool = False
    treatwell_logged_in: bool = False
    treatwell_user: str = ""
    venue_id: int | None = None
    plugin_version: str = ""
    paired_at: dt.datetime | None = None
    last_seen_at: dt.datetime | None = None
    last_change_at: dt.datetime | None = None
    imported_at: dt.datetime | None = None
    writes_enabled: bool = False
    # Sede del salone collegata a Treatwell; null = non scelta (come prima:
    # arrivi nella principale, verso Treatwell le visite di tutte le sedi).
    location_id: int | None = None
    last_error: str = ""
    ops: OpsCountOut | None = None
    catalog_received: bool = False
    connection_id: int | None = None
    primary: bool = True
    connections: list[TreatwellConnectionOut] = []


class PairingCodeOut(Schema):
    """Codice di 6 cifre da dare al plugin (vale 10 minuti, una volta sola)."""

    code: str
    expires_at: dt.datetime


class PairIn(Schema):
    code: str


class PairOut(Schema):
    """Chiave del plugin (mostrata una volta sola) e dove collegarsi."""

    key: str
    salon_id: int
    salon_name: str
    ws_url: str


class SettingsIn(Schema):
    writes_enabled: bool


# Non `LocationIn`: django-ninja chiama i componenti OpenAPI con il nome della
# classe e le sedi (`core`) hanno il loro `LocationIn`; in /api/docs ne restava
# uno solo e POST/PUT /api/core/locations risultavano accettare il solo
# `location_id` (rilievo #43). Il JSON non cambia.
class TreatwellLocationIn(Schema):
    """La sede che corrisponde al salone su Treatwell; null = nessuna scelta (come prima)."""

    location_id: int | None = None


class TreatwellConnectionIn(Schema):
    """La sede da collegare a un altro salone su Treatwell (un'altra venue)."""

    location_id: int


class RequestIn(Schema):
    """Cosa chiedere al plugin: «import» (operatrici, servizi e rubrica), «catalog», «resync»."""

    what: str


class StaffMapRow(Schema):
    treatwell_id: int
    name: str = ""
    operator_id: int | None = None


class ServiceMapRow(Schema):
    treatwell_id: int
    name: str = ""
    category: str = ""
    service_id: int | None = None


class NamedOut(Schema):
    id: int
    name: str


class MappingOut(Schema):
    staff: list[StaffMapRow]
    services: list[ServiceMapRow]
    operators: list[NamedOut]
    local_services: list[NamedOut]


class MappingIn(Schema):
    staff: list[StaffMapRow] = []
    services: list[ServiceMapRow] = []


class OpOut(Schema):
    id: int
    kind: str
    status: str
    appointment_id: int | None = None
    client_name: str = ""
    start: dt.datetime | None = None
    error: str = ""
    conflict: str = ""
    created_at: dt.datetime
    done_at: dt.datetime | None = None
