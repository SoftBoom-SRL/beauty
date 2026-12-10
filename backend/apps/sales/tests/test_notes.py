"""Note di vendita: annotare, sommare, eliminare; sempre nel proprio salone."""

import datetime as dt
from decimal import Decimal

from django.test import TestCase

from apps.accounts.models import Membership, Role, User
from apps.core.models import Salon
from apps.sales.models import Sale, SalesNote
from apps.staff.models import Operator
from common.auth import create_staff_tokens


class SalesNotesTests(TestCase):
    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.auth = self._login(self.salon, ["sales"])
        self.michela = Operator.objects.create(salon=self.salon, first_name="Michela", last_name="Rossi")

    def _login(self, salon, scopes, email="cassa@x.it"):
        user = User.objects.create_user(email=email, password="x" * 10)
        role = Role.objects.create(salon=salon, name="Ruolo prova " + email, scopes=scopes)
        Membership.objects.create(user=user, salon=salon, role=role)
        return {"HTTP_AUTHORIZATION": f"Bearer {create_staff_tokens(user, salon)['access']}"}

    def _post(self, **body):
        return self.client.post("/api/sales/notes", body, content_type="application/json", **self.auth)

    def test_il_totale_somma_gli_importi_del_mese_e_per_operatrice(self):
        self.assertEqual(self._post(operator_id=self.michela.id, amount="20.00", sold_on="2026-12-03").status_code, 200)
        self._post(operator_id=self.michela.id, amount="100", sold_on="2026-12-05")
        self._post(amount="0.10", sold_on="2026-12-06")
        self._post(amount="999", sold_on="2026-11-30")   # altro mese: fuori
        data = self.client.get("/api/sales/notes?month=2026-12", **self.auth).json()
        self.assertEqual(Decimal(data["total"]), Decimal("120.10"))
        self.assertEqual(len(data["items"]), 3)
        by = {r["name"]: Decimal(r["total"]) for r in data["by_operator"]}
        self.assertEqual(by["Michela Rossi"], Decimal("120.00"))
        self.assertEqual(by[""], Decimal("0.10"))

    def test_non_e_una_vendita_di_cassa(self):
        self._post(amount="50", sold_on="2026-12-03")
        self.assertEqual(Sale.objects.count(), 0)

    def test_importo_non_positivo_e_mese_sbagliato_sono_rifiutati(self):
        self.assertEqual(self._post(amount="0").status_code, 422)
        self.assertEqual(self._post(amount="-5").status_code, 422)
        self.assertEqual(self.client.get("/api/sales/notes?month=dicembre", **self.auth).status_code, 422)

    def test_senza_permesso_vendite_403(self):
        auth = self._login(self.salon, ["agenda"], email="agenda@x.it")
        self.assertEqual(self.client.get("/api/sales/notes", **auth).status_code, 403)

    def test_operatrice_di_un_altro_salone_non_si_usa(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        foreign = Operator.objects.create(salon=other, first_name="Eva", last_name="Verdi")
        self.assertEqual(self._post(operator_id=foreign.id, amount="10").status_code, 404)

    def test_elimina_solo_nel_proprio_salone(self):
        note = SalesNote.objects.create(salon=self.salon, amount=Decimal("10"), sold_on=dt.date(2026, 12, 1))
        other = Salon.objects.create(name="Altro", slug="altro")
        foreign = SalesNote.objects.create(salon=other, amount=Decimal("10"), sold_on=dt.date(2026, 12, 1))
        self.assertEqual(self.client.delete(f"/api/sales/notes/{foreign.id}", **self.auth).status_code, 404)
        self.assertEqual(self.client.delete(f"/api/sales/notes/{note.id}", **self.auth).status_code, 200)
        self.assertFalse(SalesNote.objects.filter(pk=note.id).exists())
        self.assertTrue(SalesNote.objects.filter(pk=foreign.id).exists())
