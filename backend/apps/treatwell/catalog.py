"""Operatrici, servizi e clienti da Treatwell: elenco per l'abbinamento e primo import.

Il plugin manda l'elenco di Treatwell a ogni collegamento (`save_catalog`):
serve alla dashboard per abbinare a mano ciò che il nome non abbina da solo.
Per un salone nuovo (Nailys arriva da Treatwell e qui non ha ancora niente)
`import_catalog` crea operatrici con i turni settimanali, categorie, servizi
con le operatrici che li fanno, e la rubrica clienti.

Come gli altri import (`core.importers`): niente eventi né messaggi, si può
rifare senza doppioni (gli id di Treatwell restano in ExternalRef).
"""

import collections

from django.db import transaction
from django.utils import timezone

from apps.catalog.models import Service, ServiceCategory
from apps.core.services import log_activity
from apps.staff.models import Operator, WeeklyShift
from common.phone import find_client_by_phone

from . import mapping
from .customers import ORIGIN
from .models import TreatwellConnection

# Treatwell conta i giorni da domenica (0), il portale da lunedì (0).
_WEEKDAY = {0: 6, 1: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5}
_COLORS = ["#A5B4FC", "#FBCFE8", "#BBF7D0", "#FDE68A", "#BAE6FD", "#DDD6FE", "#FECACA", "#C7D2FE"]


def save_catalog(conn: TreatwellConnection, catalog: dict) -> dict:
    """Tiene l'elenco di Treatwell (solo nomi e id) e abbina per nome ciò che si può.

    Gli abbinamenti sono del collegamento (`conn.ref_source`); per una sede
    collegata dopo la prima le operatrici candidate sono quelle della sua sede o
    senza sede (`mapping.auto_match`).
    """
    conn.catalog = {
        "staff": [
            {"id": s["id"], "name": s.get("name") or "", "first_name": s.get("first_name") or ""}
            for s in catalog.get("staff") or []
        ],
        "services": [
            {"id": s["id"], "name": s.get("name") or "", "category": s.get("category") or ""}
            for s in catalog.get("services") or []
        ],
        "updated_at": timezone.now().isoformat(),
    }
    conn.save(update_fields=["catalog", "updated_at"])
    return mapping.auto_match(
        conn.salon, conn.catalog, source=conn.ref_source, location=None if conn.is_primary else conn.location
    )


def _minutes(hhmm) -> int | None:
    if not hhmm:
        return None
    h, m = str(hhmm).split(":")[:2]
    return int(h) * 60 + int(m)


def _shifts(operator: Operator, time_table: list[dict]) -> None:
    operator.shifts.all().delete()
    for row in time_table or []:
        start, end = _minutes(row.get("start_time")), _minutes(row.get("end_time"))
        if start is None or end is None or end <= start or row.get("day") not in _WEEKDAY:
            continue
        b_start, b_end = _minutes(row.get("start_break")), _minutes(row.get("end_break"))
        WeeklyShift.objects.create(
            operator=operator,
            week_index=0,
            weekday=_WEEKDAY[row["day"]],
            start_min=start,
            end_min=end,
            break_start_min=b_start if b_start is not None and b_end else None,
            break_end_min=b_end if b_start is not None and b_end else None,
        )


