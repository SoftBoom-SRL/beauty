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
from django.utils.dateparse import parse_datetime

from common.phone import phone_key

from . import schedule

ROME = ZoneInfo("Europe/Rome")
# Un appuntamento vero e proprio; «requested» è la bozza che nasce cliccando uno slot.
BOOKED = {"booked", "checked_in"}
ACTIVE = BOOKED | {"requested"}
# Già chiuso alla cassa di là: non si sposta e non si riprenota.
CLOSED = {"checked_out", "archived"}
NOTE = "Prenotato da YouRang"
CUSTOMER_PAGE = 2000
CUSTOMER_FIELDS = "id,full_name,first_name,last_name,phone,email,blacklisted_at"
# Per quanto vale la rubrica di Treatwell letta per intero, e fino a quante clienti si chiedono una per una.
CUSTOMERS_MAX_AGE = dt.timedelta(hours=6)
CUSTOMERS_ONE_BY_ONE = 5
RESYNC_WINDOW_DAYS = 14
# Di quanto possono differire l'orologio di Treatwell e il nostro.
CLOCKS = dt.timedelta(minutes=2)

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


# Il plugin non è entrato nel gestionale: la chiamata non è mai partita, e
# finché nessuno rifà il login non parte nemmeno la prossima.
LOGIN_CODES = {"NOT_LOGGED_IN", "BAD_CREDENTIALS", "LOGIN_FAILED"}
# Oltre al login: il plugin se n'è andato o non risponde. Non è una chiamata che non
# va, sono tutte, e quello che si stava facendo si riprende quando torna.
GONE_CODES = LOGIN_CODES | {"DISCONNECTED", "TIMEOUT", "NO_TAB", "NO_RESPONSE"}


class TreatwellError(Exception):
    def __init__(self, message, *, code="API_ERROR", status=None, retry=False):
        super().__init__(message)
        self.code = code
        self.status = status
        self.retry = retry


class Progress:
    """Che cosa è già successo su Treatwell durante un'operazione.

    Un'operazione è fatta di più chiamate, e può interrompersi a metà. L'esito
    «non riuscita» porta lo stesso ciò che è fatto: gli appuntamenti scritti (con
    il loro id nuovo), quelli tolti, la cliente creata, le bozze rimaste. Senza,
    il tentativo dopo ripartiva da capo: una seconda prenotazione, una seconda
    scheda, gli id di prima cercati invano (06-02 e 06-05 della revisione del
    22/12/2026).
    """

    def __init__(self, drafts=()):
        self.written: dict[int, dict] = {}   # posto del servizio nella visita → appuntamento
        self.adopted: set[int] = set()       # c'erano già là: non li abbiamo scritti adesso
        self.replaced: dict[int, int] = {}   # id di prima → id nuovo
        self.cancelled: list[int] = []
        # Bozze rimaste in giro, anche dei tentativi di prima: l'id se non si sa se la
        # conferma è passata, `lost_draft` se non si sa nemmeno se sono nate.
        self.drafts: list = list(drafts)
        self.conflicts: list[str] = []
        self.customer_id = None
        # C'è in giro qualcosa di scritto da noi di cui non si conosce l'id.
        self.unsure = False

    @property
    def ids(self) -> set:
        return {a["id"] for a in self.written.values()}

    def wrote(self, order: int, appointment: dict, *, instead_of=None) -> None:
        self.written[order] = {**appointment, "order": order}
        if instead_of is not None and instead_of != appointment["id"]:
            self.replaced[instead_of] = appointment["id"]
            self.removed(instead_of)

    def removed(self, tw_id) -> None:
        if tw_id not in self.cancelled:
            self.cancelled.append(tw_id)

    def report(self) -> dict:
        return {
            "appointments": [self.written[order] for order in sorted(self.written)],
            "cancelled": self.cancelled,
            "conflict": "; ".join(self.conflicts),
            "replaced": self.replaced,
            "drafts": self.drafts,
            "unsure": self.unsure,
            "customer_id": self.customer_id,
        }


def lost_draft(item: dict, since: dt.datetime, until: dt.datetime) -> dict:
    """Una bozza che può essere nata fra `since` e `until` senza che se ne sappia l'id (`Driver._drop_lost`)."""
    return {**{k: item[k] for k in ("staff_id", "date", "time")}, "since": since.isoformat(), "until": until.isoformat()}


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
        "blacklisted_at": c.get("blacklisted_at"),
    }


