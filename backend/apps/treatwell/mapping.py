"""Cosa corrisponde a cosa fra Treatwell e il portale: operatrici, servizi, clienti, sede.

Si appoggia a `ExternalRef` (sorgente «treatwell»), la stessa tabella degli
import da altri gestionali. In più serve il verso opposto: dato un servizio
del portale, il suo id su Treatwell, per scriverlo là. Il salone di Treatwell
corrisponde a una sede del portale (`TreatwellConnection.location`).
"""

from django.contrib.contenttypes.models import ContentType

from apps.catalog.models import Service
from apps.clients.models import Client
from apps.core import external_refs
from apps.core.models import ExternalRef
from apps.core.services import default_location
from apps.staff.models import Operator

from .models import SOURCE

STAFF = "operatrice"
SERVICE = "servizio"
CUSTOMER = "cliente"

_MODELS = {STAFF: Operator, SERVICE: Service, CUSTOMER: Client}


def local_for(salon, kind: str, treatwell_id):
    """Il record del portale collegato a un id di Treatwell, o None."""
    if treatwell_id in (None, ""):
        return None
    return external_refs.resolve(salon, SOURCE, kind, treatwell_id, _MODELS[kind])


def treatwell_id_for(obj, kind: str) -> int | None:
    """L'id di Treatwell di un record del portale, o None se non è abbinato.

    Se più id puntano allo stesso record (due servizi di Treatwell abbinati a
    uno solo del portale) vale il primo abbinato: è quello che si usa per
    scrivere su Treatwell.
    """
    value = (
        ExternalRef.objects.filter(
            salon_id=obj.salon_id,
            source=SOURCE,
            kind=kind,
            content_type=ContentType.objects.get_for_model(type(obj)),
            object_id=obj.pk,
        )
        .order_by("id")
        .values_list("external_id", flat=True)
        .first()
    )
    return int(value) if value and value.isdigit() else None


def link(salon, kind: str, treatwell_id, obj) -> None:
    external_refs.link(salon, SOURCE, kind, treatwell_id, obj)


def unlink(salon, kind: str, treatwell_id) -> None:
    ExternalRef.objects.filter(
        salon=salon, source=SOURCE, kind=kind, external_id=str(treatwell_id)
    ).delete()


def current(salon, kind: str) -> dict[int, int]:
    """{id Treatwell: id del portale} di un tipo."""
    return {
        int(k): v for k, v in external_refs.ids_for(salon, SOURCE, kind).items() if str(k).isdigit()
    }


def location_for(conn):
    """La sede in cui arrivano le prenotazioni prese su Treatwell.

    Quella del collegamento; senza, la principale, come prima che si potesse
    scegliere.
    """
    return conn.location or default_location(conn.salon)


def serves(conn, appointment) -> bool:
    """La visita è della sede collegata a Treatwell, e quindi si prenota anche là.

    Senza sede scelta vale per tutte, come prima: il salone già collegato non
    deve accorgersi di niente finché non sceglie. Con la sede principale
    valgono anche le visite senza sede (in agenda sono della principale).
    """
    if conn.location_id is None:
        return True
    if appointment.location_id is not None:
        return appointment.location_id == conn.location_id
    main = default_location(conn.salon)
    return main is not None and main.id == conn.location_id


def _fold(text: str) -> str:
    from apps.clients.search import strip_accents  # lazy

    return " ".join(strip_accents(text or "").casefold().split())


def auto_match(salon, catalog: dict) -> dict:
    """Abbina per nome le operatrici e i servizi di Treatwell non ancora abbinati.

    Solo abbinamenti senza dubbi: un nome che corrisponde a due record del
    portale resta da scegliere a mano in dashboard. Ritorna i conteggi.
    """
    found = {"staff": 0, "services": 0}
    mapped = current(salon, STAFF)
    by_name: dict[str, list[Operator]] = {}
    for op in Operator.objects.filter(salon=salon):
        for key in {_fold(op.full_name), _fold(op.first_name)}:
            if key:
                by_name.setdefault(key, []).append(op)
    for staff in catalog.get("staff") or []:
        if staff.get("id") in mapped:
            continue
        candidates = by_name.get(_fold(staff.get("name"))) or by_name.get(_fold(staff.get("first_name")))
        if candidates and len({op.id for op in candidates}) == 1:
            link(salon, STAFF, staff["id"], candidates[0])
            found["staff"] += 1

    mapped = current(salon, SERVICE)
    services: dict[str, list[Service]] = {}
    for svc in Service.objects.filter(salon=salon, archived_at__isnull=True):
        services.setdefault(_fold(svc.name_it), []).append(svc)
    for svc in catalog.get("services") or []:
        if svc.get("id") in mapped:
            continue
        candidates = services.get(_fold(svc.get("name")))
        if candidates and len(candidates) == 1:
            link(salon, SERVICE, svc["id"], candidates[0])
            found["services"] += 1
    return found
