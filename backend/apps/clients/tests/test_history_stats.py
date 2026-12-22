"""Storico, visite e spesa della cliente, e i permessi che servono a leggerli.

client_facts e client_stats (senza vendite né appuntamenti degradano a 0/[]
senza eccezioni), gli appuntamenti e lo storico con note, schede e incassi,
il costo in query dello storico.
"""

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

from django.test import TestCase
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.models import Salon
from common.testing import aware, bearer, post_json, staff_context

from ..api import client_history, get_client, list_client_appointments, list_notes, list_sheets
from ..models import Client, ClientCategory, ClientNote, TechnicalSheet
from ..services import client_facts, client_stats
from .base import ClientsTestCase, _staff_http


class ClientFactsTests(ClientsTestCase):
    """client_facts deve degradare a 0/[] senza eccezioni quando sales/agenda
    non sono installate (come in questo ambiente di sviluppo/test)."""

    def test_client_facts_minimal_data_no_exceptions(self):
        # 80 scritto a mano nella colonna non conta: senza no-show né
        # annullamenti tardivi l'affidabilità calcolata è 100.
        client = self.make_client(reliability=80, deposit_always=True)
        facts = client_facts(client)
        self.assertEqual(
            facts,
            {
                "reliability": 100,
                "categories": [],
                "total_spent": Decimal("0"),
                "visits": 0,
                "noshow_count": 0,
                "latecancel_count": 0,
                "deposit_always": True,
            },
        )

    def test_client_facts_includes_category_names(self):
        client = self.make_client()
        cat = ClientCategory.objects.create(salon=self.salon, name="VIP")
        client.categories.add(cat)
        facts = client_facts(client)
        self.assertEqual(facts["categories"], ["VIP"])

    def test_client_stats_degrades_to_zero_without_sales_app(self):
        client = self.make_client()
        stats = client_stats(client)
        self.assertEqual(stats, {"visits": 0, "total_spent": Decimal("0"), "last_visit": None})