def _fold(text) -> str:
    return " ".join(str(text or "").casefold().split())


def _same_person(a: dict, customer: dict) -> bool:
    """L'appuntamento di Treatwell è di questa cliente? Per id, per telefono, e solo senza numero per nome."""
    if customer.get("treatwell_id") and a.get("customer_id") == customer["treatwell_id"]:
        return True
    here, there = phone_key(customer.get("phone") or ""), phone_key(a.get("customer_phone_number") or "")
    if here and there:
        return here == there
    name = _fold(customer.get("full_name"))
    return bool(name) and name == _fold(a.get("customer_full_name"))


def _notes(op: dict) -> str:
    return " – ".join(x for x in [NOTE, op.get("notes") or ""] if x)


def _hhmm(a: dict) -> str:
    return str(a.get("time_timepart") or "")[:5]


def _changed_at(a: dict) -> dt.datetime | None:
    at = parse_datetime(str(a.get("updated_at") or ""))
    return at.replace(tzinfo=ROME) if at and timezone.is_naive(at) else at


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
        self._days: dict[str, list] = {}   # le giornate lette dall'operazione in corso
        self._customers: dict[int, dict] = {}   # la rubrica di Treatwell, per quel che se ne è letto
        self._phones: dict[str, dict] = {}   # numero → cliente di Treatwell
        self._customers_at: dt.datetime | None = None   # l'ultima lettura intera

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
            raise TreatwellError(
                f"Il gestionale esterno ha risposto {status}{': ' + detail if detail else ''}",
                # 408 e 429 dicono «riprova più tardi», come un errore del server.
                status=status, retry=status >= 500 or status in (0, 408, 429),
            )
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
        if not isinstance(data, dict) or "appointment" not in data:
            raise TreatwellError(f"Risposta del gestionale esterno non leggibile (appuntamento {tw_id})", retry=True)
        if not data["appointment"]:
            raise TreatwellError(f"Appuntamento {tw_id} non trovato sul gestionale esterno", status=404)
        return data["appointment"]

    async def lookup(self, tw_id) -> dict | None:
        """L'appuntamento, o None solo se Treatwell dice che non c'è (404).

        Ogni altro errore (sessione scaduta, 500, tempo scaduto) non dice niente
        dell'appuntamento e si rilancia: trattato come «non c'è», una disdetta
        risultava fatta con la prenotazione ancora viva là, e nessuno la
        ritentava (06-06 della revisione del 22/12/2026).
        """
        try:
            return await self._appointment(tw_id)
        except TreatwellError as exc:
            if exc.status == 404:
                return None
            raise

    async def _reread(self, tw_id, sent: dict, answer=None) -> dict:
        """L'appuntamento appena scritto, riletto; se la rilettura non riesce, com'è stato mandato.

        A questo punto la scrittura è passata: un errore qui (500, tempo scaduto,
        scheda chiusa) diventava «riprova», e ogni tentativo ne scriveva un altro
        (06-05 della revisione del 22/12/2026).
        """
        try:
            return await self._appointment(tw_id)
        except Exception:  # noqa: BLE001 — vedi sopra: la scrittura c'è, manca solo la conferma
            known = (answer or {}).get("appointment") if isinstance(answer, dict) else None
            return {**sent, **(known or {}), "id": tw_id}

    def _sent(self, item: dict, smt: dict, customer_id, name="") -> dict:
        """Un appuntamento nella forma di Treatwell, con quello che gli abbiamo chiesto."""
        return {
            "state": "booked",
            "staff_member_id": item["staff_id"],
            "staff_member_treatment_id": smt["id"],
            "customer_id": customer_id,
            "customer_full_name": name,
            "time_datepart": item["date"],
            "time_timepart": f"{item['time']}:00",
            "data": {"staff_member_treatment": {"venue_treatment_id": item["service_id"], "duration": smt.get("duration")}},
        }

    async def _day(self, date: str) -> list[dict]:
        """Gli appuntamenti di quel giorno com'erano all'inizio dell'operazione (una lettura sola).

        Per i conflitti non contano quelli che l'operazione stessa sta scrivendo:
        il secondo servizio di una visita risultava sopra il primo.
        """
        if date not in self._days:
            day = dt.date.fromisoformat(date)
            self._days[date] = await self.appointments_between(day, day)
        return self._days[date]

    async def conflict_for(self, item: dict, exclude_ids=()) -> str:
        day = dt.date.fromisoformat(item["date"])
        name = self._staff_name(item["staff_id"])
        window = schedule.day_schedule(self.ref, item["staff_id"], day)
        if window is None:
            return f"il {item['date']} {name} non lavora sul gestionale esterno"
        taken = schedule.busy(self.ref, await self._day(item["date"]), item["staff_id"], day, exclude_ids)
        if not schedule.is_free(window, taken, schedule.to_min(item["time"]), int(item["duration_min"])):
            return f"alle {item['time']} del {item['date']} {name} non era libera sul gestionale esterno"
        return ""

    def remember_customers(self, customers) -> None:
        """Le clienti create o cambiate su Treatwell, annunciate dal canale in tempo reale."""
        for c in customers or []:
            if not c.get("id"):
                continue
            before = self._customers.get(c["id"]) or {}
            key, old = phone_key(c.get("phone") or ""), phone_key(before.get("phone") or "")
            if old and old != key and self._phones.get(old) is before:
                del self._phones[old]   # ha cambiato numero
            self._customers[c["id"]] = c
            if key:
                holder = self._phones.get(key)
                self._phones[key] = c if holder is None or holder["id"] == c["id"] else holder

    async def _read_customers(self, *, fresh=False) -> None:
        """Tutta la rubrica di Treatwell, al più ogni sei ore."""
        now = timezone.now()
        if fresh or self._customers_at is None or now - self._customers_at > CUSTOMERS_MAX_AGE:
            rows = await self.all_customers()
            self._customers, self._phones = {}, {}
            self.remember_customers(rows)
            self._customers_at = now

    async def customers(self, ids) -> list[dict]:
        """Le clienti con questi id, per le schede che qui non ci sono ancora.

        L'annuncio di un appuntamento porta solo nome e telefono: che una cliente è
        in lista nera lo dice la sua scheda (06-17 della revisione del 22/12/2026).
        Poche si chiedono una per una, tante con la rubrica intera. Una che non si
        riesce a leggere resta fuori: l'appuntamento non aspetta.
        """
        missing = [i for i in ids if i not in self._customers]
        if len(missing) > CUSTOMERS_ONE_BY_ONE:
            await self._read_customers()
            missing = []
        for customer_id in missing:
            try:
                data = await self.api("GET", self.vp(f"/customers/{customer_id}.json"))
            except TreatwellError as exc:
                if exc.code in GONE_CODES:
                    raise
                continue
            card = data.get("customer") if isinstance(data, dict) else None
            self.remember_customers([card] if card else [])
        return [self._customers[i] for i in ids if i in self._customers]

    async def _customer_by_phone(self, phone: str, *, fresh=False) -> dict | None:
        """La cliente di Treatwell con quel numero."""
        key = phone_key(phone or "")
        if not key:
            return None
        await self._read_customers(fresh=fresh)
        return self._phones.get(key)

    async def _customer(self, customer: dict, done: Progress) -> dict:
        if customer.get("treatwell_id"):
            return {"id": customer["treatwell_id"], "full_name": customer.get("full_name") or ""}
        phone = customer.get("phone") or ""
        try:
            # Può essere già cliente là senza che qui si sappia: una seconda scheda
            # con lo stesso numero dividerebbe in due il suo storico.
            card = await self._customer_by_phone(phone)
        except TreatwellError as exc:
            if exc.status is None:
                raise
            card = None  # rubrica illeggibile adesso: la prenotazione non aspetta
        if card is None:
            body = {"customer": {"full_name": customer.get("full_name") or "Cliente YouRang", "phone": phone}}
            if customer.get("email"):
                body["customer"]["email"] = customer["email"]
            try:
                card = (await self.api("POST", self.vp("/customers.json"), body=body)).get("customer") or {}
            except TreatwellError as exc:
                # Scheda rifiutata: il numero può essere di una cliente nata là dopo la
                # lettura della rubrica. Se c'è si prenota per lei.
                card = await self._customer_by_phone(phone, fresh=True) if exc.status == 422 else None
                if card is None:
                    raise
        if not card.get("id"):
            raise TreatwellError("Il gestionale esterno non ha creato la cliente")
        self.remember_customers([card])
        done.customer_id = card["id"]
        return card

    def _treatment(self, item: dict) -> dict:
        smt = self._smt(item["staff_id"], item["service_id"])
        if smt is None:
            raise TreatwellError(f"Sul gestionale esterno {self._staff_name(item['staff_id'])} non fa questo servizio: controlla l'abbinamento")
        return smt

    async def _already_there(self, item: dict, customer: dict, taken, *, any_time=False) -> dict | None:
        """La prenotazione che stiamo per scrivere c'è già? Stessa cliente, operatrice, giorno e ora.

        Succede dopo un tentativo interrotto (la conferma è passata, la risposta
        no) e quando la visita sta su tutte e due le agende da prima del
        collegamento. Si tiene quella che c'è: scriverne un'altra occupava
        l'orario due volte (06-05). `taken`: gli appuntamenti già di un'altra
        visita. `any_time`: anche a un'altra ora del giorno, ma solo per lo stesso
        servizio e la stessa scheda cliente (lo spostamento di giorno passa da un
        orario provvisorio).
        """
        found = [
            a for a in await self._day(item["date"])
            if a.get("state") in BOOKED and a.get("id") not in taken and _same_person(a, customer)
        ]
        exact = [a for a in found if a.get("staff_member_id") == item["staff_id"] and _hhmm(a) == item["time"]]
        loose = [a for a in found if any_time and a.get("customer_id") == customer.get("treatwell_id")]
        same = [a for a in (exact or loose) if self._service_of(a) == item["service_id"]]
        return next(iter(same or exact), None)

    def _service_of(self, a: dict):
        return normalize_appointment(a, self.ref)["service_id"]

    async def _book_item(self, item: dict, customer: dict, notes: str, done: Progress) -> dict:
        smt = self._treatment(item)
        time = with_offset(item["date"], item["time"])
        asked_at = timezone.now()
        try:
            draft = await self.api("POST", self.vp("/appointments.json"), body={"appointment": {"staff_member_id": item["staff_id"], "time": time}})
        except TreatwellError as exc:
            if exc.status is None and exc.code not in LOGIN_CODES:
                # Nessuna risposta (la scheda si è ricaricata in quel momento): può essere nata lo stesso.
                done.drafts.append(lost_draft(item, asked_at, timezone.now()))
            raise
        tw_id = ((draft or {}).get("appointment") or {}).get("id")
        if not tw_id:
            raise TreatwellError("Il gestionale esterno non ha creato la bozza", retry=True)
        answer = None
        try:
            answer = await self.api(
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
            there = await self._after_a_failed_confirmation(tw_id, done)
            if there is None:
                raise
            return there
        return await self._reread(tw_id, self._sent(item, smt, customer["id"], customer.get("full_name") or ""), answer)

    async def _after_a_failed_confirmation(self, tw_id, done: Progress) -> dict | None:
        """La conferma non ha risposto: la prenotazione c'è lo stesso, o è rimasta una bozza da togliere?

        Un tempo scaduto non dice se la conferma è passata, quindi prima si
        guarda. Una bozza «requested» non resta mai nell'agenda di Treatwell; se
        non si riesce nemmeno a toglierla, la toglie il tentativo dopo (`drafts`).
        """
        try:
            appt = await self.lookup(tw_id)
            if appt and appt.get("state") in BOOKED:
                return appt
            if appt and appt.get("state") in ACTIVE:
                await self.api("DELETE", self.vp(f"/appointments/{tw_id}.json"))
        except Exception:  # noqa: BLE001 — l'errore da raccontare è quello della conferma
            done.drafts.append(tw_id)
        return None

    async def _settle_drafts(self, done: Progress) -> list[int]:
        """Le bozze lasciate dai tentativi interrotti: via. Quelle che alla fine sono
        state confermate sono prenotazioni nostre: ne ritorna gli id."""
        confirmed = []
        for left in list(done.drafts):
            if isinstance(left, dict):
                await self._drop_lost(left)
                continue
            appt = await self.lookup(left)
            if appt and appt.get("state") in BOOKED:
                confirmed.append(left)
            elif appt and appt.get("state") in ACTIVE:
                await self.api("DELETE", self.vp(f"/appointments/{left}.json"))
        # Tutte insieme, alla fine: un errore a metà le lascia tutte al tentativo dopo.
        done.drafts.clear()
        return confirmed

    async def _drop_lost(self, left: dict) -> None:
        """Toglie la bozza di cui non è arrivato l'id (`lost_draft`), se era nata.

        Restava nell'agenda di Treatwell, e il tentativo dopo trovava l'orario
        occupato da lei: alla reception arrivava l'avviso di un conflitto che non
        c'era. Si riconosce da operatrice, ora e momento in cui è nata: sullo
        stesso orario può averne appena aperta una la reception, e quella resta.
        """
        day = await self._day(left["date"])
        since, until = (dt.datetime.fromisoformat(left[k]) for k in ("since", "until"))
        for a in list(day):
            if a.get("state") != "requested" or (a.get("staff_member_id"), _hhmm(a)) != (left["staff_id"], left["time"]):
                continue
            born = _changed_at(a)
            if born and since - CLOCKS <= born <= until + CLOCKS:
                await self.api("DELETE", self.vp(f"/appointments/{a['id']}.json"))
                day.remove(a)

    async def _cancel_ids(self, ids, done: Progress) -> None:
        for tw_id in ids:
            appt = await self.lookup(tw_id)
            if appt and appt.get("state") in ACTIVE:
                await self.api("PUT", self.vp(f"/appointments/{tw_id}/cancel.json"), body={})
            done.removed(tw_id)

    async def _tried(self, op: dict) -> list[int]:
        """Gli appuntamenti che un tentativo di cui non si è saputo l'esito può aver lasciato là.

        `op["tried"]`: i servizi di quel tentativo, con l'orario che chiedevano
        allora. Una prenotazione è nostra se lo dice la nota. Dopo uno spostamento
        di giorno (`moved`) l'appuntamento può essere nato su Treatwell, senza
        nota, ed essere rimasto a un orario provvisorio.
        """
        found = []
        taken = set(op.get("linked_ids") or [])
        for item in op.get("tried") or []:
            who, moved = item.get("customer") or op.get("customer") or {}, bool(item.get("moved"))
            there = await self._already_there(item, who, taken | set(found), any_time=moved)
            if there is not None and not moved and NOTE not in (there.get("notes") or ""):
                there = await self.lookup(there["id"])
                if not there or there.get("state") not in ACTIVE or NOTE not in (there.get("notes") or ""):
                    there = None
            if there is not None:
                found.append(there["id"])
        return found

    async def _cancel_all(self, op: dict, done: Progress) -> None:
        await self._cancel_ids([*(op.get("treatwell_ids") or []), *await self._ours_there(op, done)], done)

    async def _ours_there(self, op: dict, done: Progress) -> list[int]:
        """Quello che i tentativi interrotti hanno lasciato su Treatwell, oltre agli appuntamenti collegati."""
        found = await self._settle_drafts(done)
        return found + [i for i in await self._tried(op) if i not in found]

    async def _book_all(self, op: dict, done: Progress) -> None:
        ours = await self._ours_there(op, done)
        if ours:
            await self._move_all({**op, "treatwell_ids": ours, "tried": []}, done)
            return
        who, notes = op.get("customer") or {}, _notes(op)
        linked, customer = set(op.get("linked_ids") or []), None
        try:
            for item in op["items"]:
                appt = await self._already_there(item, who, linked | done.ids)
                if appt is not None:
                    done.adopted.add(appt["id"])
                else:
                    conflict = await self.conflict_for(item, done.ids)
                    customer = customer or await self._customer(who, done)
                    appt = await self._book_item(item, customer, notes, done)
                    if conflict:
                        done.conflicts.append(conflict)
                done.wrote(item["order"], normalize_appointment(appt, self.ref))
        except Exception:
            # Una visita con più servizi si scrive tutta o niente. Ciò che non si
            # riesce a togliere resta nell'esito: il portale lo sa, e il tentativo
            # dopo lo ritrova.
            for order, appt in list(done.written.items()):
                if appt["id"] in done.adopted:
                    continue
                try:
                    await self._cancel_ids([appt["id"]], done)
                    del done.written[order]
                except Exception:  # noqa: BLE001
                    pass
            raise

    def _pieces(self, ids: list, current: dict, items: list[dict], *, found=()) -> tuple[list[dict], list]:
        """Quale appuntamento di Treatwell diventa quale servizio della visita, e quali avanzano.

        Tanti quanti: nell'ordine. Se un servizio è stato aggiunto o tolto, o un
        tentativo interrotto ne ha lasciati altri, si tengono quelli che ci sono
        già (stesso servizio, poi stessa operatrice, poi quelli rimasti): disdire
        tutto e riprenotare faceva arrivare alla cliente la disdetta di una visita
        che viene.
        """
        alive = {i for i in ids if current[i] and current[i].get("state") in ACTIVE}
        if len(ids) == len(items) and (not found or len(alive) == len(ids)):
            return [{"item": item, "id": tw_id} for item, tw_id in zip(items, ids)], []
        left = [i for i in ids if i in alive]
        chosen: dict[int, int] = {}
        rules = (
            lambda a, item: self._service_of(a) == item["service_id"] and a.get("staff_member_id") == item["staff_id"],
            lambda a, item: self._service_of(a) == item["service_id"],
            lambda a, item: a.get("staff_member_id") == item["staff_id"],
            lambda a, item: True,
        )
        for rule in rules:
            for item in items:
                if item["order"] in chosen:
                    continue
                match = next((i for i in left if rule(current[i], item)), None)
                if match is not None:
                    chosen[item["order"]] = match
                    left.remove(match)
        spare = [i for i in ids if i not in chosen.values()]
        return [{"item": item, "id": chosen.get(item["order"])} for item in items], spare

    async def _move_all(self, op: dict, done: Progress) -> None:
        ids = list(op.get("treatwell_ids") or [])
        found = [i for i in await self._ours_there(op, done) if i not in ids]
        ids += found
        current = {tw_id: await self.lookup(tw_id) for tw_id in ids}
        pieces, spare = self._pieces(ids, current, op["items"], found=found)
        await self._cancel_ids(spare, done)
        for piece in [p for p in pieces if (current.get(p["id"]) or {}).get("state") in CLOSED]:
            # Già incassato là: resta com'è.
            done.wrote(piece["item"]["order"], normalize_appointment(current[piece["id"]], self.ref))
            pieces.remove(piece)
        for piece in pieces:
            now = current.get(piece["id"])
            piece["now"] = now if now and now.get("state") in ACTIVE else None
            if piece["item"].get("service_id") is None:
                # Il segnaposto «Prenotazione da gestionale esterno»: il servizio resta quello di là.
                known = now and self._service_of(now)
                piece["item"] = {**piece["item"], "service_id": known}
        await self._move_day(pieces, done)
        who = dict(op.get("customer") or {})
        customer = None
        ours = set(ids) | done.ids
        linked = set(op.get("linked_ids") or [])
        for piece in pieces:
            item, now = piece["item"], piece["now"]
            if now is not None and now.get("time_datepart") == item["date"]:
                appt = await self._place(now, item, ours, done)
                done.wrote(item["order"], normalize_appointment(appt, self.ref), instead_of=piece["id"])
                continue
            # Non c'è più (l'ha tolto un tentativo interrotto, o la reception), è
            # di un altro giorno con altre visite della cliente, o è un servizio
            # aggiunto adesso: una prenotazione nuova.
            known = now or current.get(piece["id"]) or {}
            # Prima di disdire: se di là quel servizio non si può prenotare, resta quello che c'è.
            self._treatment(item)
            person = {**who, "treatwell_id": known.get("customer_id") or who.get("treatwell_id")}
            taken = linked | ours | done.ids
            appt = await self._already_there(item, person, taken, any_time=piece["id"] is not None)
            if now is not None:
                await self._cancel_ids([piece["id"]], done)
            if appt is not None:
                done.adopted.add(appt["id"])
                appt = await self._place(appt, item, ours | {appt["id"]}, done)
            else:
                conflict = await self.conflict_for(item, ours)
                customer = customer or await self._customer(person, done)
                appt = await self._book_item(item, customer, _notes(op), done)
                if conflict:
                    done.conflicts.append(conflict)
            done.wrote(item["order"], normalize_appointment(appt, self.ref), instead_of=piece["id"])

    async def _place(self, now: dict, item: dict, ours, done: Progress) -> dict:
        """Orario, operatrice e servizio di un appuntamento che è già nel giorno giusto."""
        if _hhmm(now) == item["time"] and now.get("staff_member_id") == item["staff_id"] and self._service_of(now) == item["service_id"]:
            return now
        smt = self._treatment(item)
        conflict = await self.conflict_for(item, ours)
        tw_id = now["id"]
        answer = await self.api(
            "PUT", self.vp(f"/appointments/{tw_id}.json"),
            body={"appointment": {"id": tw_id, "time": local_no_tz(item["date"], item["time"]), "staff_member_id": item["staff_id"], "staff_member_treatment_id": smt["id"]}, "next": True},
        )
        if conflict:
            done.conflicts.append(conflict)
        sent = self._sent(item, smt, now.get("customer_id"), now.get("customer_full_name") or "")
        return await self._reread(tw_id, {**now, **sent, "state": now.get("state")}, answer)

    async def _move_day(self, pieces: list[dict], done: Progress) -> None:
        """Porta a un altro giorno, con una chiamata sola, tutti gli appuntamenti della visita.

        Il gestionale sposta di giorno con una chiamata sulla cliente, che porta
        con sé TUTTI i suoi appuntamenti di quel giorno e dà a ognuno un id nuovo.
        Fatta un servizio alla volta, il secondo cercava un id che non c'era più,
        e la visita si spezzava: annullata qui e rinata come due visite (06-02
        della revisione del 22/12/2026). Quindi una volta sola, solo se quel
        giorno la cliente ha soltanto questa visita; poi ognuno riprende il suo
        id nuovo, e l'orario esatto glielo dà `_place`. Altrimenti non si fa
        niente: ogni pezzo si disdice e si riprenota per conto suo.
        """
        away = [p for p in pieces if p["now"] is not None and p["now"].get("time_datepart") != p["item"]["date"]]
        if not away:
            return
        first = away[0]["now"]
        key = (first.get("time_datepart"), first.get("customer_id"), away[0]["item"]["date"])
        if any((p["now"].get("time_datepart"), p["now"].get("customer_id"), p["item"]["date"]) != key for p in away):
            return
        old_date, customer_id, new_date = key
        old_day, new_day = dt.date.fromisoformat(old_date), dt.date.fromisoformat(new_date)

        def hers(appointments):
            return [a for a in appointments if a.get("customer_id") == customer_id and a.get("state") in ACTIVE]

        if {a["id"] for a in hers(await self.appointments_between(old_day, old_day))} != {p["now"]["id"] for p in away}:
            return
        before = {a["id"] for a in await self._day(new_date)}
        # Da qui gli id di prima non valgono più, e quelli nuovi non si conoscono ancora.
        done.unsure = True
        await self.api(
            "PUT", self.vp(f"/customers/{customer_id}/move_appointments.json"),
            body={"from_date": old_date, "to_date": new_date, "to_time": min(p["item"]["time"] for p in away)},
        )
        born = [a for a in hers(await self.appointments_between(new_day, new_day)) if a["id"] not in before]
        for piece in away:
            was = piece["now"]
            same = [a for a in born if self._service_of(a) == self._service_of(was)]
            match = next((a for a in same if a.get("staff_member_id") == was.get("staff_member_id")), None) or next(iter(same or born), None)
            if match is None:
                raise TreatwellError("Spostamento inviato al gestionale esterno ma il nuovo appuntamento non si ritrova: controlla l'agenda", retry=True)
            born.remove(match)
            piece["now"] = match
            # Da subito nell'esito, con l'orario che ha adesso: se `_place` non
            # riesce, il tentativo dopo riparte dall'id nuovo.
            done.wrote(piece["item"]["order"], normalize_appointment(match, self.ref), instead_of=was["id"])
        done.unsure = False

    async def execute(self, op: dict) -> dict:
        """Esegue un'operazione della coda; ritorna l'esito per `outbound.apply_result`.

        Oltre ai dati della visita, `op` porta quello che serve a non scrivere due
        volte: `linked_ids` (gli appuntamenti già di altre visite), `tried` e
        `drafts` (che cosa può aver lasciato là un tentativo interrotto).
        `claimed_at` torna indietro com'è: dice a quale consegna risponde l'esito.
        """
        done = Progress(op.get("drafts") or ())
        head = {"op_id": op["id"], "claimed_at": op.get("claimed_at")}
        self._days = {}
        try:
            if op["kind"] == "cancel":
                await self._cancel_all(op, done)
            elif op["kind"] == "book":
                await self._book_all(op, done)
            elif op["kind"] == "move":
                await self._move_all(op, done)
            else:
                raise TreatwellError(f"Operazione sconosciuta: {op['kind']}")
            return {**head, "ok": True, **done.report()}
        except TreatwellError as exc:
            return {**head, "ok": False, "error": str(exc), "code": exc.code, "retry": exc.retry, **done.report()}
        except Exception as exc:  # noqa: BLE001 — un errore inatteso non ferma la coda
            return {**head, "ok": False, "error": f"Errore inatteso: {exc}", "code": "UNEXPECTED", "retry": True, **done.report()}
