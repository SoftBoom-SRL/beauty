"""Tutto ciò che si sa di Treatwell Pro: quali chiamate, con quali campi, in che ordine.

Il plugin Chrome non sa niente di prenotazioni: esegue una chiamata alla volta
dalla scheda di Treatwell (`call`) e ci rimanda la risposta. La logica sta qui,
nel portale, così se Treatwell cambia qualcosa si corregge con un deploy del
portale e tutti i plugin si adeguano subito, senza reinstallare niente.

Le chiamate sono quelle del gestionale web, rilevate il 01/12/2026 e provate dal
vivo il 10/12/2026 (prenota in tre passi, sposta nello stesso giorno o in un
altro, disdici). `call(method, path, query=None, body=None)` è asincrona e
ritorna `{"status": int, "data": …}` oppure `{"error": str, "code": str}`.
"""

import datetime as dt
import json
from zoneinfo import ZoneInfo

from django.utils import timezone

from . import schedule

ROME = ZoneInfo("Europe/Rome")
ACTIVE = {"booked", "checked_in", "requested"}
NOTE = "Prenotato da YouRang"
CUSTOMER_PAGE = 2000
CUSTOMER_FIELDS = "id,full_name,first_name,last_name,phone,email,blacklisted_at"
RESYNC_WINDOW_DAYS = 14

# Raccolte dei dati di riferimento e come le chiama Treatwell (synch.json e canale in tempo reale).
REFERENCE_KEYS = {
    "staff_members": "staff",
    "staff_member_treatments": "smt",
    "venue_treatments": "vt",
    "venue_treatment_groups": "groups",
    "custom_time_tables": "ctt",
    "extra_openings": "eo",
    "vacancies": "vacancies",
}


class TreatwellError(Exception):
    def __init__(self, message, *, code="API_ERROR", status=None, retry=False):
        super().__init__(message)
        self.code = code
        self.status = status
        self.retry = retry


def _by_id(items) -> dict:
    return {str(x["id"]): x for x in items or [] if x.get("state") != "deleted" and "id" in x}


def apply_reference_changes(ref: dict, data: dict) -> bool:
    """Aggiorna la copia dei dati di Treatwell con un pacchetto di modifiche. True se è cambiato qualcosa."""
    changed = False
    venue = data.get("venue")
    if isinstance(venue, dict) and venue.get("id"):
        ref["venue"] = venue
        changed = True
    for key, name in REFERENCE_KEYS.items():
        for item in data.get(key) or []:
            if "id" not in item:
                continue
            bucket = ref.setdefault(name, {})
            if item.get("state") == "deleted":
                bucket.pop(str(item["id"]), None)
            else:
                bucket[str(item["id"])] = item
            changed = True
    return changed


def normalize_appointment(a: dict, ref: dict | None = None) -> dict:
    """Un appuntamento di Treatwell nella forma che si aspetta `inbound.apply_changes`."""
    smt = (a.get("data") or {}).get("staff_member_treatment") or {}
    known = ((ref or {}).get("smt") or {}).get(str(a.get("staff_member_treatment_id"))) or {}
    secs = a.get("custom_duration") or smt.get("total_duration") or smt.get("duration") or known.get("duration") or 0
    no_tz = str(a.get("time_no_tz") or "")
    return {
        "id": a.get("id"),
        "state": a.get("state"),
        "date": a.get("time_datepart") or no_tz[:10],
        "time": str(a.get("time_timepart") or no_tz[11:16])[:5],
        "duration_min": round(secs / 60) if secs else None,
        "staff_id": a.get("staff_member_id"),
        "service_id": smt.get("venue_treatment_id") or known.get("venue_treatment_id"),
        "customer_id": a.get("customer_id"),
        "customer_name": a.get("customer_full_name") or "",
        "customer_phone": a.get("customer_phone_number") or "",
        "updated_at": a.get("updated_at"),
    }


