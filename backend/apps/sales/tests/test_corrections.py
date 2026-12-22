"""Rettifiche di cassa del titolare: pagamenti di una vendita chiusa e movimenti manuali.

`POST /api/sales/{id}/correct-payments`, `POST /api/sales/cash-movements`,
`GET /api/sales/corrections`, e come le rettifiche entrano nella cassa del
giorno (`/register`, `/today-summary`, `reports.cash_movements`).
"""

import datetime as dt
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.agenda.models import Appointment, AppointmentService
from apps.catalog.models import Service, ServiceCategory
from apps.clients.models import Client
from apps.core.models import ActivityLog, Location, Salon
from apps.staff.models import Operator
from common.days import day_bounds
from common.testing import bearer, post_json

from ..models import CashAdjustment, CashCorrection, Payment, Sale
from ..reports import cash_movements, day_summary


class CorrectionTestBase(TestCase):
    def setUp(self):
        from apps.accounts.models import Membership, Role, User

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.owner = User.objects.create_user(
            email="titolare@theparlour.it", password="x" * 10, first_name="Sole", last_name="Neri"
        )
        Membership.objects.create(user=self.owner, salon=self.salon, is_owner=True)
        self.auth = bearer(self.owner, self.salon)
        desk = User.objects.create_user(email="cassa@theparlour.it", password="x" * 10)
        role = Role.objects.create(salon=self.salon, name="Cassa di prova", scopes=["sales", "agenda"])
        Membership.objects.create(user=desk, salon=self.salon, role=role)
        self.desk = bearer(desk, self.salon)

        self.sofia = Client.objects.create(
            salon=self.salon, first_name="Sofia", last_name="Ricci", phone="+393331112222"
        )
        self.giulia = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="Bianchi")
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Colore")
        self.colore = Service.objects.create(
            salon=self.salon, category=category, name_it="Colore", duration_min=60, price=Decimal("100.00"),
        )

    def _sale(self, payments, total="100.00", **extra):
        res = post_json(self.client, "/api/sales/pos", {
            "client_id": self.sofia.id,
            "blocks": [{"operator_id": self.giulia.id, "lines": [
                {"line_type": "service", "service_id": self.colore.id, "qty": 1, "unit_price": total},
            ]}],
            "payments": payments,
            **extra,
        }, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        return Sale.objects.get(pk=res.json()["id"])

    def _correct(self, sale, payments, reason="Battuto in contanti, pagato con la carta", auth=None, **extra):
        return post_json(self.client, f"/api/sales/{sale.id}/correct-payments", {
            "payments": payments, "reason": reason, **extra,
        }, **(auth or self.auth))

    def _move(self, amount, method="cash", reason="Fondo cassa mancante", auth=None, **extra):
        return post_json(self.client, "/api/sales/cash-movements", {
            "amount": amount, "method": method, "reason": reason, **extra,
        }, **(auth or self.auth))

    def _register(self, day=None, auth=None):
        res = self.client.get(f"/api/sales/register?date={(day or timezone.localdate()).isoformat()}",
                              **(auth or self.auth))
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def _summary(self):
        res = self.client.get("/api/sales/today-summary", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()


class NothingChangesWithoutCorrectionsTests(CorrectionTestBase):
    """Un salone che non usa le rettifiche vede la cassa di sempre."""

    def test_la_cassa_senza_rettifiche_e_quella_di_prima(self):
        self._sale([{"method": "cash", "amount": "60.00"}, {"method": "card", "amount": "40.00"}])
        reg = self._register()
        self.assertEqual(Decimal(reg["cash_in"]), Decimal("100.00"))
        self.assertEqual({k: Decimal(v) for k, v in reg["by_method"].items()},
                         {"cash": Decimal("60.00"), "card": Decimal("40.00")})
        self.assertEqual(Decimal(reg["adjustments"]), Decimal("0.00"))
        self.assertEqual(reg["adjustments_by_method"], {})
        self.assertEqual(reg["movements"], [])
        summary = self._summary()
        self.assertEqual(Decimal(summary["adjustments"]), Decimal("0.00"))
        self.assertEqual(Decimal(summary["cash_in"]), Decimal("100.00"))
        self.assertEqual(cash_movements(self.salon, *day_bounds(timezone.localdate()))["adjustments"], Decimal("0.00"))

    def test_il_dettaglio_dice_che_si_puo_rettificare_ma_niente_e_rettificato(self):
        sale = self._sale([{"method": "cash", "amount": "100.00"}])
        detail = self.client.get(f"/api/sales/{sale.id}", **self.auth).json()
        self.assertEqual(detail["correction_blocker"], "")
        self.assertFalse(detail["corrected"])
        self.assertFalse(CashCorrection.objects.exists())


class CorrectPaymentsTests(CorrectionTestBase):
    def test_contanti_diventano_carta_e_i_totali_per_metodo_tornano(self):
        sale = self._sale([{"method": "cash", "amount": "100.00"}])
        payment = sale.payments.get()
        before_at = payment.created_at
        summary_before = self._summary()

        res = self._correct(sale, [{"method": "card", "amount": "100.00"}])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["corrected"])

        payment.refresh_from_db()  # la stessa riga, con lo stesso istante
        self.assertEqual(payment.method, "card")
        self.assertEqual(payment.created_at, before_at)
        reg = self._register()
        self.assertEqual({k: Decimal(v) for k, v in reg["by_method"].items()}, {"card": Decimal("100.00")})
        self.assertEqual(Decimal(reg["cash_in"]), Decimal("100.00"))
        self.assertEqual(Decimal(reg["sold"]), Decimal("100.00"))
        summary = self._summary()
        self.assertEqual(summary["cash_in"], summary_before["cash_in"])
        self.assertEqual(summary["total"], summary_before["total"])

        correction = CashCorrection.objects.get()
        self.assertEqual(correction.kind, "payments")
        self.assertEqual(correction.sale_id, sale.id)
        self.assertEqual(correction.before["payments"][0]["method"], "cash")
        self.assertEqual(correction.after["payments"][0]["method"], "card")
        self.assertEqual(correction.actor_name, "Sole Neri")
        self.assertEqual(correction.reason, "Battuto in contanti, pagato con la carta")
        log = ActivityLog.objects.get(type="sale.payments_corrected")
        self.assertEqual(log.payload["sale_id"], sale.id)

    def test_ripartizione_fra_due_metodi(self):
        sale = self._sale([{"method": "cash", "amount": "100.00"}])
        first_id = sale.payments.get().id
        res = self._correct(sale, [{"method": "cash", "amount": "60.00"}, {"method": "card", "amount": "40.00"}])
        self.assertEqual(res.status_code, 200, res.content)
        rows = list(sale.payments.order_by("id").values_list("id", "method", "amount"))
        self.assertEqual(rows[0], (first_id, "cash", Decimal("60.00")))
        self.assertEqual(rows[1][1:], ("card", Decimal("40.00")))
        reg = self._register()
        self.assertEqual({k: Decimal(v) for k, v in reg["by_method"].items()},
                         {"cash": Decimal("60.00"), "card": Decimal("40.00")})
        self.assertEqual(Decimal(reg["cash_in"]), Decimal("100.00"))

    def test_due_pagamenti_diventano_uno(self):
        sale = self._sale([{"method": "cash", "amount": "60.00"}, {"method": "card", "amount": "40.00"}])
        res = self._correct(sale, [{"method": "card", "amount": "100.00"}])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(list(sale.payments.values_list("method", "amount")), [("card", Decimal("100.00"))])
        reg = self._register()
        self.assertEqual(len(reg["payments"]), 1)
        self.assertEqual({k: Decimal(v) for k, v in reg["by_method"].items()}, {"card": Decimal("100.00")})
        # quello che c'era resta nella fotografia del registro
        self.assertEqual(len(CashCorrection.objects.get().before["payments"]), 2)

    def test_il_totale_incassato_non_puo_cambiare(self):
        sale = self._sale([{"method": "cash", "amount": "100.00"}])
        res = self._correct(sale, [{"method": "card", "amount": "90.00"}])
        self.assertEqual(res.status_code, 422)
        self.assertIn("invariato il totale", res.json()["detail"])
        self.assertEqual(sale.payments.get().method, "cash")
        self.assertFalse(CashCorrection.objects.exists())

    def test_serve_il_motivo(self):
        sale = self._sale([{"method": "cash", "amount": "100.00"}])
        res = self._correct(sale, [{"method": "card", "amount": "100.00"}], reason="  ")
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["detail"], "Scrivi il motivo della rettifica")

    def test_una_rettifica_che_non_cambia_niente_e_rifiutata(self):
        sale = self._sale([{"method": "cash", "amount": "100.00"}])
        res = self._correct(sale, [{"method": "cash", "amount": "40.00"}, {"method": "cash", "amount": "60.00"}])
        self.assertEqual(res.status_code, 422)
        self.assertFalse(CashCorrection.objects.exists())

    def test_una_gift_card_non_si_introduce_con_una_rettifica(self):
        sale = self._sale([{"method": "cash", "amount": "100.00"}])
        res = self._correct(sale, [{"method": "gift_card", "amount": "100.00"}])
        self.assertEqual(res.status_code, 422)

    def test_solo_il_titolare(self):
        sale = self._sale([{"method": "cash", "amount": "100.00"}])
        res = self._correct(sale, [{"method": "card", "amount": "100.00"}], auth=self.desk)
        self.assertEqual(res.status_code, 403)
        self.assertEqual(sale.payments.get().method, "cash")

    def test_vendita_di_un_altro_salone(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        sale = Sale.objects.create(salon=other, kind=Sale.Kind.POS, total=Decimal("10.00"))
        Payment.objects.create(sale=sale, method="cash", amount=Decimal("10.00"))
        res = self._correct(sale, [{"method": "card", "amount": "10.00"}])
        self.assertEqual(res.status_code, 404)

    def test_i_pagamenti_con_gift_card_restano_come_sono(self):
        from apps.marketing.models import GiftCard

        card = GiftCard.objects.create(
            salon=self.salon, code="GIFT30", initial_value=Decimal("30.00"), balance=Decimal("30.00"),
            payment_status=GiftCard.PaymentStatus.PAID,
        )
        sale = self._sale([{"method": "cash", "amount": "70.00"},
                           {"method": "gift_card", "amount": "30.00", "gift_card_code": card.code}])
        gift_payment = sale.payments.get(method="gift_card")
        res = self._correct(sale, [{"method": "card", "amount": "70.00"}])
        self.assertEqual(res.status_code, 200, res.content)
        gift_payment.refresh_from_db()
        self.assertEqual(gift_payment.amount, Decimal("30.00"))
        reg = self._register()
        self.assertEqual({k: Decimal(v) for k, v in reg["by_method"].items()},
                         {"card": Decimal("70.00"), "gift_card": Decimal("30.00")})
        # il pagamento con gift card non si può indicare
        res = self._correct(sale, [{"method": "cash", "amount": "30.00"}], payment_ids=[gift_payment.id])
        self.assertEqual(res.status_code, 422)

    def test_pagamenti_di_giorni_diversi_si_rettificano_un_giorno_alla_volta(self):
        sale = self._sale([{"method": "cash", "amount": "40.00"}], leave_due=True)
        yesterday = timezone.now() - dt.timedelta(days=1)
        Sale.objects.filter(pk=sale.id).update(created_at=yesterday)
        Payment.objects.filter(sale=sale).update(created_at=yesterday)
        res = post_json(self.client, f"/api/sales/{sale.id}/settle",
                        {"payments": [{"method": "cash", "amount": "60.00"}]}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        settlement = sale.payments.order_by("-id").first()
        yesterday_cash = self._register(timezone.localdate(yesterday))

        res = self._correct(sale, [{"method": "card", "amount": "100.00"}])
        self.assertEqual(res.status_code, 422)
        self.assertIn("giorni diversi", res.json()["detail"])

        res = self._correct(sale, [{"method": "card", "amount": "60.00"}], payment_ids=[settlement.id])
        self.assertEqual(res.status_code, 200, res.content)
        today = self._register()
        self.assertEqual({k: Decimal(v) for k, v in today["by_method"].items()}, {"card": Decimal("60.00")})
        self.assertEqual(Decimal(today["cash_in"]), Decimal("60.00"))
        # la cassa di ieri non si è mossa
        self.assertEqual(self._register(timezone.localdate(yesterday)), yesterday_cash)
        sale.refresh_from_db()
        self.assertEqual(sale.amount_due, Decimal("0.00"))


class CorrectionBlockerTests(CorrectionTestBase):
    """Caparre e addebiti no-show (pagamenti online con Stripe) si toccano solo dai rimborsi."""

    def _appointment(self, **fields):
        appointment = Appointment.objects.create(
            salon=self.salon, client=self.sofia, operator=self.giulia,
            start=timezone.now() - dt.timedelta(hours=2), **fields,
        )
        AppointmentService.objects.create(
            appointment=appointment, service=self.colore, operator=self.giulia,
            duration_min=60, price=Decimal("100.00"),
        )
        return appointment

    def test_la_caparra_non_si_rettifica(self):
        from ..services import record_deposit_cashed

        appointment = self._appointment(deposit_status="paid", deposit_amount=Decimal("30.00"))
        sale = record_deposit_cashed(self.salon, appointment, method="card")
        detail = self.client.get(f"/api/sales/{sale.id}", **self.auth).json()
        self.assertIn("caparra", detail["correction_blocker"])
        res = self._correct(sale, [{"method": "cash", "amount": "30.00"}])
        self.assertEqual(res.status_code, 422)
        self.assertEqual(sale.payments.get().method, "card")

    def test_l_addebito_del_no_show_non_si_rettifica(self):
        from ..services import record_no_show_charge

        appointment = self._appointment(status=Appointment.Status.NO_SHOW)
        sale = record_no_show_charge(self.salon, appointment, amount=Decimal("80.00"))
        res = self._correct(sale, [{"method": "cash", "amount": "80.00"}])
        self.assertEqual(res.status_code, 422)
        self.assertIn("no-show", res.json()["detail"])


class ShopOrderCorrectionTests(CorrectionTestBase):
    """La vendita di un ordine del negozio online è pagata con carta su Stripe:
    dalla cassa non diventa contanti, come non si annulla (`void_blocker`)."""

    def _shop_sale(self):
        from apps.shop.models import ShopOrder

        sale = self._sale([{"method": "card", "amount": "100.00"}])
        ShopOrder.objects.create(
            salon=self.salon, client=self.sofia, number=1, status=ShopOrder.Status.PAID,
            subtotal=Decimal("100.00"), total=Decimal("100.00"), sale=sale,
        )
        return sale

    def test_la_vendita_del_negozio_online_non_si_rettifica(self):
        sale = self._shop_sale()
        detail = self.client.get(f"/api/sales/{sale.id}", **self.auth).json()
        self.assertIn("negozio online", detail["correction_blocker"])
        res = self._correct(sale, [{"method": "cash", "amount": "100.00"}])
        self.assertEqual(res.status_code, 422)
        self.assertIn("negozio online", res.json()["detail"])
        self.assertEqual(list(sale.payments.values_list("method", flat=True)), ["card"])
        self.assertFalse(CashCorrection.objects.exists())

    def test_una_vendita_al_banco_pagata_con_carta_si_rettifica_come_prima(self):
        sale = self._sale([{"method": "card", "amount": "100.00"}])
        detail = self.client.get(f"/api/sales/{sale.id}", **self.auth).json()
        self.assertEqual(detail["correction_blocker"], "")
        res = self._correct(sale, [{"method": "cash", "amount": "100.00"}])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(list(sale.payments.values_list("method", flat=True)), ["cash"])


class CashMovementTests(CorrectionTestBase):
    def test_lo_stesso_movimento_mandato_due_volte_si_registra_una_volta(self):
        """10-03 della revisione del 22/12/2026: caduta la rete si ripreme «Registra»."""
        for _ in range(2):
            res = self._move("-20.00", reason="Cancelleria", request_key="k-1")
            self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(CashAdjustment.objects.count(), 1)

    def test_un_movimento_entra_nella_cassa_del_giorno_come_rettifica(self):
        self._sale([{"method": "card", "amount": "100.00"}])
        res = self._move("20.00", reason="Fondo cassa versato")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Decimal(res.json()["amount"]), Decimal("20.00"))
        self.assertEqual(res.json()["created_by_name"], "Sole Neri")

        reg = self._register()
        self.assertEqual(Decimal(reg["adjustments"]), Decimal("20.00"))
        self.assertEqual({k: Decimal(v) for k, v in reg["adjustments_by_method"].items()}, {"cash": Decimal("20.00")})
        self.assertEqual(len(reg["movements"]), 1)
        self.assertEqual(reg["movements"][0]["reason"], "Fondo cassa versato")
        # i pagamenti e il venduto restano quelli delle vendite
        self.assertEqual({k: Decimal(v) for k, v in reg["by_method"].items()}, {"card": Decimal("100.00")})
        self.assertEqual(Decimal(reg["sold"]), Decimal("100.00"))
        self.assertEqual(Decimal(reg["cash_in"]), Decimal("120.00"))

        summary = self._summary()
        self.assertEqual(Decimal(summary["adjustments"]), Decimal("20.00"))
        self.assertEqual(Decimal(summary["total"]), Decimal("100.00"))
        self.assertEqual(Decimal(summary["cash_in"]), Decimal("120.00"))

        correction = CashCorrection.objects.get()
        self.assertEqual(correction.kind, "movement")
        self.assertEqual(correction.adjustment.amount, Decimal("20.00"))
        self.assertTrue(ActivityLog.objects.filter(type="sale.cash_movement").exists())

    def test_un_uscita_toglie_dalla_cassa(self):
        self._sale([{"method": "cash", "amount": "100.00"}])
        res = self._move("-15.50", reason="Spesa per il caffè")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Decimal(self._register()["cash_in"]), Decimal("84.50"))
        self.assertEqual(Decimal(day_summary(self.salon, timezone.localdate())["cash_in"]), Decimal("84.50"))

    def test_un_movimento_di_ieri_conta_ieri(self):
        yesterday = timezone.localdate() - dt.timedelta(days=1)
        res = self._move("10.00", day=yesterday.isoformat())
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Decimal(self._register(yesterday)["cash_in"]), Decimal("10.00"))
        self.assertEqual(Decimal(self._register()["adjustments"]), Decimal("0.00"))
        # il periodo di due giorni li conta, quello di oggi no
        start, _ = day_bounds(yesterday)
        _, end = day_bounds(timezone.localdate())
        self.assertEqual(cash_movements(self.salon, start, end)["adjustments"], Decimal("10.00"))
        self.assertEqual(
            cash_movements(self.salon, *day_bounds(timezone.localdate()))["adjustments"], Decimal("0.00")
        )

    def test_movimenti_rifiutati(self):
        tomorrow = timezone.localdate() + dt.timedelta(days=1)
        self.assertEqual(self._move("10.00", day=tomorrow.isoformat()).status_code, 422)
        self.assertEqual(self._move("0").status_code, 422)
        self.assertEqual(self._move("10.00", method="gift_card").status_code, 422)
        self.assertEqual(self._move("10.00", reason="").status_code, 422)
        self.assertEqual(self._move("10.00", auth=self.desk).status_code, 403)
        self.assertFalse(CashAdjustment.objects.exists())
        self.assertFalse(CashCorrection.objects.exists())

    def test_sede_di_un_altro_salone(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        location = Location.objects.create(salon=other, name="Centro")
        self.assertEqual(self._move("10.00", location_id=location.id).status_code, 404)
        mine = Location.objects.create(salon=self.salon, name="Duomo")
        res = self._move("10.00", location_id=mine.id)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["location_id"], mine.id)

    def test_la_cassa_mostra_il_movimento_anche_a_chi_non_e_titolare(self):
        self._move("20.00")
        reg = self._register(auth=self.desk)
        self.assertEqual(Decimal(reg["adjustments"]), Decimal("20.00"))
        self.assertEqual(len(reg["movements"]), 1)