class ClientAppointmentsApiTests(TestCase):
    """GET /api/clients/{id}/appointments: storico appuntamenti del cliente (staff)."""

    def setUp(self):
        from apps.accounts.models import Membership, Role, User
        from apps.staff.models import Operator

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        user = User.objects.create_user(email="sole@theparlour.it", password="theparlour")
        role = Role.objects.create(salon=self.salon, name="Manager di prova", scopes=["agenda"])
        Membership.objects.create(user=user, salon=self.salon, role=role, is_owner=True)
        self.auth = bearer(user, self.salon)

        self.operator = Operator.objects.create(
            salon=self.salon, first_name="Giulia", last_name="Bianchi", color="#AACCEE"
        )
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", last_name="Ricci", phone="+391112223333"
        )

    def _appointment(self, client, start):
        from apps.agenda.models import Appointment

        return Appointment.objects.create(
            salon=self.salon, client=client, operator=self.operator, start=start
        )

    def test_returns_past_and_future_ordered_by_start(self):
        past = self._appointment(self.client_obj, timezone.now() - dt.timedelta(days=10))
        future = self._appointment(self.client_obj, timezone.now() + dt.timedelta(days=5))
        resp = self.client.get(
            f"/api/clients/{self.client_obj.id}/appointments", **self.auth
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = [a["id"] for a in resp.json()]
        self.assertEqual(ids, [past.id, future.id])

    def test_only_returns_appointments_of_that_client(self):
        other_client = Client.objects.create(
            salon=self.salon, first_name="Altra", last_name="Persona", phone="+399998887777"
        )
        mine = self._appointment(self.client_obj, timezone.now())
        self._appointment(other_client, timezone.now())
        resp = self.client.get(
            f"/api/clients/{self.client_obj.id}/appointments", **self.auth
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([a["id"] for a in resp.json()], [mine.id])

    def test_unknown_client_404(self):
        resp = self.client.get("/api/clients/999999/appointments", **self.auth)
        self.assertEqual(resp.status_code, 404)

    def test_client_of_other_salon_404(self):
        """Isolamento multi-tenant: un cliente di un altro salone non è raggiungibile."""
        other_salon = Salon.objects.create(name="Altro", slug="altro")
        foreign_client = Client.objects.create(
            salon=other_salon, first_name="Estranea", last_name="Cliente", phone="+390001112222"
        )
        resp = self.client.get(
            f"/api/clients/{foreign_client.id}/appointments", **self.auth
        )
        self.assertEqual(resp.status_code, 404)


class ClientHistoryApiTests(TestCase):
    def setUp(self):
        from apps.staff.models import Operator

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.user, self.auth = _staff_http(self.salon, ["clients", "agenda"])
        self.operator = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="Bianchi")
        self.client_obj = Client.objects.create(salon=self.salon, first_name="Sofia", phone="+391112223333")

    def test_history_groups_notes_and_sheets_under_the_visit(self):
        from apps.agenda.models import Appointment

        now = timezone.now()
        # Chiusa: lo storico conta le visite come la scheda (giorni con una
        # visita chiusa), non ogni appuntamento passato.
        past = Appointment.objects.create(salon=self.salon, client=self.client_obj, operator=self.operator, start=now - dt.timedelta(days=10), status="closed")
        future = Appointment.objects.create(salon=self.salon, client=self.client_obj, operator=self.operator, start=now + dt.timedelta(days=3))
        ClientNote.objects.create(client=self.client_obj, appointment=past, text="Nota di trattamento", author=self.user)
        ClientNote.objects.create(client=self.client_obj, text="Nota libera")
        TechnicalSheet.objects.create(client=self.client_obj, appointment=past, category="nail", treatment="Gel")

        res = self.client.get(f"/api/clients/{self.client_obj.id}/history", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        kinds = [e["kind"] for e in data["entries"]]
        self.assertEqual(kinds.count("visit"), 2)
        self.assertEqual(kinds.count("note"), 1)  # solo quella non legata a una visita
        self.assertEqual(kinds.count("sheet"), 0)  # la scheda sta dentro la visita
        visits = [e for e in data["entries"] if e["kind"] == "visit"]
        self.assertTrue(visits[0]["upcoming"])
        self.assertEqual(visits[0]["appointment"]["id"], future.id)
        past_entry = visits[1]
        self.assertEqual(len(past_entry["notes"]), 1)
        self.assertEqual(past_entry["notes"][0]["author_name"], self.user.email)
        self.assertEqual(len(past_entry["sheets"]), 1)
        self.assertEqual(past_entry["operator_name"], "Giulia Bianchi")
        self.assertEqual(data["counts"], {"visits": 1, "upcoming": 1, "notes": 2, "sheets": 1, "sales": 0})
        # la scheda conta quelle ancora da fare: l'archiviazione non le disdice, e lo dice prima
        card = self.client.get(f"/api/clients/{self.client_obj.id}", **self.auth).json()
        self.assertEqual(card["upcoming_visits"], 1)

    def test_history_of_other_salon_client_is_404(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        foreign = Client.objects.create(salon=other, first_name="X", phone="+39999")
        res = self.client.get(f"/api/clients/{foreign.id}/history", **self.auth)
        self.assertEqual(res.status_code, 404)


class SensitiveReadsNeedTheClientsScopeTests(TestCase):
    """Storico, note e schede tecniche sono i dati più delicati del gestionale:
    leggerli richiede il permesso «clienti», non il solo accesso allo staff."""

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", last_name="Ricci", phone="+393331112222"
        )
        no_scope = staff_context(self.salon)
        self.request = SimpleNamespace(auth=no_scope)

    def test_history_notes_sheets_and_appointments_are_refused(self):
        from ..api import client_history

        # list_client_appointments non lo chiedeva: le visite di una persona
        # sono un dato della sua scheda, non dell'agenda del giorno, e da lì si
        # leggevano nomi, servizi e importi senza il permesso «clienti».
        for view in (client_history, list_notes, list_sheets, list_client_appointments):
            with self.assertRaises(HttpError) as caught:
                view(self.request, self.client_obj.id)
            self.assertEqual(caught.exception.status_code, 403, view.__name__)

    def test_the_owner_still_reads_everything(self):
        from ..api import client_history

        owner = SimpleNamespace(auth=staff_context(self.salon, is_owner=True))
        self.assertEqual(list_notes(owner, self.client_obj.id), [])
        self.assertEqual(list(list_sheets(owner, self.client_obj.id)), [])
        self.assertEqual(list_client_appointments(owner, self.client_obj.id), [])
        self.assertIn("entries", client_history(owner, self.client_obj.id))


class SalesFiguresNeedTheSalesScopeTests(TestCase):
    """Spesa totale e incassi di ogni visita sono dati di cassa: si leggono con
    il permesso «vendite», come la lista degli incassi (che a questi ruoli è
    già preclusa)."""

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", phone="+393331112222"
        )
        from apps.sales.models import Sale

        Sale.objects.create(salon=self.salon, client=self.client_obj, kind="pos", total=Decimal("80"))

    def _ctx(self, scopes):
        return SimpleNamespace(auth=staff_context(self.salon, scopes))

    def test_without_the_sales_scope_the_figures_are_zero(self):
        detail = get_client(self._ctx({"clients"}), self.client_obj.id)
        self.assertEqual(detail.total_spent, Decimal("0"))
        self.assertEqual(detail.visits, 0)
        self.assertIsNone(detail.last_visit)
        # Zero e «non ti e permesso vedere» devono restare distinguibili: senza
        # questo flag l'interfaccia mostrava «0 visite - 0 EUR spesi» e una
        # cliente storica sembrava alla prima visita, con il rischio che
        # l'operatrice le chiedesse la caparra riservata alle nuove.
        self.assertTrue(detail.stats_hidden)

    def test_with_the_sales_scope_the_figures_are_there(self):
        detail = get_client(self._ctx({"clients", "sales"}), self.client_obj.id)
        self.assertEqual(detail.total_spent, Decimal("80"))
        self.assertEqual(detail.visits, 1)
        self.assertFalse(detail.stats_hidden)

    def test_the_owner_sees_the_figures_without_the_scope(self):
        ctx = SimpleNamespace(auth=staff_context(self.salon, is_owner=True))
        detail = get_client(ctx, self.client_obj.id)
        self.assertEqual(detail.total_spent, Decimal("80"))
        self.assertFalse(detail.stats_hidden)

    def test_the_history_hides_the_takings_too(self):
        from ..api import client_history

        data = client_history(self._ctx({"clients"}), self.client_obj.id)
        self.assertEqual(data["counts"]["sales"], 0)
        self.assertEqual([e for e in data["entries"] if e["kind"] == "sale"], [])
        full = client_history(self._ctx({"clients", "sales"}), self.client_obj.id)
        self.assertEqual(full["counts"]["sales"], 1)


class ClientStatsOnRealSalesTests(TestCase):
    """client_stats su dati veri: finora era testata solo senza nessuna vendita."""

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", phone="+393331112222"
        )

    def _sale(self, total, line_types):
        from apps.sales.models import Sale, SaleLine

        sale = Sale.objects.create(
            salon=self.salon, client=self.client_obj, kind="pos", total=Decimal(total)
        )
        for line_type in line_types:
            SaleLine.objects.create(
                sale=sale, line_type=line_type, qty=1, unit_price=Decimal(total), amount=Decimal(total)
            )
        return sale

    def test_visits_and_total_spent_add_up(self):
        from apps.sales.models import Sale

        earlier = self._sale("40", ["service"])
        Sale.objects.filter(pk=earlier.pk).update(created_at=timezone.now() - dt.timedelta(days=3))
        self._sale("25", ["product"])
        stats = client_stats(self.client_obj)
        self.assertEqual(stats["visits"], 2)
        self.assertEqual(stats["total_spent"], Decimal("65"))
        self.assertIsNotNone(stats["last_visit"])

    def test_two_purchases_on_the_same_day_are_one_visit(self):
        from apps.sales.models import Sale

        today = timezone.localdate()
        for hour, sale in ((10, self._sale("40", ["service"])), (17, self._sale("25", ["product"]))):
            Sale.objects.filter(pk=sale.pk).update(created_at=aware(today, hour))
        stats = client_stats(self.client_obj)
        self.assertEqual((stats["visits"], stats["total_spent"]), (1, Decimal("65")))
        self.assertEqual(stats["last_visit"], aware(today, 17))

    def test_a_package_bought_at_the_counter_is_not_a_visit(self):
        """Le visite saranno le sedute del pacchetto, non il giorno dell'acquisto."""
        self._sale("300", ["package"])
        self._sale("80", ["package", "gift_card"])
        stats = client_stats(self.client_obj)
        self.assertEqual((stats["visits"], stats["total_spent"]), (0, Decimal("380")))
        self.assertIsNone(stats["last_visit"])

    def test_a_gift_card_bought_at_the_counter_is_not_a_visit(self):
        """Chi regala un buono non si è seduto in poltrona. Contarlo gonfiava
        le visite e con esse le regole caparra («sotto le N visite chiedi la
        caparra»), che vedevano come abituale chi non era mai passata.
        L'incasso però resta: quei soldi il salone li ha presi."""
        self._sale("50", ["gift_card"])
        stats = client_stats(self.client_obj)
        self.assertEqual(stats["visits"], 0)
        self.assertEqual(stats["total_spent"], Decimal("50"))

    def test_a_visit_paid_together_with_a_gift_card_still_counts(self):
        self._sale("70", ["service", "gift_card"])
        self.assertEqual(client_stats(self.client_obj)["visits"], 1)

    def test_an_online_order_is_not_a_visit(self):
        """L'ordine del negozio online è una vendita senza appuntamento, ma la
        cliente l'ha pagato da casa: contarlo come visita le toglieva il segno
        «Nuova» e la caparra «Prima visita» prima ancora che venisse. La spesa
        resta: quei soldi il salone li ha presi."""
        from apps.shop.models import ShopOrder

        sale = self._sale("25", ["product"])
        ShopOrder.objects.create(
            salon=self.salon, client=self.client_obj, number=1, status="paid",
            subtotal=Decimal("25"), total=Decimal("25"), sale=sale,
        )
        stats = client_stats(self.client_obj)
        self.assertEqual((stats["visits"], stats["total_spent"]), (0, Decimal("25")))
        self.assertIsNone(stats["last_visit"])
        # lo stesso prodotto comprato al banco resta una visita, come prima
        self._sale("25", ["product"])
        self.assertEqual(client_stats(self.client_obj)["visits"], 1)


