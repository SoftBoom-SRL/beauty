"""Turni e occupazione su Treatwell, per accorgersi dei conflitti prima di scriverci.

Treatwell accetta anche prenotazioni fuori turno o sovrapposte: la verifica è
nostra. Quando l'orario non è libero su Treatwell si scrive comunque (la cliente
ha già la conferma) e si segnala il conflitto alla reception.

`ref` è la copia dei dati di Treatwell tenuta dal driver: dizionari per id di
`staff`, `smt` (servizi per operatrice), `ctt` (orari per giorno), `eo`
(aperture e chiusure straordinarie), `vacancies`, più `venue`. Funzioni pure.
"""

import datetime as dt

BUSY_STATES = {"requested", "booked", "checked_in", "checked_out", "archived"}


def to_min(value) -> int | None:
    if not value:
        return None
    h, m = str(value).split(":")[:2]
    return int(h) * 60 + int(m)


def tw_weekday(day: dt.date) -> int:
    """Treatwell conta i giorni da domenica (0)."""
    return (day.weekday() + 1) % 7


def _window(row) -> dict | None:
    if not row or not row.get("start_time") or not row.get("end_time"):
        return None
    w = {"start": to_min(row["start_time"]), "end": to_min(row["end_time"]), "breaks": []}
    if row.get("start_break") and row.get("end_break"):
        w["breaks"].append((to_min(row["start_break"]), to_min(row["end_break"])))
    return w


def _extra_opening(ref, day: dt.date):
    iso = day.isoformat()
    for eo in (ref.get("eo") or {}).values():
        if eo.get("date") == iso and eo.get("state") != "deleted":
            return eo
    return None


def venue_window(ref, day: dt.date):
    eo = _extra_opening(ref, day)
    if eo is not None:
        return _window(eo)
    row = next((d for d in (ref.get("venue") or {}).get("time_table") or [] if d.get("day") == tw_weekday(day)), None)
    return _window(row)


def _weekly_table(staff, day: dt.date):
    if staff.get("shift_management") and staff.get("weekly_shifts"):
        week = day.isocalendar().week
        which = str(staff["weekly_shifts"]).split(",")[week - 1:week]
        return staff.get("time_table_2") if which == ["2"] else staff.get("time_table_1")
    return staff.get("time_table")


def day_schedule(ref, staff_id: int, day: dt.date) -> dict | None:
    """Finestra di lavoro {start, end, breaks} in minuti, o None se quel giorno non lavora."""
    venue = venue_window(ref, day)
    staff = (ref.get("staff") or {}).get(str(staff_id)) or (ref.get("staff") or {}).get(staff_id)
    if venue is None or staff is None:
        return None
    iso = day.isoformat()
    row = next(
        (c for c in (ref.get("ctt") or {}).values()
         if c.get("staff_member_id") == staff_id and c.get("date") == iso and c.get("state") != "deleted"),
        None,
    ) or next((d for d in _weekly_table(staff, day) or [] if d.get("day") == tw_weekday(day)), None)
    w = _window(row)
    if w is None:
        return None
    w["start"] = max(w["start"], venue["start"])
    w["end"] = min(w["end"], venue["end"])
    return w if w["end"] > w["start"] else None


def appointment_minutes(ref, a) -> int:
    smt = (a.get("data") or {}).get("staff_member_treatment") or {}
    known = (ref.get("smt") or {}).get(str(a.get("staff_member_treatment_id"))) or {}
    secs = a.get("custom_duration") or smt.get("total_duration") or smt.get("duration") or known.get("duration") or 900
    return round(secs / 60)


def busy(ref, appointments: list[dict], staff_id: int, day: dt.date, exclude_ids=()) -> list[tuple[int, int]]:
    iso = day.isoformat()
    out = []
    for a in appointments:
        if a.get("staff_member_id") != staff_id or a.get("id") in exclude_ids:
            continue
        if a.get("state") not in BUSY_STATES or a.get("time_datepart") != iso:
            continue
        start = to_min(a.get("time_timepart"))
        out.append((start, start + appointment_minutes(ref, a)))
    for v in (ref.get("vacancies") or {}).values():
        if v.get("state") == "deleted":
            continue
        if v.get("staff_member_id") is not None and v.get("staff_member_id") != staff_id:
            continue
        first = dt.date.fromisoformat(v["time_datepart"])
        shift = (day - first).days * 1440
        s = to_min(v["time_timepart"]) - shift
        e = s + round((v.get("duration") or 0) / 60)
        if e <= 0 or s >= 1440:
            continue
        out.append((max(0, s), min(1440, e)))
    return out


def is_free(schedule: dict, busy_list, start: int, minutes: int) -> bool:
    end = start + minutes
    if start < schedule["start"] or end > schedule["end"]:
        return False
    return not any(bs < end and start < be for bs, be in [*busy_list, *schedule["breaks"]])
