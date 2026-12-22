"""Profili sede in cassa: chi è limitato ad alcune sedi vede gli incassi di quelle.

Storico, cassa del giorno e riquadro incassi contano le vendite delle sue sedi
e quelle senza sede (le vendite al banco di prima, che non avevano sede); lo
scontrino di un'altra sede è un 404. Chi non ha sedi assegnate vede i totali
di sempre.
"""

import datetime as dt
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Membership, Role, User
from apps.clients.models import Client
from apps.core.models import ActivityLog, Location, Salon
from common.days import day_bounds
from common.testing import bearer, post_json

from ..models import Payment, Sale, SaleLine
from ..reports import day_register, day_summary, method_totals


class _TwoLocationsSetup:
    """Due sedi, una vendita per sede e una al banco; un membro che le vede tutte e uno del Centro."""

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.nord = Location.objects.create(salon=self.salon, name="Nord")
        self.sofia = Client.objects.create(salon=self.salon, first_name="Sofia", last_name="R", phone="+393330000001")
        self.sale_centro = self._sale("50.00", self.centro)
        self.sale_nord = self._sale("70.00", self.nord)
        self.sale_counter = self._sale("10.00", None)  # al banco, senza sede
        role = Role.objects.create(salon=self.salon, name="Cassa di prova", scopes=["sales", "agenda"])
        self.all_user = User.objects.create_user(email="tutte@parlour.it", password="x")
        Membership.objects.create(user=self.all_user, salon=self.salon, role=role)
        self.centro_user = User.objects.create_user(email="centro@parlour.it", password="x")
        membership = Membership.objects.create(user=self.centro_user, salon=self.salon, role=role)
        membership.locations.set([self.centro])

    def _sale(self, amount, location):
        sale = Sale.objects.create(
            salon=self.salon, kind=Sale.Kind.POS, client=self.sofia, location=location, total=Decimal(amount)
        )
        SaleLine.objects.create(
            sale=sale, line_type=SaleLine.LineType.PRODUCT, qty=1, unit_price=Decimal(amount), amount=Decimal(amount)
        )
        Payment.objects.create(sale=sale, method=Payment.Method.CASH, amount=Decimal(amount))
        return sale

    def _get(self, user, url, **params):
        return self.client.get(url, params, **bearer(user, self.salon))