def normalize_customer(c: dict) -> dict:
    full = c.get("full_name") or f"{c.get('first_name') or ''} {c.get('last_name') or ''}".strip()
    return {
        "id": c.get("id"),
        "first_name": c.get("first_name") or "",
        "last_name": c.get("last_name") or "",
        "full_name": full,
        "phone": c.get("phone") or "",
        "email": c.get("email") or "",
    }


def with_offset(date: str, time: str) -> str:
    """«2026-12-22T12:15:00+01:00»: il formato di Treatwell per creare e confermare."""
    local = dt.datetime.combine(dt.date.fromisoformat(date), dt.time.fromisoformat(time), tzinfo=ROME)
    return local.isoformat()


def local_no_tz(date: str, time: str) -> str:
    """«2026-12-22T13:15:00»: il formato di Treatwell per spostare."""
    return f"{date}T{time}:00"


def _window_query(first: dt.date, last: dt.date) -> dict:
    # Treatwell vuole data e ora complete (con la sola data risponde vuoto); si
    # prende un margine prima della mezzanotte italiana e si filtra per giorno.
    return {"from_time": f"{first - dt.timedelta(days=1):%Y-%m-%d}T22:00:00Z", "to_time": f"{last:%Y-%m-%d}T23:59:59Z"}


class Driver:
    def __init__(self, call, venue_id: int, ref: dict | None = None):
        self.call = call
        self.venue_id = int(venue_id)
        self.ref = ref or {}

    def vp(self, suffix: str) -> str:
        return f"/venues/{self.venue_id}{suffix}"

    async def api(self, method: str, path: str, *, query=None, body=None):
        res = await self.call(method, path, query=query, body=body)
        if res.get("error"):
            raise TreatwellError(res["error"], code=res.get("code") or "PLUGIN_ERROR", retry=True)
        status = int(res.get("status") or 0)
        data = res.get("data")
        if status == 401 and "too long" not in json.dumps(data or "").lower():
            raise TreatwellError("Sessione del gestionale esterno scaduta", code="NOT_LOGGED_IN", status=401, retry=True)
        if status >= 400 or status == 0:
            detail = ""
            if isinstance(data, dict):
                detail = " ".join(str(x) for x in [data.get("errors") or "", " ".join(data.get("info") or [])] if x)
            raise TreatwellError(f"Il gestionale esterno ha risposto {status}{': ' + detail if detail else ''}", status=status, retry=status >= 500 or status == 0)
        if isinstance(data, dict) and "data" in data:
            return data["data"]
        return data

    # ---- dati di riferimento ------------------------------------------------

    async def load_reference(self) -> dict:
        today = timezone.localdate()
        get = lambda suffix, **q: self.api("GET", self.vp(suffix), query=q or None)  # noqa: E731
        ref = {"venue": (await get(".json"))["venue"]}
        ref["staff"] = _by_id((await get("/staff_members.json"))["staff_members"])
        ref["smt"] = _by_id((await get("/staff_member_treatments.json"))["staff_member_treatments"])
        ref["vt"] = _by_id((await get("/venue_treatments.json"))["venue_treatments"])
        ref["groups"] = _by_id((await get("/venue_treatment_groups.json"))["venue_treatment_groups"])
        first = (today - dt.timedelta(days=1)).isoformat()
        ref["ctt"] = _by_id(c for c in (await get("/custom_time_tables.json"))["custom_time_tables"] if c.get("date", "") >= first)
        ref["eo"] = _by_id(e for e in (await get("/extra_openings.json"))["extra_openings"] if e.get("date", "") >= first)
        ref["vacancies"] = _by_id((await get("/vacancies.json", from_time=(today - dt.timedelta(days=7)).isoformat()))["vacancies"])
        ref["loaded_at"] = timezone.now().isoformat()
        self.ref = ref
        return ref

    def catalog(self) -> dict:
        """Operatrici (con l'orario settimanale) e servizi (con chi li fa e in quanto)."""
        staff = [
            {
                "id": s["id"],
                "name": (s.get("full_name") or f"{s.get('first_name') or ''} {s.get('last_name') or ''}").strip(),
                "first_name": (s.get("first_name") or "").strip(),
                "last_name": (s.get("last_name") or "").strip(),
                "time_table": s.get("time_table") or [],
            }
            for s in self.ref.get("staff", {}).values()
        ]
        by_service: dict[int, list] = {}
        for smt in self.ref.get("smt", {}).values():
            by_service.setdefault(smt.get("venue_treatment_id"), []).append(
                {"staff_id": smt.get("staff_member_id"), "duration_min": round((smt.get("duration") or 0) / 60), "price": smt.get("price")}
            )
        groups = self.ref.get("groups", {})
        services = [
            {
                "id": vt["id"],
                "name": vt.get("computed_name") or vt.get("name") or (vt.get("label") or {}).get("name") or f"Servizio {vt['id']}",
                "category": (groups.get(str(vt.get("venue_treatment_group_id"))) or {}).get("name")
                or (vt.get("label") or {}).get("category_name") or vt.get("typology") or "",
                "price": vt.get("price"),
                "duration_min": round((vt.get("duration") or 0) / 60),
                "staff": by_service.get(vt["id"], []),
            }
            for vt in self.ref.get("vt", {}).values()
            if not vt.get("lifecycle_typology") or vt.get("lifecycle_typology") == "appointment"
        ]
        return {"staff": staff, "services": services}

    async def all_customers(self) -> list[dict]:
        out = []
        for page in range(1, 51):
            data = await self.api("GET", self.vp("/customers.json"), query={"per_page": CUSTOMER_PAGE, "page": page, "fields": CUSTOMER_FIELDS})
            rows = data.get("customers") or []
            out.extend(rows)
            if len(rows) < CUSTOMER_PAGE:
                break
        return out

    # ---- lettura dell'agenda ------------------------------------------------

    async def appointments_between(self, first: dt.date, last: dt.date) -> list[dict]:
        data = await self.api("GET", self.vp("/appointments.json"), query=_window_query(first, last))
        lo, hi = first.isoformat(), last.isoformat()
        return [a for a in data.get("appointments") or [] if lo <= (a.get("time_datepart") or "") <= hi]

    async def changes_since(self, cursor: str) -> dict:
        """Le modifiche dopo `cursor` (synch.json, come il gestionale). Su finestre troppo lunghe Treatwell rifiuta."""
        return await self.api(
            "GET", self.vp("/synch.json"),
            query={"updated_since": cursor, "only": "appointments,customers,custom_time_tables,vacancies,extra_openings,staff_members,staff_member_treatments,venue_treatments"},
        )

    async def window(self, first: dt.date, days: int):
        """L'agenda di `days` giorni da `first`, a blocchi di due settimane."""
        out = []
        for offset in range(0, days, RESYNC_WINDOW_DAYS):
            lo = first + dt.timedelta(days=offset)
            hi = min(first + dt.timedelta(days=days - 1), lo + dt.timedelta(days=RESYNC_WINDOW_DAYS - 1))
            out.extend(await self.appointments_between(lo, hi))
        return out

    # ---- scritture ------------------------------------------------------------

    def _staff_name(self, staff_id) -> str:
        s = self.ref.get("staff", {}).get(str(staff_id)) or {}
        return (s.get("full_name") or f"{s.get('first_name') or ''} {s.get('last_name') or ''}").strip() or f"operatrice {staff_id}"

    def _smt(self, staff_id, service_id) -> dict | None:
        for smt in self.ref.get("smt", {}).values():
            if smt.get("staff_member_id") == staff_id and smt.get("venue_treatment_id") == service_id:
                return smt
        return None

    async def _appointment(self, tw_id) -> dict:
        data = await self.api("GET", self.vp(f"/appointments/{tw_id}.json"))
        if not (data or {}).get("appointment"):
            raise TreatwellError(f"Appuntamento {tw_id} non trovato sul gestionale esterno")
        return data["appointment"]

    async def conflict_for(self, item: dict, exclude_ids=()) -> str:
        day = dt.date.fromisoformat(item["date"])
        name = self._staff_name(item["staff_id"])
        window = schedule.day_schedule(self.ref, item["staff_id"], day)
        if window is None:
            return f"il {item['date']} {name} non lavora sul gestionale esterno"
        appts = await self.appointments_between(day, day)
        taken = schedule.busy(self.ref, appts, item["staff_id"], day, exclude_ids)
        if not schedule.is_free(window, taken, schedule.to_min(item["time"]), int(item["duration_min"])):
            return f"alle {item['time']} del {item['date']} {name} non era libera sul gestionale esterno"
        return ""

    async def _customer(self, customer: dict) -> dict:
        if customer.get("treatwell_id"):
            return {"id": customer["treatwell_id"], "full_name": customer.get("full_name") or ""}
        body = {"customer": {"full_name": customer.get("full_name") or "Cliente YouRang", "phone": customer.get("phone") or ""}}
        if customer.get("email"):
            body["customer"]["email"] = customer["email"]
        created = (await self.api("POST", self.vp("/customers.json"), body=body)).get("customer") or {}
        if not created.get("id"):
            raise TreatwellError("Il gestionale esterno non ha creato la cliente")
        return created

    async def _book_item(self, item: dict, customer: dict, notes: str) -> dict:
        smt = self._smt(item["staff_id"], item["service_id"])
        if smt is None:
            raise TreatwellError(f"Sul gestionale esterno {self._staff_name(item['staff_id'])} non fa questo servizio: controlla l'abbinamento")
        time = with_offset(item["date"], item["time"])
        draft = await self.api("POST", self.vp("/appointments.json"), body={"appointment": {"staff_member_id": item["staff_id"], "time": time}})
        tw_id = ((draft or {}).get("appointment") or {}).get("id")
        if not tw_id:
            raise TreatwellError("Il gestionale esterno non ha creato la bozza", retry=True)
        try:
            await self.api(
                "PUT", self.vp(f"/appointments/{tw_id}/book.json"),
                body={
                    "appointment": {
                        "id": tw_id, "time": time, "customer_id": customer["id"], "staff_member_id": item["staff_id"],
                        "staff_member_treatment_id": smt["id"], "customer_full_name": customer.get("full_name") or "",
                        "workstation_id": None, "customers_count": 1, "notes": notes,
                    },
                    "next": True,
                },
            )
        except Exception:
            # Mai lasciare una bozza «requested» nell'agenda di Treatwell.
            try:
                await self.api("DELETE", self.vp(f"/appointments/{tw_id}.json"))
            except Exception:  # noqa: BLE001
                pass
            raise
        return await self._appointment(tw_id)

    async def _cancel_ids(self, ids) -> list:
        done = []
        for tw_id in ids:
            try:
                appt = await self._appointment(tw_id)
            except TreatwellError:
                appt = None
            if appt and appt.get("state") in ACTIVE:
                await self.api("PUT", self.vp(f"/appointments/{tw_id}/cancel.json"), body={})
            done.append(tw_id)
        return done

    async def _book_all(self, op: dict) -> dict:
        customer = await self._customer(op.get("customer") or {})
        notes = " – ".join(x for x in [NOTE, op.get("notes") or ""] if x)
        created, conflicts = [], []
        try:
            for item in op["items"]:
                conflict = await self.conflict_for(item)
                if conflict:
                    conflicts.append(conflict)
                appt = await self._book_item(item, customer, notes)
                created.append({**normalize_appointment(appt, self.ref), "order": item["order"]})
        except Exception:
            # Una visita con più servizi si scrive tutta o niente.
            try:
                await self._cancel_ids([a["id"] for a in created])
            except Exception:  # noqa: BLE001
                pass
            raise
        return {"appointments": created, "conflict": "; ".join(conflicts)}

    async def _move_one(self, tw_id, item: dict, ids, customer: dict):
        current = await self._appointment(tw_id)
        service_id = item.get("service_id") or ((current.get("data") or {}).get("staff_member_treatment") or {}).get("venue_treatment_id")
        smt = self._smt(item["staff_id"], service_id)
        if smt is None:
            raise TreatwellError(f"Sul gestionale esterno {self._staff_name(item['staff_id'])} non fa questo servizio: controlla l'abbinamento")
        conflict = await self.conflict_for(item, ids)
        item = {**item, "service_id": service_id}
        if current.get("state") not in ACTIVE:
            return await self._book_item(item, customer, NOTE), tw_id, conflict

        async def put_time_and_staff(target):
            await self.api(
                "PUT", self.vp(f"/appointments/{target}.json"),
                body={"appointment": {"id": target, "time": local_no_tz(item["date"], item["time"]), "staff_member_id": item["staff_id"], "staff_member_treatment_id": smt["id"]}, "next": True},
            )

        if current.get("time_datepart") == item["date"]:
            await put_time_and_staff(tw_id)
            return await self._appointment(tw_id), None, conflict
        # Altro giorno: il gestionale sposta con una chiamata sulla cliente che porta
        # con sé tutti i suoi appuntamenti di quel giorno. Va bene solo se gli altri
        # sono quelli che spostiamo insieme; altrimenti disdetta e nuova prenotazione.
        old_day = dt.date.fromisoformat(current["time_datepart"])
        others = [
            a for a in await self.appointments_between(old_day, old_day)
            if a.get("customer_id") == current.get("customer_id") and a.get("id") not in ids and a.get("state") in ACTIVE
        ]
        if others:
            await self._cancel_ids([tw_id])
            who = {"id": current.get("customer_id"), "full_name": current.get("customer_full_name") or ""}
            return await self._book_item(item, who, NOTE), tw_id, conflict
        await self.api(
            "PUT", self.vp(f"/customers/{current['customer_id']}/move_appointments.json"),
            body={"from_date": current["time_datepart"], "to_date": item["date"], "to_time": item["time"]},
        )
        new_day = dt.date.fromisoformat(item["date"])
        moved = next(
            (a for a in await self.appointments_between(new_day, new_day)
             if a.get("customer_id") == current.get("customer_id") and str(a.get("time_timepart"))[:5] == item["time"] and a.get("state") in ACTIVE),
            None,
        )
        if moved is None:
            raise TreatwellError("Spostamento inviato al gestionale esterno ma il nuovo appuntamento non si ritrova: controlla l'agenda")
        if moved.get("staff_member_id") != item["staff_id"] or moved.get("staff_member_treatment_id") != smt["id"]:
            await put_time_and_staff(moved["id"])
        return await self._appointment(moved["id"]), tw_id, conflict

    async def _move_all(self, op: dict) -> dict:
        ids = list(op.get("treatwell_ids") or [])
        if len(ids) != len(op["items"]):
            # Servizi aggiunti o tolti dalla visita: si rifà da capo.
            cancelled = await self._cancel_ids(ids)
            return {**(await self._book_all(op)), "cancelled": cancelled}
        appointments, cancelled, conflicts = [], [], []
        for tw_id, item in zip(ids, op["items"]):
            appt, replaced, conflict = await self._move_one(tw_id, item, ids, op.get("customer") or {})
            appointments.append({**normalize_appointment(appt, self.ref), "order": item["order"]})
            if replaced:
                cancelled.append(replaced)
            if conflict:
                conflicts.append(conflict)
        return {"appointments": appointments, "cancelled": cancelled, "conflict": "; ".join(conflicts)}

    async def execute(self, op: dict) -> dict:
        """Esegue un'operazione della coda; ritorna l'esito per `outbound.apply_result`."""
        try:
            if op["kind"] == "cancel":
                out = {"cancelled": await self._cancel_ids(op.get("treatwell_ids") or [])}
            elif op["kind"] == "book":
                out = await self._book_all(op)
            elif op["kind"] == "move":
                out = await self._move_all(op)
            else:
                raise TreatwellError(f"Operazione sconosciuta: {op['kind']}")
            return {"op_id": op["id"], "ok": True, **out}
        except TreatwellError as exc:
            return {"op_id": op["id"], "ok": False, "error": str(exc), "retry": exc.retry}
        except Exception as exc:  # noqa: BLE001 — un errore inatteso non ferma la coda
            return {"op_id": op["id"], "ok": False, "error": f"Errore inatteso: {exc}", "retry": True}
