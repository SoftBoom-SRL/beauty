"""Cosa corrisponde a cosa fra Treatwell e il portale: operatrici, servizi, clienti, sede.

Si appoggia a `ExternalRef` (sorgente «treatwell»), la stessa tabella degli
import da altri gestionali. In più serve il verso opposto: dato un servizio
del portale, il suo id su Treatwell, per scriverlo là. Il salone di Treatwell
corrisponde a una sede del portale (`TreatwellConnection.location`).

Ogni collegamento ha i suoi abbinamenti, nella sorgente `conn.ref_source`
(`source=`): «treatwell» per il primo, quello di sempre (il valore di default
di ogni funzione qui), un codice suo per ogni sede collegata dopo. Su Treatwell
operatrici, servizi e clienti hanno id per venue: con una sorgente sola, verso
Monza partiva l'id che l'operatrice ha a Milano.
"""

from django.contrib.contenttypes.models import ContentType
from django.db.models import Q

from apps.catalog.models import Service, ServiceCategory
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

PLACEHOLDER_SERVICE_NAME = "Prenotazione da gestionale esterno"


def placeholder_service(salon) -> Service:
    """Servizio segnaposto per gli appuntamenti di Treatwell con un servizio non abbinato.

    Spento come il segnaposto di Yourang: non deve finire nel listino né
    essere prenotabile dall'app. Idoneo per ogni operatrice (vedi signals.py).
    """
    svc = Service.objects.filter(salon=salon, name_it=PLACEHOLDER_SERVICE_NAME).first()
    if svc is None:
        cat = (
            ServiceCategory.objects.filter(salon=salon).order_by("order", "id").first()
            or ServiceCategory.objects.create(salon=salon, name_it="Gestionale esterno")
        )
        svc = Service.objects.create(
            salon=salon, category=cat, name_it=PLACEHOLDER_SERVICE_NAME, duration_min=60, price=0, active=False
        )
    missing = list(Operator.objects.filter(salon=salon).exclude(services=svc).only("id"))
    if missing:
        svc.operators.add(*missing)
    return svc


def name_there(conn, kind: str, treatwell_id) -> str:
    """Il nome di un'operatrice o di un servizio su Treatwell, dall'ultimo elenco ricevuto."""
    rows = (conn.catalog or {}).get({STAFF: "staff", SERVICE: "services"}[kind]) or []
    return next((row.get("name") for row in rows if row.get("id") == treatwell_id), None) or f"#{treatwell_id}"


def local_for(salon, kind: str, treatwell_id, *, source: str = SOURCE):
    """Il record del portale collegato a un id di Treatwell, o None."""
    if treatwell_id in (None, ""):
        return None
    return external_refs.resolve(salon, source, kind, treatwell_id, _MODELS[kind])


def local_ids(salon, kind: str, treatwell_ids, *, source: str = SOURCE) -> dict[int, int]:
    """{id Treatwell: id del portale} per gli id chiesti: una lettura sola per un gruppo di appuntamenti."""
    refs = ExternalRef.objects.filter(
        salon=salon, source=source, kind=kind, external_id__in={str(i) for i in treatwell_ids if i}
    )
    return {int(external): local for external, local in refs.values_list("external_id", "object_id")}


def treatwell_id_for(obj, kind: str, *, source: str = SOURCE, prefer=None) -> int | None:
    """L'id di Treatwell di un record del portale, o None se non è abbinato.

    Se più id puntano allo stesso record (due servizi di Treatwell abbinati a
    uno solo del portale) vale il primo abbinato: è quello che si usa per
    scrivere su Treatwell. A meno che uno di quelli sia `prefer`, l'id che
    l'appuntamento ha già là: riscriverlo con l'altro voleva dire cambiare
    servizio a ogni prenotazione presa sul secondo, appena arrivava (06-08 della
    revisione del 22/12/2026).
    """
    values = (
        ExternalRef.objects.filter(
            salon_id=obj.salon_id,
            source=source,
            kind=kind,
            content_type=ContentType.objects.get_for_model(type(obj)),
            object_id=obj.pk,
        )
        .order_by("id")
        .values_list("external_id", flat=True)
    )
    ids = [int(v) for v in values if v.isdigit()]
    return prefer if prefer in ids else next(iter(ids), None)


def link(salon, kind: str, treatwell_id, obj, *, source: str = SOURCE) -> None:
    external_refs.link(salon, source, kind, treatwell_id, obj)


def unlink(salon, kind: str, treatwell_id, *, source: str = SOURCE) -> None:
    ExternalRef.objects.filter(
        salon=salon, source=source, kind=kind, external_id=str(treatwell_id)
    ).delete()


def current(salon, kind: str, *, source: str = SOURCE) -> dict[int, int]:
    """{id Treatwell: id del portale} di un tipo."""
    return {
        int(k): v for k, v in external_refs.ids_for(salon, source, kind).items() if str(k).isdigit()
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


def served(conn) -> Q:
    """Le visite per cui `serves` è vero, come filtro: per leggerle tutte insieme."""
    if conn.location_id is None:
        return Q()
    here = Q(location_id=conn.location_id)
    main = default_location(conn.salon)
    return here | Q(location__isnull=True) if main is not None and main.id == conn.location_id else here


def _fold(text: str) -> str:
    from apps.clients.search import strip_accents  # lazy

    return " ".join(strip_accents(text or "").casefold().split())


def auto_match(salon, catalog: dict, *, source: str = SOURCE, location=None) -> dict:
    """Abbina per nome le operatrici e i servizi di Treatwell non ancora abbinati.

    Solo abbinamenti senza dubbi: un nome che corrisponde a due record del
    portale resta da scegliere a mano in dashboard. Ritorna i conteggi.

    `location` (le sedi collegate dopo la prima): le operatrici candidate sono
    quelle di quella sede o senza sede. La «Giulia» della venue di Monza non si
    abbina alla Giulia che lavora solo a Milano, e due Giulia (una per sede) non
    fanno un nome dubbio.
    """
    found = {"staff": 0, "services": 0}
    mapped = current(salon, STAFF, source=source)
    by_name: dict[str, list[Operator]] = {}
    operators = Operator.objects.filter(salon=salon)
    if location is not None:
        operators = operators.filter(Q(location=location) | Q(location__isnull=True))
    for op in operators:
        for key in {_fold(op.full_name), _fold(op.first_name)}:
            if key:
                by_name.setdefault(key, []).append(op)
    for staff in catalog.get("staff") or []:
        if staff.get("id") in mapped:
            continue
        candidates = by_name.get(_fold(staff.get("name"))) or by_name.get(_fold(staff.get("first_name")))
        if candidates and len({op.id for op in candidates}) == 1:
            link(salon, STAFF, staff["id"], candidates[0], source=source)
            found["staff"] += 1

    mapped = current(salon, SERVICE, source=source)
    services: dict[str, list[Service]] = {}
    for svc in Service.objects.filter(salon=salon, archived_at__isnull=True):
        services.setdefault(_fold(svc.name_it), []).append(svc)
    for svc in catalog.get("services") or []:
        if svc.get("id") in mapped:
            continue
        candidates = services.get(_fold(svc.get("name")))
        if candidates and len(candidates) == 1:
            link(salon, SERVICE, svc["id"], candidates[0], source=source)
            found["services"] += 1
    return found