class SalesLocationAccessTests(_TwoLocationsSetup, TestCase):
    def test_without_locations_the_totals_are_the_same_as_before(self):
        history = self._get(self.all_user, "/api/sales/").json()
        self.assertEqual(history["count"], 3)
        self.assertEqual(Decimal(history["kpi"]["revenue"]), Decimal("130.00"))
        summary = self._get(self.all_user, "/api/sales/today-summary").json()
        self.assertEqual(Decimal(summary["total"]), Decimal("130.00"))
        self.assertEqual(Decimal(summary["cash_in"]), Decimal("130.00"))
        self.assertEqual(day_summary(self.salon, timezone.localdate()), day_summary(self.salon, timezone.localdate(), None))
        register = self._get(self.all_user, "/api/sales/register").json()
        self.assertEqual(Decimal(register["by_method"]["cash"]), Decimal("130.00"))

    def test_the_history_keeps_her_location_and_the_sales_without_one(self):
        history = self._get(self.centro_user, "/api/sales/").json()
        self.assertEqual({s["id"] for s in history["items"]}, {self.sale_centro.id, self.sale_counter.id})
        self.assertEqual(Decimal(history["kpi"]["revenue"]), Decimal("60.00"))

    def test_the_register_and_the_summary_count_only_her_locations(self):
        register = self._get(self.centro_user, "/api/sales/register").json()
        self.assertEqual(Decimal(register["by_method"]["cash"]), Decimal("60.00"))
        self.assertEqual({p["sale_id"] for p in register["payments"]}, {self.sale_centro.id, self.sale_counter.id})
        summary = self._get(self.centro_user, "/api/sales/today-summary").json()
        self.assertEqual(Decimal(summary["total"]), Decimal("60.00"))
        self.assertEqual(Decimal(summary["cash_in"]), Decimal("60.00"))

    def test_a_location_filter_outside_hers_is_forbidden(self):
        self.assertEqual(self._get(self.centro_user, "/api/sales/", location_id=self.nord.id).status_code, 403)
        self.assertEqual(self._get(self.centro_user, "/api/sales/register", location_id=self.nord.id).status_code, 403)
        # chi le vede tutte filtra per sede
        history = self._get(self.all_user, "/api/sales/", location_id=self.nord.id).json()
        self.assertEqual({s["id"] for s in history["items"]}, {self.sale_nord.id, self.sale_counter.id})

    def test_the_agenda_summary_follows_the_location(self):
        """Rilievo 33: con più sedi il riquadro incassi dell'agenda è quello della sede che si guarda."""
        summary = self._get(self.all_user, "/api/sales/today-summary", location_id=self.nord.id).json()
        self.assertEqual(Decimal(summary["total"]), Decimal("80.00"))   # Nord + al banco senza sede
        self.assertEqual(Decimal(summary["cash_in"]), Decimal("80.00"))
        res = self._get(self.centro_user, "/api/sales/today-summary", location_id=self.nord.id)
        self.assertEqual(res.status_code, 403)
        summary = self._get(self.centro_user, "/api/sales/today-summary", location_id=self.centro.id).json()
        self.assertEqual(Decimal(summary["total"]), Decimal("60.00"))

    def test_a_sale_of_the_other_location_does_not_exist_for_her(self):
        self.assertEqual(self._get(self.centro_user, f"/api/sales/{self.sale_nord.id}").status_code, 404)
        self.assertEqual(self._get(self.centro_user, f"/api/sales/{self.sale_centro.id}").status_code, 200)
        self.assertEqual(self._get(self.all_user, f"/api/sales/{self.sale_nord.id}").status_code, 200)

    def test_a_counter_sale_in_another_location_is_forbidden(self):
        body = {
            "blocks": [{"operator_id": None, "lines": [
                {"line_type": "product", "qty": 1, "unit_price": "5.00", "discount_pct": 0, "is_gift": False,
                 "product_id": None},
            ]}],
            "payments": [{"method": "cash", "amount": "5.00"}],
            "location_id": self.nord.id,
        }
        res = post_json(self.client, "/api/sales/pos", body, **bearer(self.centro_user, self.salon))
        self.assertEqual(res.status_code, 403)


