"""Aiuti condivisi dai test del collegamento Treatwell.

Il salone è quello di `RealShiftsTestBase` (Giulia e Marta, turno 9–19, Taglio,
Colore con posa, Manicure). Qui si aggiunge il collegamento già abbinato:
Giulia = operatrice 162516 di Treatwell, Marta = 79829, Manicure = servizio
681134, Taglio = 681200.
"""

import asyncio

from apps.agenda.models import Appointment
from apps.agenda.tests.base import RealShiftsTestBase
from apps.integrations.voice import hash_key
from apps.treatwell import inbound, mapping, outbound
from apps.treatwell.driver import Driver, normalize_appointment
from apps.treatwell.models import TreatwellConnection, TreatwellOp
from common.testing import aware

from .fake_treatwell import FakeTreatwell

GIULIA_TW = 162516
MARTA_TW = 79829
MANICURE_TW = 681134
TAGLIO_TW = 681200
KEY = "ytw_chiave-di-prova"


def tw_appointment(tw_id, *, date, time="10:00", duration=60, staff=GIULIA_TW, service=MANICURE_TW,
                   state="booked", customer_id=5001, name="Carla Neri", phone="+39 345 111 2233",
                   updated_at="2026-12-10T10:00:00+01:00"):
    """Un appuntamento come lo manda il plugin (forma ridotta di Treatwell)."""
    return {
        "id": tw_id,
        "state": state,
        "date": date.isoformat() if hasattr(date, "isoformat") else date,
        "time": time,
        "duration_min": duration,
        "staff_id": staff,
        "service_id": service,
        "customer_id": customer_id,
        "customer_name": name,
        "customer_phone": phone,
        "updated_at": updated_at,
    }


class TreatwellTestBase(RealShiftsTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.conn = TreatwellConnection.objects.create(
            salon=cls.salon,
            bridge_key_hash=hash_key(KEY),
            writes_enabled=True,
            catalog={
                "staff": [{"id": GIULIA_TW, "name": "Giulia"}, {"id": MARTA_TW, "name": "Marta"}],
                "services": [{"id": MANICURE_TW, "name": "Manicure"}, {"id": TAGLIO_TW, "name": "Taglio"}],
            },
        )
        mapping.link(cls.salon, mapping.STAFF, GIULIA_TW, cls.giulia)
        mapping.link(cls.salon, mapping.STAFF, MARTA_TW, cls.marta)
        mapping.link(cls.salon, mapping.SERVICE, MANICURE_TW, cls.man60)
        mapping.link(cls.salon, mapping.SERVICE, TAGLIO_TW, cls.cut30)

    def setUp(self):
        from apps.treatwell import signals

        signals._linked_cache.clear()
        self.conn.refresh_from_db()


class PluginTestBase(TreatwellTestBase):
    """L'agenda, il driver e il Treatwell finto insieme: un giro del plugin è `work()`,
    quello che poi arriva dal canale in tempo reale è `echo()`."""

    def setUp(self):
        super().setUp()
        self.tw = FakeTreatwell()
        self.driver = Driver(self.tw.call, self.tw.venue)
        asyncio.run(self.driver.load_reference())
        self.date = self.day.isoformat()

    def book_here(self, hour=10, op=None, items=None, client=None):
        """Una visita presa qui, dall'assistente vocale."""
        with self.captureOnCommitCallbacks(execute=True):
            appt = self.book(client or self.anna, op or self.giulia, aware(self.day, hour), items or [(self.man60, 60, 0)])
            appt.created_via = Appointment.CreatedVia.YOURANG
            appt.save()
        return appt

    def change(self, appt, **fields):
        """La visita cambiata qui (dalla reception)."""
        with self.captureOnCommitCallbacks(execute=True):
            appt.refresh_from_db()
            for name, value in fields.items():
                setattr(appt, name, value)
            appt.save()
        return appt

    def execute(self, claimed):
        """Il plugin esegue un'operazione presa in carico; ne riporta l'esito e ricontrolla la visita."""
        result = asyncio.run(self.driver.execute(claimed))
        with self.captureOnCommitCallbacks(execute=True):
            appointment_id = outbound.apply_result(self.conn, result)
            if appointment_id:
                outbound.reconcile(appointment_id, self.salon.id, retry_failed=False)
        return result

    def work(self, turns=5):
        """Il plugin vuota la coda, senza aspettare le pause fra un tentativo e l'altro."""
        out = []
        for _ in range(turns):
            TreatwellOp.objects.update(next_attempt_at=None)
            claimed = outbound.claim(self.salon.id, 1)
            if not claimed:
                break
            out.append(self.execute(claimed[0]))
        return out

    def arrive(self, *raw):
        """Appuntamenti annunciati da Treatwell, nella sua forma."""
        with self.captureOnCommitCallbacks(execute=True):
            return inbound.apply_changes(self.conn, [normalize_appointment(a, self.driver.ref) for a in raw], [])

    def echo(self):
        """Tutto quello che il canale in tempo reale ha annunciato dall'ultima volta."""
        return self.arrive(*self.tw.news())

    def visits(self):
        return list(Appointment.objects.filter(salon=self.salon).order_by("start", "id"))

    def ops(self, **filters):
        """Le operazioni vive: (tipo, stato), nell'ordine."""
        ops = TreatwellOp.objects.filter(**filters).exclude(status=TreatwellOp.Status.SUPERSEDED)
        return list(ops.order_by("id").values_list("kind", "status"))