class ClientHistoryQueryCountTests(TestCase):
    """Lo storico non deve costare di più man mano che la cliente torna."""

    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.ctx = SimpleNamespace(auth=staff_context(self.salon, {"clients"}, is_owner=True))
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", phone="+393331112222"
        )
        from apps.staff.models import Operator

        self.operator = Operator.objects.create(
            salon=self.salon, first_name="Giulia", last_name="Bianchi"
        )

    def _appointments(self, how_many):
        from apps.agenda.models import Appointment

        for i in range(how_many):
            Appointment.objects.create(
                salon=self.salon,
                client=self.client_obj,
                operator=self.operator,
                start=timezone.now() - dt.timedelta(days=i + 1),
            )

    def _queries(self, view, how_many):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self._appointments(how_many)
        with CaptureQueriesContext(connection) as captured:
            view(self.ctx, self.client_obj.id)
        return len(captured)

    def test_the_cost_does_not_grow_with_the_number_of_visits(self):
        """_appointment_out senza indice regali interrogava le gift card una
        volta per appuntamento, e `salon` non era in select_related: due query
        in più a visita, oltre 160 per una cliente con 80 visite."""
        from ..api import client_history

        for view in (list_client_appointments, client_history):
            with self.subTest(view=view.__name__):
                first = self._queries(view, 1)
                grown = self._queries(view, 6)
                self.assertEqual(grown, first, f"{view.__name__}: query in più per ogni visita")