class CorrectionsHistoryTests(CorrectionTestBase):
    def test_il_registro_elenca_le_rettifiche_e_si_filtra(self):
        sale = self._sale([{"method": "cash", "amount": "100.00"}])
        self._correct(sale, [{"method": "card", "amount": "100.00"}])
        self._move("5.00")
        res = self.client.get("/api/sales/corrections", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual(body["count"], 2)
        self.assertEqual(body["items"][0]["kind"], "movement")
        self.assertEqual(body["items"][1]["sale_id"], sale.id)
        self.assertEqual(body["items"][1]["day"], timezone.localdate().isoformat())

        only = self.client.get("/api/sales/corrections?kind=payments", **self.auth).json()
        self.assertEqual(only["count"], 1)
        tomorrow = (timezone.localdate() + dt.timedelta(days=1)).isoformat()
        later = self.client.get(f"/api/sales/corrections?date_from={tomorrow}", **self.auth).json()
        self.assertEqual(later["count"], 0)
        today = timezone.localdate().isoformat()
        same_day = self.client.get(f"/api/sales/corrections?date_from={today}&date_to={today}", **self.auth).json()
        self.assertEqual(same_day["count"], 2)
        self.assertEqual(self.client.get("/api/sales/corrections?kind=boh", **self.auth).status_code, 400)

    def test_solo_il_titolare_legge_il_registro(self):
        self.assertEqual(self.client.get("/api/sales/corrections", **self.desk).status_code, 403)

    def test_la_rettifica_resta_anche_se_la_vendita_viene_annullata(self):
        sale = self._sale([{"method": "cash", "amount": "100.00"}])
        self._correct(sale, [{"method": "card", "amount": "100.00"}])
        res = self.client.post(f"/api/sales/{sale.id}/void", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        item = self.client.get("/api/sales/corrections", **self.auth).json()["items"][0]
        self.assertEqual(item["sale_id"], sale.id)
        self.assertEqual(item["after"]["payments"][0]["method"], "card")


class CorrectionActivityTextTests(CorrectionTestBase):
    def test_il_registro_attivita_dice_i_metodi_in_italiano(self):
        sale = self._sale([{"method": "cash", "amount": "100.00"}])
        self._correct(sale, [{"method": "card", "amount": "100.00"}])
        self._move("-5.00", reason="Spesa caffè")
        corrected = ActivityLog.objects.get(type="sale.payments_corrected")
        self.assertIn("contanti € 100.00 → carta € 100.00", corrected.summary)
        moved = ActivityLog.objects.get(type="sale.cash_movement")
        self.assertIn("uscita € 5.00 (contanti) — Spesa caffè", moved.summary)
