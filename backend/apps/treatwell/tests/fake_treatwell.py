"""Un Treatwell finto che risponde alle chiamate del gestionale, per provare il driver.

Riproduce il comportamento visto dal vivo il 01/12 e il 10/12/2026: la bozza in
stato «requested», la conferma con book.json, lo spostamento nello stesso giorno
con PUT, quello in un altro giorno con move_appointments (che ricrea
l'appuntamento con un id nuovo e porta con sé tutti quelli della cliente quel
giorno), la disdetta, i clienti. Le risposte hanno la busta di Treatwell
`{"success", "info", "data"}`.
"""

import copy
import datetime as dt
import json
import re

from django.utils import timezone
from django.utils.dateparse import parse_datetime

LONG_AGO = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
VENUE = 27405
GIULIA, MARTA = 162516, 79829
MANICURE, TAGLIO = 681134, 681200

TT = [{"day": d, "start_time": "09:00", "end_time": "19:00", "start_break": None, "end_break": None} for d in range(7)]


class FakeTreatwell:
    def __init__(self, venue=VENUE):
        self.venue = venue
        self.calls = []
        self.fail_on = None          # (metodo, regex del percorso) che risponde 500
        # Guasti contati, in ordine: (metodo, regex, volte, risposta[, eseguita]). Con
        # `eseguita` la chiamata va a buon fine là e si perde solo la risposta.
        self.failures: list[list] = []
        self.hide_cancelled = False  # appointments.json senza i disdetti
        self._changed: dict[tuple, dt.datetime] = {}   # quando è cambiato davvero, per synch.json
        # Quello che il canale in tempo reale annuncerebbe, in ordine.
        self.announced: list[dict] = []
        # L'orologio di Treatwell (`updated_at`): avanza di un secondo a ogni modifica.
        self.clock = dt.datetime(2026, 12, 10, 10, tzinfo=dt.timezone(dt.timedelta(hours=1)))
        self._next = 900000
        self.appointments: dict[int, dict] = {}
        self.customers: dict[int, dict] = {
            5001: {"id": 5001, "full_name": "Anna R", "first_name": "Anna", "last_name": "R", "phone": "+393330000001", "email": ""},
        }
        self.staff = [
            {"id": GIULIA, "first_name": "Giulia", "last_name": "A", "full_name": "Giulia A", "time_table": TT},
            {"id": MARTA, "first_name": "Marta", "last_name": "B", "full_name": "Marta B", "time_table": TT},
        ]
        self.smt = [
            {"id": 1, "staff_member_id": GIULIA, "venue_treatment_id": MANICURE, "duration": 3600, "price": 30},
            {"id": 2, "staff_member_id": MARTA, "venue_treatment_id": MANICURE, "duration": 4500, "price": 30},
            {"id": 3, "staff_member_id": GIULIA, "venue_treatment_id": TAGLIO, "duration": 1800, "price": 20},
            {"id": 4, "staff_member_id": MARTA, "venue_treatment_id": TAGLIO, "duration": 1800, "price": 20},
        ]
        self.vt = [
            {"id": MANICURE, "computed_name": "Manicure", "venue_treatment_group_id": 9, "price": 30, "duration": 3600, "lifecycle_typology": "appointment"},
            {"id": TAGLIO, "computed_name": "Taglio", "venue_treatment_group_id": 9, "price": 20, "duration": 1800, "lifecycle_typology": "appointment"},
        ]
        self.venue_row = {"id": venue, "time_table": TT, "time_slot": 900}

    def _id(self):
        self._next += 1
        return self._next

    def fail(self, method, pattern, times=1, response=None, *, done=False):
        """Le prossime `times` chiamate così non riescono (di serie: 500). `done`: la risposta si perde, il lavoro no."""
        self.failures.append([method, pattern, times, response or {"status": 500, "data": {"errors": "boom"}}, done])

    def touch(self, a: dict, **changes) -> dict:
        """Una modifica su Treatwell: nuova data di aggiornamento e annuncio sul canale."""
        a.update(changes)
        self.clock += dt.timedelta(seconds=1)
        a["updated_at"] = self.clock.isoformat()
        self._changed["appointments", a["id"]] = timezone.now()
        self.announced.append(copy.deepcopy(a))
        return a

    def add_customer(self, name, phone="", **fields) -> int:
        """Una cliente nuova nella rubrica di Treatwell."""
        cid = self._id()
        first, _, last = name.partition(" ")
        self.customers[cid] = {
            "id": cid, "full_name": name, "first_name": first, "last_name": last, "phone": phone, "email": "", **fields,
        }
        self._changed["customers", cid] = timezone.now()
        return cid

    def packet(self, *appointment_ids) -> str:
        """Il messaggio del canale in tempo reale che annuncia quegli appuntamenti."""
        return json.dumps({"success": True, "data": {"appointments": [self.appointments[i] for i in appointment_ids]}})

    def news(self) -> list[dict]:
        """Gli annunci arrivati dall'ultima volta."""
        out, self.announced = self.announced, []
        return out

    def booked(self) -> list[tuple]:
        """Le prenotazioni vive: (giorno, ora, operatrice, cliente), in ordine."""
        return sorted(
            (a["time_datepart"], a["time_timepart"][:5], a["staff_member_id"], a["customer_id"])
            for a in self.appointments.values() if a["state"] == "booked"
        )

    def ok(self, data, status=200):
        return {"status": status, "data": {"success": status < 400, "info": [], "data": data}}

    def add(self, *, staff=GIULIA, smt=1, day, time="10:00", customer=5001, state="booked", minutes=None):
        """Un appuntamento già in agenda su Treatwell."""
        tw_id = self._id()
        self.appointments[tw_id] = self.touch(self._appt(tw_id, staff, smt, day.isoformat(), time, customer, state, minutes))
        return tw_id

    def click(self, *, staff=GIULIA, day, time="10:00") -> int:
        """Una bozza: nasce appena si clicca uno slot vuoto, senza cliente né servizio."""
        tw_id = self._id()
        self.appointments[tw_id] = self.touch({
            "id": tw_id, "state": "requested", "staff_member_id": staff, "customer_id": None,
            "time_datepart": day.isoformat(), "time_timepart": f"{time}:00",
        })
        return tw_id

    def edit(self, tw_id, *, day=None, time=None, staff=None, service=None, minutes=None, state=None):
        """La reception cambia un appuntamento su Treatwell."""
        a = self.appointments[tw_id]
        now = next(s for s in self.smt if s["id"] == a["staff_member_treatment_id"])
        staff, service = staff or a["staff_member_id"], service or now["venue_treatment_id"]
        smt = next((s for s in self.smt if (s["staff_member_id"], s["venue_treatment_id"]) == (staff, service)), None)
        if smt is None:
            smt = {"id": self._id(), "staff_member_id": staff, "venue_treatment_id": service, "duration": now["duration"], "price": 0}
            self.smt.append(smt)
        date = day.isoformat() if day else a["time_datepart"]
        new = self._appt(
            tw_id, staff, smt["id"], date, time or a["time_timepart"][:5], a["customer_id"], state or a["state"], minutes
        )
        self.touch(a, **{**new, "notes": a.get("notes", "")})

    def _appt(self, tw_id, staff, smt_id, date, time, customer, state, minutes=None):
        smt = next(s for s in self.smt if s["id"] == smt_id)
        cust = self.customers.get(customer) or {}
        secs = (minutes * 60) if minutes else smt["duration"]
        return {
            "id": tw_id, "state": state, "staff_member_id": staff, "staff_member_treatment_id": smt_id,
            "customer_id": customer, "customer_full_name": cust.get("full_name", ""), "customer_phone_number": cust.get("phone", ""),
            "time_datepart": date, "time_timepart": f"{time}:00", "time_no_tz": f"{date}T{time}:00",
            "custom_duration": None, "notes": "",
            "data": {"staff_member_treatment": {"venue_treatment_id": smt["venue_treatment_id"], "duration": smt["duration"], "total_duration": secs}},
            "updated_at": "2026-12-10T10:00:00+01:00",
        }

    async def call(self, method, path, query=None, body=None):
        self.calls.append((method, path))
        if self.fail_on and method == self.fail_on[0] and re.search(self.fail_on[1], path):
            return {"status": 500, "data": {"errors": "boom"}}
        for failure in self.failures:
            if failure[2] and method == failure[0] and re.search(failure[1], path):
                failure[2] -= 1
                if failure[4]:
                    self._answer(method, path, query, body)
                return failure[3]
        return self._answer(method, path, query, body)

    def _answer(self, method, path, query, body):
        v = f"/venues/{self.venue}"
        if method == "GET" and path == f"{v}.json":
            return self.ok({"venue": self.venue_row})
        simple = {
            "staff_members": self.staff, "staff_member_treatments": self.smt, "venue_treatments": self.vt,
            "venue_treatment_groups": [{"id": 9, "name": "Mani"}], "custom_time_tables": [], "extra_openings": [], "vacancies": [],
        }
        m = re.fullmatch(rf"{v}/([a-z_]+)\.json", path)
        if method == "GET" and m and m.group(1) in simple:
            return self.ok({m.group(1): simple[m.group(1)]})
        if method == "GET" and path == f"{v}/appointments.json":
            rows = [a for a in self.appointments.values() if not (self.hide_cancelled and a["state"] in ("canceled", "deleted"))]
            # Una risposta è una copia: chi l'ha letta non vede le modifiche fatte dopo.
            return self.ok({"appointments": copy.deepcopy(rows)})
        if method == "GET" and path == f"{v}/synch.json":
            since = parse_datetime(query["updated_since"])

            def changed(kind, rows):
                return copy.deepcopy([row for row in rows.values() if self._changed.get((kind, row["id"]), LONG_AGO) >= since])

            return self.ok({"appointments": changed("appointments", self.appointments), "customers": changed("customers", self.customers)})
        m = re.fullmatch(rf"{v}/customers/(\d+)\.json", path)
        if method == "GET" and m:
            c = self.customers.get(int(m.group(1)))
            return self.ok({"customer": copy.deepcopy(c)}) if c else {"status": 404, "data": {"errors": "not found"}}
        if method == "GET" and path == f"{v}/customers.json":
            rows = list(self.customers.values()) if int((query or {}).get("page", 1)) == 1 else []
            return self.ok({"customers": rows})
        m = re.fullmatch(rf"{v}/appointments/(\d+)\.json", path)
        if m and method == "GET":
            a = self.appointments.get(int(m.group(1)))
            return self.ok({"appointment": copy.deepcopy(a)}) if a else {"status": 404, "data": {"errors": "not found"}}
        if m and method == "DELETE":
            return self.ok({"appointment": copy.deepcopy(self.touch(self.appointments[int(m.group(1))], state="deleted"))})
        if m and method == "PUT":
            a = self.appointments[int(m.group(1))]
            new = body["appointment"]
            date, time = new["time"][:10], new["time"][11:16]
            smt = next(s for s in self.smt if s["id"] == new["staff_member_treatment_id"])
            self.touch(a, **{**self._appt(a["id"], new["staff_member_id"], smt["id"], date, time, a["customer_id"], a["state"]), "notes": a.get("notes", "")})
            return self.ok({"appointment": copy.deepcopy(a)})
        if method == "POST" and path == f"{v}/appointments.json":
            new = body["appointment"]
            tw_id = self.click(staff=new["staff_member_id"], day=dt.date.fromisoformat(new["time"][:10]), time=new["time"][11:16])
            return self.ok({"appointment": copy.deepcopy(self.appointments[tw_id])})
        m = re.fullmatch(rf"{v}/appointments/(\d+)/(book|cancel)\.json", path)
        if m and method == "PUT":
            tw_id = int(m.group(1))
            if m.group(2) == "cancel":
                return self.ok({"appointment": copy.deepcopy(self.touch(self.appointments[tw_id], state="canceled"))})
            new = body["appointment"]
            a = self._appt(tw_id, new["staff_member_id"], new["staff_member_treatment_id"], new["time"][:10], new["time"][11:16], new["customer_id"], "booked")
            a["notes"] = new.get("notes", "")
            self.appointments[tw_id] = self.touch(a)
            return self.ok({"appointment": copy.deepcopy(a)})
        if method == "POST" and path == f"{v}/customers.json":
            c = body["customer"]
            cid = self.add_customer(c["full_name"], c.get("phone", ""), first_name="", last_name="", email=c.get("email", ""))
            return self.ok({"customer": self.customers[cid]})
        m = re.fullmatch(rf"{v}/customers/(\d+)/move_appointments\.json", path)
        if m and method == "PUT":
            self.move_customer(int(m.group(1)), body["from_date"], body["to_date"], body["to_time"])
            return self.ok({})
        return {"status": 404, "data": {"errors": f"fake: {method} {path} sconosciuto"}}

    def move_customer(self, cid, from_date, to_date, to_time):
        """Un'altra giornata per la cliente: ogni appuntamento sparisce e rinasce con un id nuovo."""
        for a in list(self.appointments.values()):
            if a.get("customer_id") == cid and a["time_datepart"] == from_date and a["state"] == "booked":
                self.touch(a, state="deleted")
                new_id = self._id()
                self.appointments[new_id] = self.touch({
                    **self._appt(new_id, a["staff_member_id"], a["staff_member_treatment_id"], to_date, to_time, cid, "booked"),
                    "notes": a.get("notes", ""),
                })


def tomorrow_plus(days):
    return dt.date.today() + dt.timedelta(days=days)