# ---------------------------------------------------------------------------
# Caccia 22/09 — visite e spesa della cliente, storico con la caparra.
#
# 05-05 + 06-01 + 14-03 (lato clienti): la vendita-caparra e l'addebito no-show
# sono vendite, e `client_stats` le contava come visite e come spesa; nello
# storico la caparra compariva come «Vendita al banco». 06-05 + 17-04 (C5): lo
# storico senza permesso «vendite» deve dire che gli incassi sono nascosti.
# ---------------------------------------------------------------------------


def _request(salon, scopes=("clients", "sales")):
    return SimpleNamespace(auth=staff_context(salon, scopes))


class _Base(TestCase):
    def setUp(self):
        from apps.staff.models import Operator

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Anna", last_name="Verdi", phone="+393331112233"
        )
        self.operator = Operator.objects.create(salon=self.salon, first_name="Sofia", last_name="Ricci")

    def appointment(self, days=-1, **kw):
        from apps.agenda.models import Appointment

        defaults = dict(
            salon=self.salon,
            client=self.client_obj,
            operator=self.operator,
            start=timezone.now() + dt.timedelta(days=days),
            status="closed",
        )
        defaults.update(kw)
        return Appointment.objects.create(**defaults)

    def checkout(self, appointment, total, deducted="0"):
        from apps.sales.models import Payment, Sale, SaleLine

        total, deducted = Decimal(total), Decimal(deducted)
        sale = Sale.objects.create(
            salon=self.salon, kind="checkout", client=self.client_obj,
            appointment=appointment, total=total, deposit_deducted=deducted,
        )
        SaleLine.objects.create(sale=sale, line_type="service", qty=1, unit_price=total, amount=total)
        Payment.objects.create(sale=sale, method="cash", amount=total - deducted)
        return sale

    def counter_sale(self, total, line_type="product"):
        from apps.sales.models import Sale, SaleLine

        sale = Sale.objects.create(
            salon=self.salon, kind="pos", client=self.client_obj, total=Decimal(total)
        )
        SaleLine.objects.create(
            sale=sale, line_type=line_type, qty=1, unit_price=Decimal(total), amount=Decimal(total)
        )
        return sale

    def paid_deposit(self, appointment, amount="30"):
        from apps.sales.services import record_deposit_cashed

        appointment.deposit_status = "paid"
        appointment.deposit_amount = Decimal(amount)
        appointment.save(update_fields=["deposit_status", "deposit_amount"])
        sale = record_deposit_cashed(self.salon, appointment, method="card")
        self.assertIsNotNone(sale)
        return sale


