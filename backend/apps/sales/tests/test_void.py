"""Annullamento di un passaggio cassa chiuso per sbaglio (`POST /api/sales/{id}/void`)."""

import json
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from apps.agenda.models import Appointment, AppointmentService
from apps.catalog.models import Service, ServiceCategory
from apps.clients.models import Client
from apps.core.models import ActivityLog, OutboxEvent, Salon
from apps.inventory.models import Product, Supplier
from apps.marketing.models import LoyaltyAccount, LoyaltyProgram
from apps.marketing.wallet import client_wallet
from apps.staff.models import Operator
from common.testing import bearer, post_json, postgres_row_locks

from ..models import Payment, Sale
from ..services import finalize_sale


class VoidSaleTests(TestCase):
    def setUp(self):
        from apps.accounts.models import Membership, Role, User

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.owner = User.objects.create_user(email="titolare@theparlour.it", password="x" * 10)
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
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Unghie")
        self.manicure = Service.objects.create(
            salon=self.salon, category=category, name_it="Manicure", duration_min=45, price=Decimal("30.00")
        )
        supplier = Supplier.objects.create(salon=self.salon, name="Davines")
        self.shampoo = Product.objects.create(
            salon=self.salon, name="Shampoo", supplier=supplier,
            stock_qty=Decimal("5"), sale_price=Decimal("10.00"),
        )
        self.visit = Appointment.objects.create(
            salon=self.salon, client=self.sofia, operator=self.giulia,
            start=timezone.now() - timezone.timedelta(hours=1), status=Appointment.Status.IN_PROGRESS,
        )
        AppointmentService.objects.create(
            appointment=self.visit, service=self.manicure, operator=self.giulia,
            duration_min=45, price=Decimal("30.00"),
        )

    def _checkout(self, payments=None, extra_lines=()):
        lines = [
            {"line_type": "service", "service_id": self.manicure.id, "qty": 1, "unit_price": "30.00"},
            {"line_type": "product", "product_id": self.shampoo.id, "qty": 2, "unit_price": "10.00"},
            *extra_lines,
        ]
        res = post_json(self.client, f"/api/sales/checkout/{self.visit.id}", {
            "blocks": [{"operator_id": self.giulia.id, "lines": lines}],
            "payments": payments or [{"method": "cash", "amount": "50.00"}],
        }, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        return Sale.objects.get(pk=res.json()["sale"]["id"])

    def _void(self, sale, auth=None):
        return self.client.post(f"/api/sales/{sale.id}/void", **(auth or self.auth))

    def test_annulla_il_conto_rimette_il_magazzino_e_riapre_la_visita(self):
        sale = self._checkout()
        self.shampoo.refresh_from_db()
        self.assertEqual(self.shampoo.stock_qty, Decimal("3"))
        self.visit.refresh_from_db()
        self.assertEqual(self.visit.status, Appointment.Status.CLOSED)

        res = self._void(sale)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["reopened_appointment_ids"], [self.visit.id])

        self.assertFalse(Sale.objects.filter(pk=sale.id).exists())
        self.assertFalse(Payment.objects.filter(sale_id=sale.id).exists())
        self.shampoo.refresh_from_db()
        self.assertEqual(self.shampoo.stock_qty, Decimal("5"))
        self.visit.refresh_from_db()
        self.assertEqual(self.visit.status, Appointment.Status.IN_PROGRESS)
        # nel registro resta cosa c'era nel conto
        log = ActivityLog.objects.get(salon=self.salon, type="sale.voided")
        self.assertEqual(log.payload["total"], "50.00")
        self.assertEqual([p["method"] for p in log.payload["payments"]], ["cash"])
        self.assertEqual(len(log.payload["lines"]), 2)

        # e il conto si rifà da capo, giusto stavolta
        again = self._checkout(payments=[{"method": "card", "amount": "50.00"}])
        self.assertEqual(again.payments.get().method, "card")

    def test_su_postgresql_il_lock_della_vendita_non_va_in_errore(self):
        """Il cliente della vendita può mancare (LEFT OUTER JOIN): con FOR UPDATE su tutta
        la query PostgreSQL rifiutava l'annullo con un 500, per qualunque vendita."""
        sale = self._checkout()
        with postgres_row_locks():
            res = self._void(sale)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(Sale.objects.filter(pk=sale.id).exists())
        self.visit.refresh_from_db()
        self.assertEqual(self.visit.status, Appointment.Status.IN_PROGRESS)

    def test_la_visita_tolta_dall_agenda_torna_visibile(self):
        sale = self._checkout()
        Appointment.objects.filter(pk=self.visit.pk).update(removed_from_agenda_at=timezone.now())
        res = self._void(sale)
        self.assertEqual((res.status_code, res.json()["overlapping_appointment_ids"]), (200, []))
        self.visit.refresh_from_db()
        self.assertIsNone(self.visit.removed_from_agenda_at)
        self.assertFalse(self.visit.forced)

    def test_la_visita_che_torna_sopra_un_altra_cliente_si_vede(self):
        """01-07 della revisione del 22/12/2026: tolta dall'agenda Sofia, alle 10 con Giulia si
        prenotava Bea; annullando l'incasso di Sofia erano in due, senza un avviso."""
        sale = self._checkout()
        Appointment.objects.filter(pk=self.visit.pk).update(removed_from_agenda_at=timezone.now())
        bea = Client.objects.create(salon=self.salon, first_name="Bea", phone="+393339998877")
        other = Appointment.objects.create(
            salon=self.salon, client=bea, operator=self.giulia, start=self.visit.start + timezone.timedelta(minutes=30),
        )
        AppointmentService.objects.create(
            appointment=other, service=self.manicure, operator=self.giulia, duration_min=45, price=Decimal("30.00"),
        )
        res = self._void(sale)
        self.assertEqual((res.status_code, res.json()["overlapping_appointment_ids"]), (200, [self.visit.id]))
        self.visit.refresh_from_db()
        self.assertTrue(self.visit.forced)

    def test_toglie_i_punti_fedelta_accreditati(self):
        program = LoyaltyProgram.objects.create(
            salon=self.salon, name="Punti", type=LoyaltyProgram.Type.POINTS,
            earn_metric=LoyaltyProgram.EarnMetric.PER_EURO, earn_ratio=Decimal("1"),
            reward_type=LoyaltyProgram.RewardType.COUPON_AMOUNT, reward_value=Decimal("10"),
            threshold=1000, enrollment=LoyaltyProgram.Enrollment.AUTO,
        )
        sale = self._checkout()
        account = LoyaltyAccount.objects.get(program=program, client=self.sofia)
        self.assertEqual(account.points, 50)
        self.assertEqual(self._void(sale).status_code, 200)
        account.refresh_from_db()
        self.assertEqual(account.points, 0)

    def _completed(self) -> list:
        """I `visit.completed` che partono o sono partiti: la vendita di cui parlano."""
        events = OutboxEvent.objects.filter(event_type="visit.completed")
        return [e.payload["sale_id"] for e in events.exclude(status=OutboxEvent.Status.SUPERSEDED).order_by("id")]

    def test_un_conto_rifatto_non_chiede_due_recensioni(self):
        """03-03 e 05-08: partivano due `visit.completed`, entrambi «prima visita»."""
        # annullato prima che l'evento partisse: parte solo quello del conto buono
        self._void(self._checkout())
        self.assertEqual(self._completed(), [])
        again = self._checkout()
        self.assertEqual(self._completed(), [again.id])
        # già partito: il conto rifatto non ne manda un altro
        OutboxEvent.objects.filter(event_type="visit.completed", status="pending").update(status="sent")
        self._void(again)
        self._checkout()
        self.assertEqual(self._completed(), [again.id])

    def test_un_evento_gia_tentato_puo_essere_arrivato(self):
        sale = self._checkout()
        OutboxEvent.objects.filter(event_type="visit.completed").update(attempts=1)
        self._void(sale)
        self._checkout()
        self.assertEqual(self._completed(), [sale.id])

    def _points_program(self, **fields):
        return LoyaltyProgram.objects.create(**{
            "salon": self.salon, "name": "Punti", "type": LoyaltyProgram.Type.POINTS,
            "earn_metric": LoyaltyProgram.EarnMetric.PER_EURO, "earn_ratio": Decimal("1"),
            "reward_type": LoyaltyProgram.RewardType.COUPON_AMOUNT, "reward_value": Decimal("10"),
            "threshold": 50, "enrollment": LoyaltyProgram.Enrollment.AUTO, **fields,
        })

    def test_un_conto_annullato_e_rifatto_non_regala_un_altro_premio(self):
        """03-02: il conto si annulla proprio per rifarlo, e ogni volta usciva un buono nuovo."""
        program = self._points_program()
        for _ in range(3):
            self.assertEqual(self._void(self._checkout()).status_code, 200)
        account = LoyaltyAccount.objects.get(program=program, client=self.sofia)
        # Il premio è rimasto a lei: finché il conto non si rifà, i punti che è costato mancano.
        self.assertEqual(account.points, -50)
        self.assertEqual(client_wallet(self.salon, self.sofia)["loyalty"][0]["points"], 0)
        self._checkout()
        account.refresh_from_db()
        self.assertEqual(account.points, 0)
        self.assertEqual(self.sofia.coupons.count(), 1)
        self.assertEqual(OutboxEvent.objects.filter(event_type="loyalty.reward").count(), 1)

    def test_si_tolgono_i_punti_che_aveva_dato_anche_se_il_programma_e_cambiato(self):
        program = self._points_program(threshold=1000)
        sale = self._checkout()
        LoyaltyProgram.objects.filter(pk=program.pk).update(earn_ratio=Decimal("3"))
        later = self._points_program(name="Nato dopo", threshold=1000)
        LoyaltyAccount.objects.create(program=later, client=self.sofia, points=70)
        LoyaltyAccount.objects.filter(program=program).update(points=80)  # 50 del conto, 30 di prima
        self.assertEqual(self._void(sale).status_code, 200)
        self.assertEqual(
            dict(LoyaltyAccount.objects.values_list("program_id", "points")), {program.id: 30, later.id: 70}
        )

    def test_le_vendite_di_prima_si_ricalcolano_e_non_vanno_sotto_zero(self):
        program = self._points_program(threshold=1000)
        sale = self._checkout()
        Sale.objects.filter(pk=sale.pk).update(loyalty_points=None)
        LoyaltyAccount.objects.filter(program=program).update(points=20)
        self.assertEqual(self._void(sale).status_code, 200)
        self.assertEqual(LoyaltyAccount.objects.get(program=program).points, 0)

    def test_vendita_al_banco_senza_appuntamento(self):
        res = post_json(self.client, "/api/sales/pos", {
            "blocks": [{"operator_id": self.giulia.id, "lines": [
                {"line_type": "product", "product_id": self.shampoo.id, "qty": 1, "unit_price": "10.00"},
            ]}],
            "payments": [{"method": "cash", "amount": "10.00"}],
        }, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        sale = Sale.objects.get(pk=res.json()["id"])
        self.assertEqual(self._void(sale).json()["reopened_appointment_ids"], [])
        self.shampoo.refresh_from_db()
        self.assertEqual(self.shampoo.stock_qty, Decimal("5"))

    def test_solo_il_titolare(self):
        sale = self._checkout()
        res = self._void(sale, auth=self.desk)
        self.assertEqual(res.status_code, 403)
        self.assertTrue(Sale.objects.filter(pk=sale.id).exists())

    def test_vendita_di_un_altro_salone_404(self):
        from apps.accounts.models import Membership, User

        sale = self._checkout()
        other = Salon.objects.create(name="Altro", slug="altro-salone")
        boss = User.objects.create_user(email="boss@altro.it", password="x" * 10)
        Membership.objects.create(user=boss, salon=other, is_owner=True)
        self.assertEqual(self._void(sale, auth=bearer(boss, other)).status_code, 404)
        self.assertTrue(Sale.objects.filter(pk=sale.id).exists())

    def _attiva_exclusive(self):
        from apps.core.models import SalonSettings

        SalonSettings.objects.update_or_create(
            salon=self.salon,
            defaults={"exclusive_card": {"enabled": True, "price": "30", "renewal_price": "25"}},
        )

    def _gift_card_sale(self):
        return self._checkout(
            payments=[{"method": "cash", "amount": "100.00"}],
            extra_lines=[{"line_type": "gift_card", "value": "50.00"}],
        )

    def test_conto_con_gift_card_intatta_si_annulla_e_la_carta_viene_annullata(self):
        from apps.marketing.models import GiftCard

        sale = self._gift_card_sale()
        card = GiftCard.objects.get(salon=self.salon)
        detail = self.client.get(f"/api/sales/{sale.id}", **self.auth).json()
        self.assertEqual(detail["void_blocker"], "")
        res = self._void(sale)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(Sale.objects.filter(pk=sale.id).exists())
        card.refresh_from_db()
        self.assertEqual(card.status, GiftCard.Status.CANCELLED)
        self.assertEqual(card.balance, Decimal("0.00"))

    def test_la_visita_pagata_in_anticipo_torna_confermata(self):
        """03-16 della revisione del 22/12/2026: la visita di venerdì, pagata oggi per
        sbaglio, risultava «in corso» con tre giorni di anticipo e senza promemoria."""
        Appointment.objects.filter(pk=self.visit.pk).update(start=timezone.now() + timezone.timedelta(days=3))
        self.assertEqual(self._void(self._checkout()).status_code, 200)
        self.visit.refresh_from_db()
        self.assertEqual(self.visit.status, Appointment.Status.CONFIRMED)

    def test_la_carta_annullata_a_mano_non_blocca_l_annullo_del_conto(self):
        """03-13 della revisione del 22/12/2026: la carta alla cliente sbagliata si annulla da
        Promozioni, che manda in cassa per il rimborso, e la cassa la diceva «già usata»."""
        from apps.marketing.gift_cards import cancel_gift_card
        from apps.marketing.models import GiftCard

        sale = self._gift_card_sale()
        card = cancel_gift_card(self.salon, GiftCard.objects.get(salon=self.salon), reason="Cliente sbagliata")
        res = self._void(sale)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(Sale.objects.filter(pk=sale.id).exists())
        card.refresh_from_db()
        self.assertEqual((card.status, card.cancel_reason), (GiftCard.Status.CANCELLED, "Cliente sbagliata"))

    def test_il_motivo_dice_che_cosa_e_successo_alla_carta(self):
        from apps.marketing.gift_cards import adjust_gift_card, cancel_gift_card, redeem_gift_card
        from apps.marketing.models import GiftCard

        def pos(line, method, **extra):
            """Un conto al banco senza cliente: ogni carta venduta così è una carta nuova."""
            return finalize_sale(
                self.salon, kind=Sale.Kind.POS, client=None, blocks=[{"lines": [line]}],
                payments=[{"method": method, "amount": Decimal("50"), **extra}],
            )

        def blocker(change):
            sale = pos({"line_type": "gift_card", "value": Decimal("50"), "qty": 1}, "cash")
            change(GiftCard.objects.latest("id"))
            detail = self.client.get(f"/api/sales/{sale.id}", **self.auth).json()
            res = self._void(sale)
            self.assertEqual((res.status_code, res.json()["detail"]), (422, detail["void_blocker"]))
            return detail["void_blocker"]

        def spend_and_cancel(card):
            nails = {"line_type": "service", "service_id": self.manicure.id, "unit_price": Decimal("50"), "qty": 1}
            pos(nails, "gift_card", gift_card_code=card.code)
            cancel_gift_card(self.salon, card)

        self.assertIn("è già stata usata", blocker(spend_and_cancel))
        self.assertIn("bonus della carta VIP o una modifica", blocker(
            lambda card: adjust_gift_card(self.salon, card, delta="10.00", note="Omaggio")))
        self.assertIn("non è più com'era", blocker(
            lambda card: redeem_gift_card(self.salon, card.code, Decimal("20"))))

    def test_conto_con_gift_card_gia_usata_non_si_annulla_e_il_dettaglio_dice_perche(self):
        from apps.marketing.models import GiftCard

        sale = self._gift_card_sale()
        GiftCard.objects.filter(salon=self.salon).update(balance=Decimal("20.00"))
        detail = self.client.get(f"/api/sales/{sale.id}", **self.auth).json()
        self.assertIn("gift card", detail["void_blocker"])
        res = self._void(sale)
        self.assertEqual(res.status_code, 422)
        self.assertIn("gift card", json.loads(res.content)["detail"])
        self.assertTrue(Sale.objects.filter(pk=sale.id).exists())
        self.visit.refresh_from_db()
        self.assertEqual(self.visit.status, Appointment.Status.CLOSED)

    def test_exclusive_card_appena_emessa_si_annulla_e_l_iscrizione_sparisce(self):
        from apps.marketing import exclusive
        from apps.marketing.models import ExclusiveMembership

        self._attiva_exclusive()
        member = exclusive.subscribe(self.salon, self.sofia, method="cash", actor=self.owner)
        sale = Sale.objects.filter(salon=self.salon, lines__line_type="membership").get()
        self.assertEqual(member.renewals, 0)
        res = self._void(sale)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(ExclusiveMembership.objects.filter(salon=self.salon).exists())

    def test_la_vendita_di_un_exclusive_card_si_apre_si_rettifica_e_si_annulla_su_postgresql(self):
        """03-01 della revisione del 22/12/2026: il dettaglio bloccava la riga
        dell'iscrizione fuori da una transazione, e rispondeva 500."""
        from apps.marketing import exclusive

        self._attiva_exclusive()
        exclusive.subscribe(self.salon, self.sofia, method="cash", actor=self.owner)
        sale = Sale.objects.filter(salon=self.salon, lines__line_type="membership").get()
        with postgres_row_locks():
            detail = self.client.get(f"/api/sales/{sale.id}", **self.auth)
            self.assertEqual(detail.status_code, 200, detail.content)
            self.assertEqual(detail.json()["void_blocker"], "")
            res = post_json(self.client, f"/api/sales/{sale.id}/correct-payments", {
                "payments": [{"method": "card", "amount": str(sale.total)}], "reason": "Pagata con la carta",
            }, **self.auth)
            self.assertEqual(res.status_code, 200, res.content)
            self.assertEqual([p["method"] for p in res.json()["payments"]], ["card"])
            self.assertEqual(self._void(sale).status_code, 200)
        self.assertFalse(Sale.objects.filter(pk=sale.id).exists())

    def test_iscrizione_rinnovata_mentre_si_annulla_non_cambia_niente(self):
        from apps.marketing import exclusive
        from apps.marketing.models import ExclusiveMembership

        self._attiva_exclusive()
        exclusive.subscribe(self.salon, self.sofia, method="cash", actor=self.owner)
        sale = Sale.objects.filter(salon=self.salon, lines__line_type="membership").get()
        member = ExclusiveMembership.objects.get(salon=self.salon)
        # al controllo si può ancora annullare; col lock preso, il rinnovo è già passato
        with patch(
            "apps.sales.voiding._membership_undo", side_effect=[(("delete", member), ""), (None, "Già rinnovata")]
        ) as plan:
            res = self._void(sale)
        self.assertEqual([call.kwargs for call in plan.call_args_list], [{}, {"lock": True}])
        self.assertEqual((res.status_code, res.json()["detail"]), (422, "Già rinnovata"))
        self.assertTrue(Sale.objects.filter(pk=sale.id).exists())
        self.assertTrue(ExclusiveMembership.objects.filter(pk=member.pk).exists())

    def test_rinnovo_exclusive_card_riporta_la_scadenza_di_prima(self):
        from apps.marketing import exclusive
        from apps.marketing.models import ExclusiveMembership

        self._attiva_exclusive()
        first = exclusive.subscribe(self.salon, self.sofia, method="cash", actor=self.owner)
        expires = first.expires_on
        exclusive.subscribe(self.salon, self.sofia, method="cash", actor=self.owner)
        renewal = Sale.objects.filter(salon=self.salon, lines__line_type="membership").order_by("-id").first()
        # annullare il primo con un rinnovo già fatto non è possibile
        oldest = Sale.objects.filter(salon=self.salon, lines__line_type="membership").order_by("id").first()
        if oldest.id != renewal.id:
            self.assertEqual(self._void(oldest).status_code, 422)
        self.assertEqual(self._void(renewal).status_code, 200)
        member = ExclusiveMembership.objects.get(salon=self.salon)
        self.assertEqual(member.expires_on, expires)
        self.assertEqual(member.renewals, 0)

    def test_dettaglio_annullabile_senza_motivo(self):
        sale = self._checkout()
        detail = self.client.get(f"/api/sales/{sale.id}", **self.auth).json()
        self.assertEqual(detail["void_blocker"], "")