@transaction.atomic
def import_catalog(conn: TreatwellConnection, catalog: dict, actor=None) -> dict:
    """Crea nel portale le operatrici e i servizi di Treatwell non ancora abbinati.

    La durata di un servizio nel portale è una sola: si prende quella più usata
    fra le operatrici di Treatwell (la durata per operatrice è un lavoro del
    portale ancora da fare). Le operatrici già abbinate non si toccano.
    """
    salon = conn.salon
    source = conn.ref_source
    save_catalog(conn, catalog)
    counts = {"operators": 0, "categories": 0, "services": 0}
    staff_map = mapping.current(salon, mapping.STAFF, source=source)
    operators: dict[int, Operator] = {}
    order = Operator.objects.filter(salon=salon).count()
    for i, staff in enumerate(catalog.get("staff") or []):
        if staff["id"] in staff_map:
            operators[staff["id"]] = Operator.objects.get(pk=staff_map[staff["id"]])
            continue
        first = (staff.get("first_name") or staff.get("name") or "Operatrice").strip()
        op = Operator.objects.create(
            salon=salon,
            # Lavora nel salone di Treatwell: la sede collegata, se è scelta
            # (senza, nessuna sede, come prima: lavora ovunque).
            location=conn.location,
            first_name=first[:80],
            last_name=(staff.get("last_name") or "").strip()[:80],
            color=_COLORS[i % len(_COLORS)],
            order=order + i,
        )
        _shifts(op, staff.get("time_table"))
        mapping.link(salon, mapping.STAFF, staff["id"], op, source=source)
        operators[staff["id"]] = op
        counts["operators"] += 1

    categories: dict[str, ServiceCategory] = {c.name_it: c for c in ServiceCategory.objects.filter(salon=salon)}
    # Con una seconda sede i servizi con lo stesso nome li ha già abbinati
    # `save_catalog`: il listino è del salone, non si duplica per sede.
    service_map = mapping.current(salon, mapping.SERVICE, source=source)
    for i, svc in enumerate(catalog.get("services") or []):
        staff_rows = svc.get("staff") or []
        if svc["id"] in service_map:
            service = Service.objects.get(pk=service_map[svc["id"]])
        else:
            cat_name = (svc.get("category") or "Servizi").strip()[:120]
            if cat_name not in categories:
                categories[cat_name] = ServiceCategory.objects.create(
                    salon=salon, name_it=cat_name, order=len(categories)
                )
                counts["categories"] += 1
            durations = collections.Counter(r.get("duration_min") for r in staff_rows if r.get("duration_min"))
            duration = durations.most_common(1)[0][0] if durations else (svc.get("duration_min") or 30)
            service = Service.objects.create(
                salon=salon,
                category=categories[cat_name],
                name_it=(svc.get("name") or "Servizio")[:120],
                duration_min=int(duration),
                price=svc.get("price") or 0,
                order=i,
            )
            mapping.link(salon, mapping.SERVICE, svc["id"], service, source=source)
            counts["services"] += 1
        for row in staff_rows:
            op = operators.get(row.get("staff_id"))
            if op is not None:
                op.services.add(service)
    conn.imported_at = timezone.now()
    conn.save(update_fields=["imported_at", "updated_at"])
    log_activity(
        salon,
        "integration.treatwell",
        f"Importati dal gestionale esterno: {counts['operators']} operatrici, {counts['services']} servizi",
        actor=actor,
        location=conn.location_id,
    )
    return counts


def import_customers(conn: TreatwellConnection, customers: list[dict]) -> dict:
    """Rubrica da Treatwell, con le regole dell'import CSV (telefono come chiave)."""
    from apps.clients.importer import import_rows  # lazy

    salon = conn.salon
    rows = []
    for c in customers or []:
        first = (c.get("first_name") or "").strip()
        last = (c.get("last_name") or "").strip()
        if not first and not last:
            parts = (c.get("full_name") or "").split()
            first, last = (parts[0] if parts else "Cliente"), " ".join(parts[1:])
        rows.append({"first_name": first, "last_name": last, "phone": c.get("phone") or "", "email": c.get("email") or "", "origin": ORIGIN})
    result = import_rows(salon, rows, update_existing=False)
    linked = 0
    for c in customers or []:
        if not c.get("phone") or c.get("id") is None:
            continue
        client = find_client_by_phone(salon, c["phone"])
        if client is not None:
            mapping.link(salon, mapping.CUSTOMER, c["id"], client, source=conn.ref_source)
            linked += 1
    return {k: result.get(k) for k in ("created", "updated", "skipped", "linked")} | {"mapped": linked}