class DepositAndNoShowAreNotVisitsTests(_Base):
    def test_deposit_then_checkout_is_one_visit_and_the_bill_once(self):
        appt = self.appointment()
        self.paid_deposit(appt)
        self.checkout(appt, "100", deducted="30")
        stats = client_stats(self.client_obj)
        self.assertEqual(stats["visits"], 1)
        self.assertEqual(stats["total_spent"], Decimal("100"))

    def test_a_paid_deposit_before_the_visit_is_not_a_visit(self):
        appt = self.appointment(days=5, status="confirmed")
        self.paid_deposit(appt)
        stats = client_stats(self.client_obj)
        self.assertEqual(stats["visits"], 0)
        self.assertEqual(stats["total_spent"], Decimal("0"))
        # L'ultima visita non diventa il giorno in cui è arrivata la caparra.
        self.assertIsNone(stats["last_visit"])

    def test_the_deposit_of_a_cancelled_booking_is_not_a_visit(self):
        appt = self.appointment(days=3, status="confirmed")
        self.paid_deposit(appt)
        appt.status = "cancelled"
        appt.save(update_fields=["status"])
        stats = client_stats(self.client_obj)
        self.assertEqual((stats["visits"], stats["total_spent"]), (0, Decimal("0")))

    def test_a_no_show_charge_is_neither_a_visit_nor_spending(self):
        from apps.sales.services import record_no_show_charge

        appt = self.appointment(status="no_show")
        self.assertIsNotNone(record_no_show_charge(self.salon, appt, amount=Decimal("40")))
        stats = client_stats(self.client_obj)
        self.assertEqual(stats["visits"], 0)
        self.assertEqual(stats["total_spent"], Decimal("0"))
        self.assertEqual(client_facts(self.client_obj)["noshow_count"], 1)

    def test_the_first_visit_deposit_rule_still_asks_until_she_has_come(self):
        """La regola rapida «Prima visita» (visite < 1): dopo la prima caparra
        pagata smetteva di chiederla, anche se la cliente non era mai venuta."""
        from apps.agenda.services.deposits import compute_deposit
        from apps.core.models import DepositRule

        DepositRule.objects.create(
            salon=self.salon, name="Prima visita", amount_type="pct", amount=Decimal("30"),
            conditions={"op": "and", "rules": [{"field": "visits", "cmp": "lt", "value": 1}]},
        )
        first = self.appointment(days=5, status="confirmed")
        self.paid_deposit(first)
        self.assertEqual(compute_deposit(self.salon, self.client_obj, Decimal("100")), Decimal("30.00"))
        # Dopo la visita vera (conto chiuso) la caparra non si chiede più.
        first.status = "closed"
        first.start = timezone.now() - dt.timedelta(hours=2)
        first.save(update_fields=["status", "start"])
        self.checkout(first, "100", deducted="30")
        self.assertEqual(compute_deposit(self.salon, self.client_obj, Decimal("100")), Decimal("0"))

    def test_closed_visits_and_counter_purchases_both_count(self):
        visit = self.appointment(days=-10)
        self.checkout(visit, "80")
        # Una visita chiusa arrivata da Yourang non ha vendita: è una visita lo stesso.
        synced = self.appointment(days=-3)
        self.counter_sale("25")
        self.counter_sale("50", line_type="gift_card")  # buono regalato: incasso, non visita
        stats = client_stats(self.client_obj)
        self.assertEqual(stats["visits"], 3)
        self.assertEqual(stats["total_spent"], Decimal("155"))
        self.assertIsNotNone(stats["last_visit"])
        self.assertGreaterEqual(stats["last_visit"], synced.start)

    def test_last_visit_is_the_visit_not_the_later_deposit(self):
        visit = self.appointment(days=-20)
        self.checkout(visit, "60")
        upcoming = self.appointment(days=4, status="confirmed")
        self.paid_deposit(upcoming)
        stats = client_stats(self.client_obj)
        self.assertEqual(stats["last_visit"], visit.start)

    def test_the_client_card_shows_the_corrected_figures(self):
        appt = self.appointment()
        self.paid_deposit(appt)
        self.checkout(appt, "100", deducted="30")
        detail = get_client(_request(self.salon), self.client_obj.id)
        self.assertEqual((detail.visits, detail.total_spent), (1, Decimal("100")))


