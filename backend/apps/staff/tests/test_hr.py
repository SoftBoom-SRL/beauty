"""Area HR: malattia e formazione fra i tipi di assenza.

Prima malattia e formazione finivano in «Altro», e a fine anno non si
contavano senza rileggere le note una per una.
"""

import datetime as dt

from common.testing import post_json

from ..models import Absence
from .base import _StaffSetup


class AbsenceTypesTests(_StaffSetup):
    def setUp(self):
        super().setUp()
        self.owner = self._member("titolare@theparlour.it", owner=True)
        self.reception = self._member("reception@theparlour.it", scopes=["agenda", "clients"])

    def test_new_absence_types_are_accepted(self):
        for type_ in ("sick", "training"):
            res = post_json(
                self.client, f"/api/staff/{self.anna.id}/absences",
                {"date_from": "2026-03-02", "date_to": "2026-03-03", "type": type_}, **self.owner,
            )
            self.assertEqual(res.status_code, 200, res.content)
            self.assertEqual(res.json()["type"], type_)

    def test_existing_types_unchanged(self):
        """Ferie, permesso e altro restano quelli: valori, etichette, risposte."""
        self.assertEqual(
            [(c.value, c.label) for c in Absence.Type][:3],
            [("vacation", "Ferie"), ("holiday", "Permesso"), ("other", "Altro")],
        )
        res = post_json(
            self.client, f"/api/staff/{self.anna.id}/absences",
            {"date_from": "2026-03-02", "date_to": "2026-03-02", "type": "vacation", "note": "mare"}, **self.reception,
        )
        self.assertEqual(res.status_code, 403, "le assenze si scrivono col permesso team, come prima")
        Absence.objects.create(operator=self.anna, date_from=dt.date(2026, 3, 2), date_to=dt.date(2026, 3, 2), type="vacation", note="mare")
        rows = self.client.get(f"/api/staff/{self.anna.id}/absences", **self.reception).json()
        self.assertEqual([(r["type"], r["note"]) for r in rows], [("vacation", "mare")])