class CounterSaleLocationTests(_TwoLocationsSetup, TestCase):
    """04-12 della revisione del 22/12/2026: chi vede solo il Centro vendeva al banco
    senza dire la sede, e la vendita entrava anche nella cassa di Nord."""

    def _pos(self, user, *, operator=None, location=None):
        body = {
            "blocks": [{"operator_id": operator.id if operator else None, "lines": [
                {"line_type": "service", "qty": 1, "unit_price": "5.00", "discount_pct": 0, "is_gift": False},
            ]}],
            "payments": [{"method": "cash", "amount": "5.00"}],
        }
        if location is not None:
            body["location_id"] = location.id
        return post_json(self.client, "/api/sales/pos", body, **bearer(user, self.salon))

    def test_it_is_the_one_of_her_location(self):
        res = self._pos(self.centro_user)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Sale.objects.get(pk=res.json()["id"]).location, self.centro)

    def test_with_two_locations_she_says_which(self):
        sud = Location.objects.create(salon=self.salon, name="Sud")
        self.centro_user.memberships.get().locations.add(sud)
        before = Sale.objects.count()
        res = self._pos(self.centro_user)
        self.assertEqual(res.status_code, 400)
        self.assertIn("Scegli la sede", res.json()["detail"])
        self.assertEqual(Sale.objects.count(), before)
        res = self._pos(self.centro_user, location=sud)
        self.assertEqual(Sale.objects.get(pk=res.json()["id"]).location, sud)
        # una delle due ha chiuso: resta quella aperta, senza doverla scegliere
        Location.objects.filter(pk=sud.pk).update(closed_at=timezone.now())
        res = self._pos(self.centro_user)
        self.assertEqual(Sale.objects.get(pk=res.json()["id"]).location, self.centro)

    def test_who_sees_every_location_sells_as_before(self):
        res = self._pos(self.all_user)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIsNone(Sale.objects.get(pk=res.json()["id"]).location)

    def test_the_stylist_must_be_of_a_location_she_sees(self):
        from apps.staff.models import Operator

        marta = Operator.objects.create(salon=self.salon, first_name="Marta", location=self.nord)
        giulia = Operator.objects.create(salon=self.salon, first_name="Giulia", location=self.centro)
        lia = Operator.objects.create(salon=self.salon, first_name="Lia")   # gira fra le sedi
        for operator, status in ((marta, 404), (giulia, 200), (lia, 200)):
            self.assertEqual(self._pos(self.centro_user, operator=operator).status_code, status, operator.first_name)
        self.assertEqual(self._pos(self.all_user, operator=marta).status_code, 200)


class CashMovementsLocationAccessTests(_TwoLocationsSetup, TestCase):
    """I movimenti di cassa del titolare seguono le sedi come i pagamenti.

    Senza, a chi vede solo il Centro il fondo cassa versato a Nord finiva
    nell'incassato e nell'elenco «Rettifiche» della sua cassa del giorno.
    """

    def setUp(self):
        super().setUp()
        from ..corrections import record_cash_movement

        owner = User.objects.create_user(email="titolare@parlour.it", password="x")
        self.m_nord = record_cash_movement(
            self.salon, amount="20.00", method="cash", reason="Fondo cassa Nord", location=self.nord, actor=owner
        )
        self.m_centro = record_cash_movement(
            self.salon, amount="7.00", method="cash", reason="Fondo cassa Centro", location=self.centro, actor=owner
        )
        self.m_none = record_cash_movement(
            self.salon, amount="-5.00", method="card", reason="Spesa senza sede", actor=owner
        )

    def test_without_locations_every_movement_counts_as_before(self):
        register = self._get(self.all_user, "/api/sales/register").json()
        self.assertEqual(Decimal(register["adjustments"]), Decimal("22.00"))
        self.assertEqual(
            {m["id"] for m in register["movements"]}, {self.m_nord.id, self.m_centro.id, self.m_none.id}
        )
        self.assertEqual(Decimal(register["cash_in"]), Decimal("152.00"))
        summary = self._get(self.all_user, "/api/sales/today-summary").json()
        self.assertEqual(Decimal(summary["adjustments"]), Decimal("22.00"))
        self.assertEqual(Decimal(summary["cash_in"]), Decimal("152.00"))

    def test_her_register_counts_her_movements_and_those_without_location(self):
        register = self._get(self.centro_user, "/api/sales/register").json()
        self.assertEqual({m["id"] for m in register["movements"]}, {self.m_centro.id, self.m_none.id})
        self.assertEqual(Decimal(register["adjustments"]), Decimal("2.00"))
        self.assertEqual(
            {k: Decimal(v) for k, v in register["adjustments_by_method"].items()},
            {"cash": Decimal("7.00"), "card": Decimal("-5.00")},
        )
        self.assertEqual(Decimal(register["cash_in"]), Decimal("62.00"))
        summary = self._get(self.centro_user, "/api/sales/today-summary").json()
        self.assertEqual(Decimal(summary["adjustments"]), Decimal("2.00"))
        self.assertEqual(Decimal(summary["cash_in"]), Decimal("62.00"))

    def test_the_location_filter_applies_to_the_movements_too(self):
        register = self._get(self.all_user, "/api/sales/register", location_id=self.nord.id).json()
        self.assertEqual({m["id"] for m in register["movements"]}, {self.m_nord.id, self.m_none.id})
        self.assertEqual(Decimal(register["adjustments"]), Decimal("15.00"))
        self.assertEqual(Decimal(register["cash_in"]), Decimal("95.00"))  # 70 Nord + 10 al banco + 15