class SpentIsMoneyTests(_Base):
    """07-02 della revisione del 22/12/2026: «speso» è il denaro dato al salone."""

    def paid_with_card(self, amount, *, days=-1, cash="0", written_off="0"):
        """Una visita chiusa pagata con una carta (e, se serve, un resto in contanti)."""
        from apps.sales.models import Payment, Sale

        total = Decimal(amount) + Decimal(cash) + Decimal(written_off)
        sale = self.checkout(self.appointment(days=days), str(total))
        sale.payments.all().delete()
        Payment.objects.create(sale=sale, method="gift_card", amount=Decimal(amount))
        if Decimal(cash):
            Payment.objects.create(sale=sale, method="cash", amount=Decimal(cash))
        Sale.objects.filter(pk=sale.pk).update(written_off=Decimal(written_off))
        return sale

    def spent(self):
        return client_stats(self.client_obj)["total_spent"]

    def test_a_package_counts_when_it_is_bought_not_again_at_each_session(self):
        self.counter_sale("450", line_type="package")
        for week in range(1, 11):
            self.paid_with_card("45", days=-7 * week)
        self.assertEqual((client_stats(self.client_obj)["visits"], self.spent()), (10, Decimal("450")))

    def test_the_part_paid_in_money_still_counts(self):
        self.counter_sale("300", line_type="gift_card")
        self.paid_with_card("300", cash="20")
        self.assertEqual(self.spent(), Decimal("320"))

    def test_a_card_received_as_a_present_is_not_her_money(self):
        self.paid_with_card("50")
        self.assertEqual(self.spent(), Decimal("0"))

    def test_what_the_salon_waives_is_not_spent_but_what_is_owed_is(self):
        from apps.sales.models import Sale

        self.paid_with_card("0", cash="80", written_off="20")
        self.assertEqual(self.spent(), Decimal("80"))
        owed = self.checkout(self.appointment(days=-3), "60")
        owed.payments.update(amount=Decimal("40"))
        Sale.objects.filter(pk=owed.pk).update(amount_due=Decimal("20"))
        self.assertEqual(self.spent(), Decimal("140"))

    def test_the_deposit_rule_reads_the_money(self):
        from apps.agenda.services.deposits import compute_deposit
        from apps.core.models import DepositRule

        DepositRule.objects.create(
            salon=self.salon, name="Speso sotto 500", amount_type="pct", amount=Decimal("30"),
            conditions={"op": "and", "rules": [{"field": "total_spent", "cmp": "lt", "value": 500}]},
        )
        self.counter_sale("300", line_type="gift_card")
        self.paid_with_card("300")
        self.assertEqual(compute_deposit(self.salon, self.client_obj, Decimal("100")), Decimal("30.00"))


class HistoryDepositTests(_Base):
    def test_the_deposit_sale_belongs_to_its_visit(self):
        appt = self.appointment()
        deposit = self.paid_deposit(appt)
        sale = self.checkout(appt, "100", deducted="30")
        data = client_history(_request(self.salon), self.client_obj.id)
        kinds = [e["kind"] for e in data["entries"]]
        self.assertNotIn("sale", kinds)  # nessuna finta «Vendita al banco»
        visit = next(e for e in data["entries"] if e["kind"] == "visit")
        self.assertEqual(visit["sale"]["id"], sale.id)
        self.assertEqual(visit["deposit_sale"]["id"], deposit.id)
        self.assertEqual(data["counts"]["sales"], 1)

    def test_a_deposit_for_an_upcoming_visit_waits_in_that_visit(self):
        appt = self.appointment(days=3, status="confirmed")
        deposit = self.paid_deposit(appt)
        data = client_history(_request(self.salon), self.client_obj.id)
        visit = next(e for e in data["entries"] if e["kind"] == "visit")
        self.assertTrue(visit["upcoming"])
        self.assertIsNone(visit["sale"])
        self.assertEqual(visit["deposit_sale"]["id"], deposit.id)
        self.assertEqual([e for e in data["entries"] if e["kind"] == "sale"], [])

    def test_a_real_counter_sale_is_still_listed(self):
        sale = self.counter_sale("25")
        data = client_history(_request(self.salon), self.client_obj.id)
        self.assertEqual([e["sale"]["id"] for e in data["entries"] if e["kind"] == "sale"], [sale.id])


class HistorySalesHiddenTests(_Base):
    """C5: `sales_hidden` distingue «incasso nascosto» da «non incassato»."""

    def test_without_the_sales_scope_the_history_says_so(self):
        appt = self.appointment()
        self.checkout(appt, "50")
        data = client_history(_request(self.salon, scopes=("clients", "agenda")), self.client_obj.id)
        self.assertTrue(data["sales_hidden"])
        visit = next(e for e in data["entries"] if e["kind"] == "visit")
        self.assertIsNone(visit["sale"])
        self.assertIsNone(visit["deposit_sale"])

    def test_with_the_sales_scope_nothing_is_hidden(self):
        appt = self.appointment()
        self.checkout(appt, "50")
        data = client_history(_request(self.salon), self.client_obj.id)
        self.assertFalse(data["sales_hidden"])
        self.assertIsNotNone(next(e for e in data["entries"] if e["kind"] == "visit")["sale"])

    def test_the_owner_sees_the_sales(self):
        owner = SimpleNamespace(auth=staff_context(self.salon, is_owner=True))
        data = client_history(owner, self.client_obj.id)
        self.assertFalse(data["sales_hidden"])


