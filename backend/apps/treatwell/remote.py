"""Un appuntamento di Treatwell visto da qui: gli stati, i campi `remote_*` del legame, gli orari."""

import datetime as dt

from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime, parse_time

from .models import TreatwellAppointment

# Stati di Treatwell che occupano l'operatrice; «requested» è la bozza che il
# gestionale crea appena si clicca uno slot vuoto, e sparisce se non si salva.
ACTIVE_STATES = {"booked", "checked_in", "checked_out", "archived"}
CANCELLED_STATES = {"canceled", "cancelled", "discarded", "deleted"}
NO_SHOW_STATES = {"missed"}
GONE_STATES = CANCELLED_STATES | NO_SHOW_STATES
DRAFT_STATE = "requested"
# Com'è un appuntamento, oltre allo stato: quello che una visita può seguire.
VALUES = ("remote_start", "remote_staff_id", "remote_service_id", "remote_duration_min")


def as_int(value) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def remote_state(tw: dict) -> dict:
    """I campi `remote_*` di un appuntamento di Treatwell, confrontabili con l'ultimo visto."""
    day = parse_date(str(tw.get("date") or ""))
    at = parse_time(str(tw.get("time") or ""))
    updated = parse_datetime(str(tw.get("updated_at") or ""))
    if updated is not None and timezone.is_naive(updated):
        updated = timezone.make_aware(updated)
    return {
        "remote_start": timezone.make_aware(dt.datetime.combine(day, at)) if day and at else None,
        "remote_staff_id": as_int(tw.get("staff_id")),
        "remote_service_id": as_int(tw.get("service_id")),
        "remote_duration_min": as_int(tw.get("duration_min")),
        "remote_state": str(tw.get("state") or "")[:20],
        "remote_updated_at": updated,
    }


def known(link: TreatwellAppointment) -> dict:
    """Com'è là l'appuntamento, per quel che se ne sa: ciò che la visita ha seguito e ciò che non ha potuto."""
    out = {name: getattr(link, name) for name in VALUES}
    for name, value in (link.remote_pending or {}).items():
        out[name] = parse_datetime(value) if name == "remote_start" else value
    return out


def day_of(moment: dt.datetime) -> dt.date:
    return timezone.localtime(moment).date()


def written(start: dt.datetime) -> dict:
    """Un orario come lo scrive Treatwell (e come sta in `TreatwellAppointment.asked`)."""
    local = timezone.localtime(start)
    return {"date": f"{local:%Y-%m-%d}", "time": f"{local:%H:%M}"}