class SettleInAnotherLocationTests(_TwoLocationsSetup, TestCase):
    """Un conto lasciato aperto a Nord si salda al Centro, e il denaro è nella cassa del Centro.

    La reception del Centro vedeva i 60 € da saldare di Nord, ma «Salda adesso»
    rispondeva 404; e se incassava chi vede tutte le sedi, i contanti presi al
    Centro finivano nella cassa di Nord (03-05 della revisione del 22/12/2026).
    """

    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.sale = self._sale("100.00", self.nord)
        Payment.objects.filter(sale=self.sale).update(amount="40.00")
        Sale.objects.filter(pk=self.sale.pk).update(amount_due="60.00")

    def _settle(self, user, *, amount="60.00", method="cash", location=None):
        body = {"payments": [{"method": method, "amount": amount}]}
        if location is not None:
            body["location_id"] = location.id
        return post_json(self.client, f"/api/sales/{self.sale.id}/settle", body, **bearer(user, self.salon))

    def _till(self, location, day=None):
        """La cassa di un giorno: i tre conti dell'incassato devono dire lo stesso numero."""
        day = day or self.today
        ids = {location.id} if location is not None else None
        summary = day_summary(self.salon, day, ids)
        register = day_register(self.salon, day, ids)
        totals = method_totals(self.salon, *day_bounds(day), ids)
        self.assertEqual(sum(register["by_method"].values()), summary["cash_in"])
        self.assertEqual(totals["cash_in"], summary["cash_in"])
        return summary

    def test_the_reception_settles_a_bill_of_the_other_location(self):
        res = self._settle(self.centro_user)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Decimal(res.json()["amount_due"]), Decimal("0.00"))
        self.assertEqual(self.sale.payments.latest("id").location, self.centro)

        centro, nord, everywhere = self._till(self.centro), self._till(self.nord), self._till(None)
        # Centro: 50 e 10 (senza sede) venduti lì, più i 60 del conto di Nord
        self.assertEqual((centro["total"], centro["settled"], centro["cash_in"]), (60, 60, 120))
        # Nord: il venduto resta tutto suo, i 60 non sono entrati nel suo cassetto
        self.assertEqual((nord["total"], nord["due_left"], nord["settled"], nord["cash_in"]), (180, 60, 0, 120))
        self.assertEqual((everywhere["due_left"], everywhere["settled"], everywhere["cash_in"]), (0, 0, 230))
        row = next(p for p in day_register(self.salon, self.today, {self.centro.id})["payments"] if p["location_id"])
        self.assertEqual((row["sale_id"], row["is_settlement"], row["amount"]), (self.sale.id, True, Decimal("60.00")))

    def test_a_bill_of_yesterday_leaves_the_till_of_yesterday_alone(self):
        yesterday = timezone.now() - dt.timedelta(days=1)
        Sale.objects.filter(pk=self.sale.pk).update(created_at=yesterday)
        Payment.objects.filter(sale=self.sale).update(created_at=yesterday)
        self.assertEqual(self._settle(self.centro_user, amount="25.00").status_code, 200)

        day = timezone.localdate(yesterday)
        nord = self._till(self.nord, day)
        self.assertEqual((nord["total"], nord["due_left"], nord["cash_in"]), (100, 60, 40))
        self.assertEqual(self._till(self.nord)["settled"], 0)
        self.assertEqual(self._till(self.centro)["settled"], 25)
        self.assertEqual(self._till(None)["settled"], 25)

    def test_who_sees_every_location_says_where_the_money_goes(self):
        self.assertEqual(self._settle(self.all_user, amount="10.00").status_code, 200)
        self.assertIsNone(self.sale.payments.latest("id").location, "senza dirlo, la sede della vendita")
        self.assertEqual(self._settle(self.all_user, amount="10.00", location=self.nord).status_code, 200)
        self.assertIsNone(self.sale.payments.latest("id").location)
        self.assertEqual(self._settle(self.all_user, amount="10.00", location=self.centro).status_code, 200)
        self.assertEqual(self.sale.payments.latest("id").location, self.centro)
        log = ActivityLog.objects.filter(type="sale.settled").latest("id")
        self.assertEqual(log.location, self.centro)
        self.assertIn(f"del conto #{self.sale.id} di Nord, restano € 30.00", log.summary)

    def test_the_till_must_be_one_of_hers(self):
        self.assertEqual(self._settle(self.centro_user, location=self.nord).status_code, 403)
        # con due sedi sue, e nessuna è quella del conto, non si può indovinare
        self.centro_user.memberships.get().locations.add(Location.objects.create(salon=self.salon, name="Sud"))
        res = self._settle(self.centro_user)
        self.assertEqual(res.status_code, 422)
        self.assertIn("scegli in quale sede", res.json()["detail"])
        self.assertEqual(self._settle(self.centro_user, location=self.centro).status_code, 200)

    def test_a_bill_without_a_location_enters_the_till_of_who_cashes_it(self):
        """Una vendita di prima delle sedi sta nella cassa di tutte; i 60 € presi al Centro no (04-12)."""
        Sale.objects.filter(pk=self.sale.pk).update(location=None)
        nord_before, centro_before = self._till(self.nord)["cash_in"], self._till(self.centro)["cash_in"]
        self.assertEqual(self._settle(self.centro_user).status_code, 200)
        self.assertEqual(self.sale.payments.latest("id").location, self.centro)
        self.assertEqual(self._till(self.centro)["cash_in"], centro_before + 60)
        self.assertEqual(self._till(self.nord)["cash_in"], nord_before)
        self.assertEqual(self._till(None)["cash_in"], 230)
        # chi le vede tutte salda come prima: nella cassa di tutte
        Payment.objects.filter(pk=self.sale.payments.latest("id").pk).delete()
        Sale.objects.filter(pk=self.sale.pk).update(amount_due="60.00")
        self.assertEqual(self._settle(self.all_user).status_code, 200)
        self.assertIsNone(self.sale.payments.latest("id").location)

    def test_the_bill_of_a_closed_location_is_paid_in_the_open_one(self):
        Location.objects.filter(pk=self.nord.pk).update(closed_at=timezone.now())
        self.assertEqual(self._settle(self.all_user).status_code, 200)
        self.assertEqual(self.sale.payments.latest("id").location, self.centro)

    def test_a_correction_never_moves_the_money_to_another_till(self):
        self.assertEqual(self._settle(self.centro_user).status_code, 200)
        owner = User.objects.create_user(email="titolare@parlour.it", password="x")
        Membership.objects.create(user=owner, salon=self.salon, is_owner=True)
        there = self.sale.payments.latest("id")

        def correct(**body):
            url = f"/api/sales/{self.sale.id}/correct-payments"
            return post_json(self.client, url, {"reason": "Era carta", **body}, **bearer(owner, self.salon))

        res = correct(payments=[{"method": "card", "amount": "100.00"}])
        self.assertEqual(res.status_code, 422)
        self.assertIn("sedi diverse", res.json()["detail"])
        res = correct(payment_ids=[there.id], payments=[
            {"method": "card", "amount": "35.00"}, {"method": "cash", "amount": "25.00"},
        ])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self._till(self.centro)["cash_in"], 120)
        self.assertEqual(self._till(self.nord)["cash_in"], 120)