class VisitsAreDaysTests(_Base):
    """Le visite si contano per GIORNO (nel fuso del salone), non per appuntamento.

    In un salone arrivato da un altro gestionale due visite in contemporanea
    (mani e piedi con due operatrici) erano due visite: «Visite 2» per un
    pomeriggio, e le regole caparra («sotto le 3 visite») la davano per abituale.
    """

    def setUp(self):
        super().setUp()
        from apps.staff.models import Operator

        self.other_operator = Operator.objects.create(salon=self.salon, first_name="Bea", last_name="Neri")
        self.day = timezone.localdate() - dt.timedelta(days=5)

    def test_two_visits_at_the_same_time_are_one(self):
        hands = self.appointment(start=aware(self.day, 10))
        feet = self.appointment(start=aware(self.day, 10), operator=self.other_operator)
        self.checkout(hands, "40")
        self.checkout(feet, "35")
        stats = client_stats(self.client_obj)
        self.assertEqual((stats["visits"], stats["total_spent"]), (1, Decimal("75")))

    def test_a_visit_and_a_purchase_on_the_same_day_are_one(self):
        from apps.sales.models import Sale

        self.appointment(start=aware(self.day, 10))
        sale = self.counter_sale("25")
        Sale.objects.filter(pk=sale.pk).update(created_at=aware(self.day, 12))
        stats = client_stats(self.client_obj)
        self.assertEqual(stats["visits"], 1)
        self.assertEqual(stats["last_visit"], aware(self.day, 12))

    def test_different_days_add_up(self):
        self.appointment(start=aware(self.day, 10))
        self.appointment(start=aware(self.day - dt.timedelta(days=30), 10))
        self.assertEqual(client_stats(self.client_obj)["visits"], 2)

    def test_the_salon_day_not_the_utc_day(self):
        """Le 00:30 del giorno dopo sono un altro giorno per il salone, anche se in UTC è lo stesso."""
        self.appointment(start=aware(self.day, 22))
        self.appointment(start=aware(self.day + dt.timedelta(days=1), 0, 30))
        self.assertEqual(client_stats(self.client_obj)["visits"], 2)

    def test_the_history_counts_the_same_days(self):
        hands = self.appointment(start=aware(self.day, 10))
        self.appointment(start=aware(self.day, 10), operator=self.other_operator)
        self.checkout(hands, "40")
        # annullate e saltate sono nello storico, ma visite non sono
        self.appointment(start=aware(self.day - dt.timedelta(days=2), 10), status="cancelled")
        self.appointment(start=aware(self.day - dt.timedelta(days=3), 10), status="no_show")
        self.counter_sale("25")  # oggi
        full = client_history(_request(self.salon), self.client_obj.id)
        self.assertEqual(full["counts"]["visits"], 2)
        self.assertEqual(full["counts"]["visits"], client_stats(self.client_obj)["visits"])
        # Senza «vendite» il passaggio al banco non si vede, e non si conta.
        hidden = client_history(_request(self.salon, scopes=("clients",)), self.client_obj.id)
        self.assertEqual(hidden["counts"]["visits"], 1)


class HistoryPaymentsTests(_Base):
    """Lo storico dice di ogni visita come è stata pagata e se ha lo scontrino."""

    def test_the_visit_shows_its_lines_payments_and_receipt(self):
        appt = self.appointment()
        sale = self.checkout(appt, "80")
        sale.receipt_issued = False
        sale.save(update_fields=["receipt_issued"])
        counter = self.counter_sale("25")
        data = client_history(_request(self.salon), self.client_obj.id)
        visit = next(e for e in data["entries"] if e["kind"] == "visit")
        self.assertFalse(visit["sale"]["receipt_issued"])
        self.assertEqual([(p["method"], p["amount"]) for p in visit["sale"]["payments"]], [("cash", Decimal("80"))])
        self.assertEqual([line["line_type"] for line in visit["sale"]["lines"]], ["service"])
        pos = next(e for e in data["entries"] if e["kind"] == "sale")
        self.assertEqual(pos["sale"]["id"], counter.id)
        self.assertTrue(pos["sale"]["receipt_issued"])
        self.assertEqual([line["line_type"] for line in pos["sale"]["lines"]], ["product"])


