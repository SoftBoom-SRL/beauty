"""Aiuti condivisi dai test del collegamento Treatwell.

Il salone è quello di `RealShiftsTestBase` (Giulia e Marta, turno 9–19, Taglio,
Colore con posa, Manicure). Qui si aggiunge il collegamento già abbinato:
Giulia = operatrice 162516 di Treatwell, Marta = 79829, Manicure = servizio
681134, Taglio = 681200.
"""

from apps.agenda.tests.base import RealShiftsTestBase
from apps.integrations.voice import hash_key
from apps.treatwell import mapping
from apps.treatwell.models import TreatwellConnection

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
