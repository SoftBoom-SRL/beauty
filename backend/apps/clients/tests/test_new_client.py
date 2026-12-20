"""Il segno «Nuova»: la cliente che in salone non è ancora venuta.

La regola è quella delle visite di `client_stats` (giorni con una visita
chiusa o un passaggio al banco): `first_visit_days` la calcola per tante
clienti insieme, l'elenco e l'agenda la mostrano. Niente si scrive.

Il segno si vede solo se il titolare lo accende (`new_client_badge`, spento di
serie): un salone che usa solo l'agenda, o che ha importato la rubrica, non
chiude visite in Youty e avrebbe visto «Nuova» su tutte le clienti di sempre.
"""

import datetime as dt

from apps.agenda.models import Appointment
from apps.agenda.tests.base import RealShiftsTestBase
from apps.clients.services import client_stats, first_visit_days
from common.testing import aware


class NewClientTests(RealShiftsTestBase):
    def setUp(self):
        super().setUp()
        from apps.core.models import SalonSettings

        SalonSettings.objects.update_or_create(salon=self.salon, defaults={"new_client_badge": True})

    def close(self, client, day, hour=10):
        visit = self.book(client, self.giulia, aware(day, hour), [(self.cut30, 30, 0)])
        Appointment.objects.filter(pk=visit.pk).update(status=Appointment.Status.CLOSED)
        return visit

    def test_first_visit_days_agrees_with_client_stats(self):
        past = self.day - dt.timedelta(days=30)
        self.close(self.anna, past)
        self.close(self.anna, self.day)
        # una visita solo prenotata non fa abituale
        self.book(self.bea, self.giulia, aware(self.day, 12), [(self.cut30, 30, 0)])
        days = first_visit_days(self.salon, [self.anna.id, self.bea.id])
        self.assertEqual(days, {self.anna.id: past})
        self.assertEqual(client_stats(self.bea)["visits"], 0)
        self.assertGreater(client_stats(self.anna)["visits"], 0)

    def test_the_list_marks_and_filters_the_new_ones(self):
        self.close(self.anna, self.day - dt.timedelta(days=3))
        auth = self.staff_auth(("clients",))
        rows = {c["id"]: c["is_new"] for c in self.client.get("/api/clients/", **auth).json()["items"]}
        self.assertEqual(rows, {self.anna.id: False, self.bea.id: True})
        only_new = self.client.get("/api/clients/?is_new=true", **auth).json()
        self.assertEqual([c["id"] for c in only_new["items"]], [self.bea.id])
        old = self.client.get("/api/clients/?is_new=false", **auth).json()
        self.assertEqual([c["id"] for c in old["items"]], [self.anna.id])

    def test_the_agenda_marks_the_first_day_only(self):
        first_day = self.day - dt.timedelta(days=7)
        first = self.close(self.anna, first_day)
        later = self.book(self.anna, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        auth = self.staff_auth(("agenda",))
        self.assertTrue(self.client.get(f"/api/agenda/appointments/{first.id}", **auth).json()["client_is_new"])
        self.assertFalse(self.client.get(f"/api/agenda/appointments/{later.id}", **auth).json()["client_is_new"])
        day = self.client.get(f"/api/agenda/day?date={self.day.isoformat()}", **auth).json()
        marks = [a["client_is_new"] for col in day for a in col["appointments"]]
        self.assertEqual(marks, [False])

    def test_a_never_seen_client_is_new_in_the_week_view(self):
        self.book(self.bea, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        week = self.client.get(f"/api/agenda/week?start={self.day.isoformat()}", **self.staff_auth(("agenda",))).json()
        rows = [a for d in week for a in d["appointments"]]
        self.assertEqual([(a["client_is_new"], a["client_blacklisted"]) for a in rows], [(True, False)])

    def test_an_online_order_does_not_make_her_a_regular(self):
        # Ha comprato uno shampoo dal negozio online ma in salone non c'è mai
        # stata: alla prima visita resta «Nuova» (e nel filtro «Nuove»).
        from decimal import Decimal

        from apps.sales.models import Sale, SaleLine
        from apps.shop.models import ShopOrder

        sale = Sale.objects.create(salon=self.salon, client=self.bea, kind="pos", total=Decimal("18"))
        SaleLine.objects.create(sale=sale, line_type="product", qty=1, unit_price=Decimal("18"), amount=Decimal("18"))
        ShopOrder.objects.create(
            salon=self.salon, client=self.bea, number=1, status="paid",
            subtotal=Decimal("18"), total=Decimal("18"), sale=sale,
        )
        self.assertEqual(first_visit_days(self.salon, [self.bea.id]), {})
        visit = self.book(self.bea, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        auth = self.staff_auth(("agenda", "clients"))
        self.assertTrue(self.client.get(f"/api/agenda/appointments/{visit.id}", **auth).json()["client_is_new"])
        only_new = self.client.get("/api/clients/?is_new=true", **auth).json()
        self.assertIn(self.bea.id, [c["id"] for c in only_new["items"]])

    def test_without_new_params_the_list_is_unchanged(self):
        res = self.client.get("/api/clients/", **self.staff_auth(("clients",))).json()
        self.assertEqual(res["count"], 2)


class NewClientBadgeOffTests(RealShiftsTestBase):
    """Senza la scelta del titolare nessuna cliente è «Nuova»: agenda ed elenco come prima."""

    def test_nobody_is_new_until_the_owner_turns_it_on(self):
        # Il salone che usa solo l'agenda: nessuna visita chiusa, eppure Anna viene da anni.
        visit = self.book(self.anna, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        auth = self.staff_auth(("agenda", "clients"))
        self.assertFalse(self.client.get(f"/api/agenda/appointments/{visit.id}", **auth).json()["client_is_new"])
        day = self.client.get(f"/api/agenda/day?date={self.day.isoformat()}", **auth).json()
        self.assertEqual([a["client_is_new"] for col in day for a in col["appointments"]], [False])
        week = self.client.get(f"/api/agenda/week?start={self.day.isoformat()}", **auth).json()
        self.assertEqual([a["client_is_new"] for d in week for a in d["appointments"]], [False])
        rows = {c["id"]: c["is_new"] for c in self.client.get("/api/clients/", **auth).json()["items"]}
        self.assertEqual(rows, {self.anna.id: False, self.bea.id: False})

    def test_the_owner_turns_it_on_from_the_settings(self):
        from apps.accounts.models import Membership, User
        from common.testing import bearer, put_json

        owner = User.objects.create_user(email="titolare@nuova.it", password="x" * 10)
        Membership.objects.create(user=owner, salon=self.salon, is_owner=True)
        auth = bearer(owner, self.salon)
        self.assertFalse(self.client.get("/api/core/salon", **auth).json()["settings"]["new_client_badge"])
        res = put_json(self.client, "/api/core/settings", {"new_client_badge": True}, **auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["new_client_badge"])
        visit = self.book(self.bea, self.giulia, aware(self.day, 10), [(self.cut30, 30, 0)])
        self.assertTrue(self.client.get(f"/api/agenda/appointments/{visit.id}", **auth).json()["client_is_new"])