class HistoryAcrossLocationsTests(_Base):
    """Chi vede solo il Centro e apre la scheda di una cliente che va anche a Nord.

    La visita e la vendita di Nord aperte per id rispondono 404; dalla scheda
    uscivano intere, con nota interna, importo e metodo di pagamento (04-04
    della revisione del 22/12/2026).
    """

    def setUp(self):
        from apps.accounts.models import Membership
        from apps.agenda.models import AppointmentService
        from apps.catalog.models import Service, ServiceCategory
        from apps.core.models import Location

        super().setUp()
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.nord = Location.objects.create(salon=self.salon, name="Nord")
        self.here = self.appointment(days=-3, location=self.centro, note="nota di Centro")
        self.there = self.appointment(
            days=-2, location=self.nord, note="nota interna di Nord", client_note="porto la bimba",
        )
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Mani")
        gel = Service.objects.create(
            salon=self.salon, category=category, name_it="Gel", duration_min=60, price=Decimal("70"),
        )
        for visit in (self.here, self.there):
            AppointmentService.objects.create(
                appointment=visit, service=gel, operator=self.operator, duration_min=60, price=Decimal("70"),
            )
        self.user, self.auth = _staff_http(self.salon, ["clients", "sales", "agenda"])
        self.member = Membership.objects.get(user=self.user)
        self.member.locations.set([self.centro])

    def history(self):
        res = self.client.get(f"/api/clients/{self.client_obj.id}/history", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def visit(self, data, appointment):
        return next(
            e for e in data["entries"] if e["kind"] == "visit" and e["appointment"]["id"] == appointment.id
        )

    def test_a_visit_elsewhere_says_when_what_who_and_where_only(self):
        self.checkout(self.there, "70")
        self.checkout(self.here, "70")
        data = self.history()
        row = self.visit(data, self.there)
        self.assertTrue(row["elsewhere"])
        self.assertEqual(
            set(row["appointment"]),
            {"id", "location_id", "location_name", "start", "end", "status", "total_duration_min", "items"},
        )
        self.assertEqual(row["appointment"]["location_name"], "Nord")
        self.assertEqual(
            row["appointment"]["items"],
            [{
                "id": self.there.items.get().id, "service_name": "Gel",
                "operator_name": self.operator.full_name, "duration_min": 60,
            }],
        )
        self.assertIsNone(row["sale"])
        own = self.visit(data, self.here)
        self.assertFalse(own["elsewhere"])
        self.assertEqual(own["appointment"]["note"], "nota di Centro")
        self.assertEqual(own["sale"]["total"], "70.00")
        self.assertEqual(data["counts"]["sales"], 1)
        # niente di riservato di Nord, in nessun punto della risposta
        text = self.client.get(f"/api/clients/{self.client_obj.id}/history", **self.auth).content.decode()
        self.assertNotIn("nota interna di Nord", text)
        self.assertNotIn("porto la bimba", text)

    def test_an_upcoming_visit_elsewhere_is_there(self):
        """«Quando ho il prossimo appuntamento?»: domani, a Nord."""
        coming = self.appointment(days=1, status="confirmed", location=self.nord)
        self.paid_deposit(coming)
        row = self.visit(self.history(), coming)
        self.assertTrue(row["upcoming"])
        self.assertTrue(row["elsewhere"])
        self.assertIsNone(row["deposit_sale"])

    def test_the_deposit_and_the_counter_sales_elsewhere_are_not_listed(self):
        for location in (self.nord, self.centro, None):
            sale = self.counter_sale("25")
            sale.location = location
            sale.save(update_fields=["location"])
        rows = [e["sale"]["location_id"] for e in self.history()["entries"] if e["kind"] == "sale"]
        self.assertCountEqual(rows, [self.centro.id, None])

    def test_a_visit_paid_on_a_bill_elsewhere_is_paid_without_the_amount(self):
        bill = self.checkout(self.there, "140")
        bill.location = self.nord
        bill.save(update_fields=["location"])
        self.here.paid_in_sale = bill
        self.here.save(update_fields=["paid_in_sale"])
        covered = self.visit(self.history(), self.here)["covered_by_sale"]
        self.assertEqual(covered["id"], bill.id)
        self.assertIsNone(covered["total"])

    def test_without_location_profiles_nothing_changes(self):
        self.member.locations.clear()
        self.checkout(self.there, "70")
        row = self.visit(self.history(), self.there)
        self.assertFalse(row["elsewhere"])
        self.assertEqual(row["appointment"]["note"], "nota interna di Nord")
        self.assertEqual(row["sale"]["total"], "70.00")

    def test_the_list_of_her_appointments_is_the_one_of_her_locations(self):
        nowhere = self.appointment(days=-1)
        url = f"/api/clients/{self.client_obj.id}/appointments"
        ids = [a["id"] for a in self.client.get(url, **self.auth).json()]
        self.assertEqual(ids, [self.here.id, nowhere.id])
        self.member.locations.clear()
        ids = [a["id"] for a in self.client.get(url, **self.auth).json()]
        self.assertEqual(ids, [self.here.id, self.there.id, nowhere.id])

    def test_a_note_is_not_attached_to_a_visit_elsewhere(self):
        url = f"/api/clients/{self.client_obj.id}/notes"
        for visit, expected in ((self.there, 404), (self.here, 200)):
            res = post_json(
                self.client, url, {"text": "Formula 6.1", "visibility": "private", "appointment_id": visit.id},
                **self.auth,
            )
            self.assertEqual(res.status_code, expected, res.content)

    def test_the_treatment_notes_of_a_visit_elsewhere_are_still_read(self):
        """Le note di trattamento sono della cliente: con che cosa le hanno fatto il gel a Nord."""
        ClientNote.objects.create(client=self.client_obj, appointment=self.there, text="base rubber")
        row = self.visit(self.history(), self.there)
        self.assertEqual([n["text"] for n in row["notes"]], ["base rubber"])
