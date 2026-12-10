"""Un Treatwell finto che risponde alle chiamate del gestionale, per provare il driver.

Riproduce il comportamento visto dal vivo il 01/12 e il 10/12/2026: la bozza in
stato «requested», la conferma con book.json, lo spostamento nello stesso giorno
con PUT, quello in un altro giorno con move_appointments (che ricrea
l'appuntamento con un id nuovo e porta con sé tutti quelli della cliente quel
giorno), la disdetta, i clienti. Le risposte hanno la busta di Treatwell
`{"success", "info", "data"}`.
"""

import datetime as dt
import re

VENUE = 27405
GIULIA, MARTA = 162516, 79829
MANICURE, TAGLIO = 681134, 681200

TT = [{"day": d, "start_time": "09:00", "end_time": "19:00", "start_break": None, "end_break": None} for d in range(7)]


class FakeTreatwell:
    def __init__(self, venue=VENUE):
        self.venue = venue
        self.calls = []
        self.fail_on = None          # (metodo, regex del percorso) che risponde 500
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

    def ok(self, data, status=200):
        return {"status": status, "data": {"success": status < 400, "info": [], "data": data}}

    def add(self, *, staff=GIULIA, smt=1, day, time="10:00", customer=5001, state="booked", minutes=None):
        """Un appuntamento già in agenda su Treatwell."""
        tw_id = self._id()
        self.appointments[tw_id] = self._appt(tw_id, staff, smt, day.isoformat(), time, customer, state, minutes)
        return tw_id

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
        if method == "GET" and path in (f"{v}/appointments.json", f"{v}/synch.json"):
            return self.ok({"appointments": list(self.appointments.values()), "customers": []})
        if method == "GET" and path == f"{v}/customers.json":
            rows = list(self.customers.values()) if int((query or {}).get("page", 1)) == 1 else []
            return self.ok({"customers": rows})
        m = re.fullmatch(rf"{v}/appointments/(\d+)\.json", path)
        if m and method == "GET":
            a = self.appointments.get(int(m.group(1)))
            return self.ok({"appointment": a}) if a else {"status": 404, "data": {"errors": "not found"}}
        if m and method == "DELETE":
            self.appointments[int(m.group(1))]["state"] = "deleted"
            return self.ok({"appointment": self.appointments[int(m.group(1))]})
        if m and method == "PUT":
            a = self.appointments[int(m.group(1))]
            new = body["appointment"]
            date, time = new["time"][:10], new["time"][11:16]
            smt = next(s for s in self.smt if s["id"] == new["staff_member_treatment_id"])
            a.update(self._appt(a["id"], new["staff_member_id"], smt["id"], date, time, a["customer_id"], a["state"]))
            return self.ok({"appointment": a})
        if method == "POST" and path == f"{v}/appointments.json":
            tw_id = self._id()
            t = body["appointment"]["time"]
            self.appointments[tw_id] = {"id": tw_id, "state": "requested", "staff_member_id": body["appointment"]["staff_member_id"], "time_datepart": t[:10], "time_timepart": t[11:19]}
            return self.ok({"appointment": self.appointments[tw_id]})
        m = re.fullmatch(rf"{v}/appointments/(\d+)/(book|cancel)\.json", path)
        if m and method == "PUT":
            tw_id = int(m.group(1))
            if m.group(2) == "cancel":
                self.appointments[tw_id]["state"] = "canceled"
                return self.ok({"appointment": self.appointments[tw_id]})
            new = body["appointment"]
            a = self._appt(tw_id, new["staff_member_id"], new["staff_member_treatment_id"], new["time"][:10], new["time"][11:16], new["customer_id"], "booked")
            a["notes"] = new.get("notes", "")
            self.appointments[tw_id] = a
            return self.ok({"appointment": a})
        if method == "POST" and path == f"{v}/customers.json":
            cid = self._id()
            c = body["customer"]
            self.customers[cid] = {"id": cid, "full_name": c["full_name"], "phone": c.get("phone", ""), "first_name": "", "last_name": "", "email": c.get("email", "")}
            return self.ok({"customer": self.customers[cid]})
        m = re.fullmatch(rf"{v}/customers/(\d+)/move_appointments\.json", path)
        if m and method == "PUT":
            cid = int(m.group(1))
            for a in list(self.appointments.values()):
                if a.get("customer_id") == cid and a["time_datepart"] == body["from_date"] and a["state"] == "booked":
                    a["state"] = "deleted"
                    new_id = self._id()
                    self.appointments[new_id] = {**self._appt(new_id, a["staff_member_id"], a["staff_member_treatment_id"], body["to_date"], body["to_time"], cid, "booked")}
            return self.ok({})
        return {"status": 404, "data": {"errors": f"fake: {method} {path} sconosciuto"}}


def tomorrow_plus(days):
    return dt.date.today() + dt.timedelta(days=days)
