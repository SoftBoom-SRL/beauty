"""Una visita segue quello che la reception cambia su Treatwell, e il plugin non glielo rimette com'era.

Il Treatwell finto gira per davvero: `self.tw.edit(...)` è il gesto della
reception, `self.echo()` l'annuncio che ne arriva qui.
"""

import asyncio
import datetime as dt
from decimal import Decimal
from unittest import mock

from django.utils import timezone

from apps.agenda.models import Appointment
from apps.agenda.services.transitions import cancel_appointment
from apps.core.models import ActivityLog
from apps.treatwell import inbound, mapping, outbound, signals
from apps.treatwell.models import TreatwellAppointment, TreatwellConnection, TreatwellOp
from common.testing import aware

from .base import GIULIA_TW, MARTA_TW, TAGLIO_TW, PluginTestBase

Deposit = Appointment.DepositStatus
NEW_STAFF, NEW_SERVICE = 555001, 681777


class FollowTestBase(PluginTestBase):
    def written(self, items=None, *, service_there=None, **kwargs):
        """Una visita presa qui e già scritta su Treatwell: (visita, id di là nell'ordine dei servizi).

        `service_there`: l'id di là del servizio (il colore non ce l'ha, di serie), lungo un'ora.
        """
        if service_there:
            mapping.link(self.salon, mapping.SERVICE, service_there, items[0][0])
            self.driver.ref["smt"]["9"] = {"id": 9, "staff_member_id": GIULIA_TW, "venue_treatment_id": service_there, "duration": 3600, "price": 0}
            self.tw.smt.append(self.driver.ref["smt"]["9"])
        appt = self.book_here(items=items, **kwargs)
        self.work()
        self.echo()
        return appt, list(TreatwellAppointment.objects.order_by("item_order").values_list("treatwell_id", flat=True))

    def items(self, appt):
        return [
            (i.service.name_it, i.operator.first_name, i.duration_min, i.soak_min)
            for i in appt.items.select_related("service", "operator")
        ]

    def said(self, text):
        return ActivityLog.objects.filter(summary__contains=text).count()

    def assertNothingToWrite(self):
        self.assertEqual(self.ops(status="pending") + self.ops(status="blocked"), [])

    def two_services(self):
        """Manicure alle 10 con Giulia, taglio alle 11 con Marta."""
        return self.written([(self.man60, 60, 0), (self.cut30, 30, 0, self.marta)])


class OneServiceTests(FollowTestBase):
    def test_the_service_changed_there_changes_here(self):
        """06-08: qui restava la manicure a 40 €, e il plugin la rimetteva anche là."""
        appt, [tw_id] = self.written()
        self.tw.edit(tw_id, service=TAGLIO_TW)
        self.echo()
        item = appt.items.get()
        self.assertEqual((item.service, item.price, item.duration_min), (self.cut30, Decimal("30.00"), 30))
        self.assertNothingToWrite()

    def test_an_unmapped_operator_is_said_and_not_undone_there(self):
        """06-08: il plugin riportava la visita all'operatrice di prima, senza avvisare nessuno."""
        appt, [tw_id] = self.written()
        self.tw.edit(tw_id, staff=NEW_STAFF)
        self.echo()
        self.assertEqual(self.items(appt), [("Manicure", "Giulia", 60, 0)])
        self.assertNothingToWrite()
        self.assertEqual(self.said("da controllare: ora è con #555001, che qui non è abbinata"), 1)
        # Una modifica qui che non c'entra non la riporta indietro.
        self.change(appt, note="allergica")
        self.assertNothingToWrite()

    def test_once_matched_the_visit_follows(self):
        appt, [tw_id] = self.written()
        self.tw.edit(tw_id, staff=NEW_STAFF, service=NEW_SERVICE)
        self.echo()
        nora, wax = self.operator("Nora"), self.color30s20
        mapping.link(self.salon, mapping.STAFF, NEW_STAFF, nora)
        mapping.link(self.salon, mapping.SERVICE, NEW_SERVICE, wax)
        self.arrive(self.tw.appointments[tw_id])  # il riallineamento rilegge la stessa cosa
        self.assertEqual(self.items(appt), [("Colore", "Nora", 60, 0)])
        appt.refresh_from_db()
        self.assertEqual(appt.operator, nora)
        self.assertNothingToWrite()

    def test_what_is_already_known_is_not_said_again(self):
        appt, [tw_id] = self.written()
        self.tw.edit(tw_id, staff=NEW_STAFF)
        self.echo()
        for _ in range(3):
            self.arrive(self.tw.appointments[tw_id])
        self.assertEqual(self.said("da controllare"), 1)
        self.tw.edit(tw_id, time="12:00")
        self.echo()
        appt.refresh_from_db()
        self.assertEqual(appt.start, aware(self.day, 12))
        self.assertEqual(self.said("da controllare"), 2)  # è cambiato altro, e l'operatrice manca ancora

    def test_the_duration_follows_when_they_change_it_there(self):
        appt, [tw_id] = self.written()
        self.tw.edit(tw_id, minutes=90)
        self.echo()
        self.assertEqual(self.items(appt), [("Manicure", "Giulia", 90, 0)])

    def test_a_duration_chosen_here_stays_when_they_change_the_operator(self):
        appt, [tw_id] = self.written([(self.man60, 100, 0)])
        self.tw.edit(tw_id, staff=MARTA_TW)  # là Marta ci mette 75 minuti
        self.echo()
        self.assertEqual(self.items(appt), [("Manicure", "Marta", 100, 0)])

    def test_the_soak_stays_when_the_duration_changes(self):
        appt, [tw_id] = self.written([(self.man60, 40, 20)])
        self.tw.edit(tw_id, minutes=75)
        self.echo()
        self.assertEqual(self.items(appt), [("Manicure", "Giulia", 55, 20)])

    def test_the_soak_of_a_service_is_not_the_one_of_another(self):
        appt, [tw_id] = self.written([(self.color30s20, 40, 20)], service_there=681300)
        self.tw.edit(tw_id, service=TAGLIO_TW)
        self.echo()
        self.assertEqual(self.items(appt), [("Taglio", "Giulia", 30, 0)])

    def test_a_placeholder_becomes_the_service_once_matched(self):
        tw_id = self.tw.add(day=self.day, time="10:00")
        self.tw.edit(tw_id, service=NEW_SERVICE)
        self.echo()
        [appt] = self.visits()
        self.assertEqual(self.items(appt), [(mapping.PLACEHOLDER_SERVICE_NAME, "Giulia", 60, 0)])
        mapping.link(self.salon, mapping.SERVICE, NEW_SERVICE, self.man60)
        self.arrive(self.tw.appointments[tw_id])
        self.assertEqual(self.items(appt), [("Manicure", "Giulia", 60, 0)])
        self.assertEqual(appt.items.get().price, Decimal("40.00"))
        self.assertNothingToWrite()

    def test_a_price_written_by_hand_on_the_placeholder_stays(self):
        tw_id = self.tw.add(day=self.day, time="10:00")
        self.tw.edit(tw_id, service=NEW_SERVICE)
        self.echo()
        [appt] = self.visits()
        appt.items.update(price=Decimal("35.00"))
        mapping.link(self.salon, mapping.SERVICE, NEW_SERVICE, self.man60)
        self.arrive(self.tw.appointments[tw_id])
        self.assertEqual((self.items(appt)[0][0], appt.items.get().price), ("Manicure", Decimal("35.00")))

    def test_a_late_announcement_does_not_bring_the_visit_back(self):
        """06-28: arrivato in ritardo, l'annuncio delle 10 riportava alle 10 una visita spostata alle 15."""
        appt, [tw_id] = self.written()
        old = dict(self.tw.appointments[tw_id])
        self.tw._stamp += dt.timedelta(minutes=5)
        self.change(appt, start=aware(self.day, 15))
        self.work()
        self.arrive(old)
        appt.refresh_from_db()
        self.assertEqual(appt.start, aware(self.day, 15))

    def test_a_visit_being_done_is_not_touched(self):
        appt, [tw_id] = self.written()
        self.change(appt, status=Appointment.Status.IN_PROGRESS)
        self.tw.edit(tw_id, time="16:00")
        self.echo()
        appt.refresh_from_db()
        self.assertEqual((appt.status, appt.start), ("in_progress", aware(self.day, 10)))
        self.assertNothingToWrite()


class MoreServicesTests(FollowTestBase):
    def test_dragged_one_at_a_time_the_visit_follows_at_the_end(self):
        appt, [first, second] = self.two_services()
        self.tw.edit(first, time="15:00")
        self.echo()
        appt.refresh_from_db()
        self.assertEqual(appt.start, aware(self.day, 10))
        self.assertEqual(self.said("là i servizi non sono più uno dopo l'altro"), 1)
        self.assertNothingToWrite()
        self.tw.edit(second, time="16:00")
        self.echo()
        appt.refresh_from_db()
        self.assertEqual(appt.start, aware(self.day, 15))
        self.assertEqual(self.items(appt), [("Manicure", "Giulia", 60, 0), ("Taglio", "Marta", 30, 0)])
        self.assertNothingToWrite()

    def test_a_service_later_in_the_day_leaves_a_wait(self):
        """L'orario occupato là è occupato anche qui, e quello lasciato è libero."""
        appt, [first, second] = self.two_services()
        self.tw.edit(second, time="12:30")
        self.echo()
        self.assertEqual(self.items(appt), [("Manicure", "Giulia", 60, 90), ("Taglio", "Marta", 30, 0)])
        self.assertNothingToWrite()
        self.tw.edit(first, time="11:30")  # poi tira dietro anche il primo
        self.echo()
        appt.refresh_from_db()
        self.assertEqual(appt.start, aware(self.day, 11, 30))
        self.assertEqual(self.items(appt), [("Manicure", "Giulia", 60, 0), ("Taglio", "Marta", 30, 0)])

    def test_a_wait_is_not_part_of_the_service_before_it(self):
        appt, [first, second] = self.two_services()
        self.tw.edit(second, time="11:30")
        self.echo()
        self.tw.edit(first, minutes=75)
        self.echo()
        self.assertEqual(self.items(appt), [("Manicure", "Giulia", 75, 15), ("Taglio", "Marta", 30, 0)])
        self.assertEqual(self.said("da controllare"), 0)

    def test_what_is_only_here_keeps_its_place_before_the_others(self):
        """La manicure là l'hanno tolta: spostando il taglio, qui si spostano tutti e due."""
        appt, [first, second] = self.two_services()
        self.tw.edit(first, state="canceled")
        self.echo()
        self.tw.edit(second, time="16:00")
        self.echo()
        appt.refresh_from_db()
        self.assertEqual(appt.start, aware(self.day, 15))
        self.assertEqual(self.items(appt), [("Manicure", "Giulia", 60, 0), ("Taglio", "Marta", 30, 0)])

    def test_a_longer_first_service_pushes_the_second_and_says_so(self):
        appt, [first, second] = self.two_services()
        self.tw.edit(first, minutes=75)  # là si sovrappone al taglio, che resta alle 11
        self.echo()
        self.assertEqual(self.items(appt), [("Manicure", "Giulia", 75, 0), ("Taglio", "Marta", 30, 0)])
        self.assertEqual(self.said("da controllare"), 1)
        self.assertNothingToWrite()
        self.tw.edit(second, time="11:15")
        self.echo()
        self.assertEqual(self.said("da controllare"), 1)
        self.assertEqual(TreatwellAppointment.objects.get(item_order=1).asked, {})

    def test_moved_together_to_another_day_it_is_still_the_same_visit(self):
        """06-13: Treatwell cambia giorno a tutti insieme, con id nuovi e tutti alla stessa ora."""
        appt, ids = self.two_services()
        other = self.day + dt.timedelta(days=1)
        self.tw.move_customer(5001, self.date, other.isoformat(), "12:00")
        self.echo()
        [visit] = self.visits()
        self.assertEqual((visit.pk, visit.status, visit.start), (appt.pk, "confirmed", aware(other, 12)))
        self.assertEqual(self.items(visit), [("Manicure", "Giulia", 60, 0), ("Taglio", "Marta", 30, 0)])
        self.assertNothingToWrite()
        alive = TreatwellAppointment.objects.filter(remote_state="booked", appointment=appt)
        self.assertEqual(list(alive.order_by("item_order").values_list("item_order", flat=True)), [0, 1])

    def test_a_service_dropped_there_stays_here_and_is_said(self):
        appt, [first, second] = self.two_services()
        self.tw.edit(second, state="canceled")
        self.echo()
        appt.refresh_from_db()
        self.assertEqual((appt.status, len(self.items(appt))), ("confirmed", 2))
        self.assertEqual(self.said("è stato tolto un servizio"), 1)
        self.assertNothingToWrite()

    def test_a_service_dropped_here_after_a_move_there_is_not_forgotten(self):
        """Il primo appuntamento di quel servizio l'ha tolto Treatwell, l'ultimo noi: rimesso qui, si riprenota."""
        appt, _ = self.two_services()
        other = self.day + dt.timedelta(days=1)
        self.tw.move_customer(5001, self.date, other.isoformat(), "12:00")
        self.echo()
        with self.captureOnCommitCallbacks(execute=True):
            appt.items.filter(service=self.cut30).delete()
        self.work()
        self.echo()
        self.assertEqual(len(self.tw.booked()), 1)
        with self.captureOnCommitCallbacks(execute=True):
            appt.items.create(service=self.cut30, operator=self.marta, duration_min=30, price=30, order=1)
        self.work()
        self.assertEqual(len(self.tw.booked()), 2)


class MovedToAnotherDayTests(FollowTestBase):
    """06-13: annullata qui con la caparra «da rimborsare», e rinata senza caparra né note."""

    def setUp(self):
        super().setUp()
        self.appt, _ = self.written()
        self.change(self.appt, deposit_status=Deposit.PAID, deposit_amount=Decimal("20.00"), note="Porta la figlia")
        self.other = self.day + dt.timedelta(days=1)
        self.tw.move_customer(5001, self.date, self.other.isoformat(), "12:00")

    def assertMoved(self):
        [visit] = self.visits()
        self.assertEqual((visit.pk, visit.status, visit.start), (self.appt.pk, "confirmed", aware(self.other, 12)))
        self.assertEqual((visit.deposit_status, visit.note, visit.cancel_reason), (Deposit.PAID, "Porta la figlia", ""))
        self.assertNothingToWrite()

    def test_it_is_the_same_visit(self):
        self.echo()
        self.assertMoved()
        self.assertEqual(self.said("spostato sul gestionale esterno"), 1)

    def test_even_when_the_two_halves_arrive_apart(self):
        gone, born = self.tw.news()
        self.arrive(gone)
        self.assertEqual(self.visits()[0].status, "cancelled")
        self.arrive(born)
        self.assertMoved()

    def test_in_the_other_order_too(self):
        gone, born = self.tw.news()
        self.arrive(born, gone)
        self.assertMoved()

    def test_a_booking_of_another_customer_is_another_visit(self):
        gone, born = self.tw.news()
        self.tw.customers[5002] = {"id": 5002, "full_name": "Bea S", "phone": "+393330000002"}
        self.arrive(gone, {**born, "customer_id": 5002, "customer_full_name": "Bea S", "customer_phone_number": "+393330000002"})
        mine, hers = self.visits()
        self.assertEqual((mine.status, mine.deposit_status), ("cancelled", Deposit.REFUND_DUE))
        self.assertEqual((hers.client, hers.status), (self.bea, "confirmed"))

    def test_after_ten_minutes_it_is_a_new_booking(self):
        gone, born = self.tw.news()
        self.arrive(gone)
        TreatwellAppointment.objects.update(updated_at=timezone.now() - dt.timedelta(minutes=11))
        self.arrive(born)
        self.assertEqual([v.status for v in self.visits()], ["cancelled", "confirmed"])


class MovedByUsTests(FollowTestBase):
    def setUp(self):
        super().setUp()
        self.other = self.day + dt.timedelta(days=1)

    def interrupted(self):
        """Il plugin prende in carico l'operazione, la esegue e si scollega: l'esito non arriva mai."""
        self.tw._stamp = timezone.now()   # quello che scriviamo noi è di adesso
        [claimed] = outbound.claim(self.salon.id)
        return asyncio.run(self.driver.execute(claimed))

    def back_online(self):
        TreatwellOp.objects.filter(status="sent").update(sent_at=timezone.now() - dt.timedelta(minutes=6))
        self.work()
        self.echo()
        self.work()

    def test_our_own_move_is_not_a_dropped_service(self):
        """06-26: dopo uno spostamento fatto da qui il registro diceva «è stato tolto un servizio»."""
        appt, _ = self.two_services()
        self.tw._stamp = timezone.now() + dt.timedelta(seconds=5)   # gli annunci arrivano dopo l'esito
        self.change(appt, start=aware(self.other, 10))
        self.work()
        self.echo()
        self.work()
        self.assertEqual(self.said("è stato tolto un servizio"), 0)
        self.assertEqual([v.status for v in self.visits()], ["confirmed"])
        self.assertEqual(self.ops(), [("book", "done"), ("move", "done")])

    def test_seen_before_its_outcome_it_does_not_cancel_the_visit(self):
        appt, _ = self.written()
        self.change(appt, start=aware(self.other, 10))
        self.assertTrue(self.interrupted()["ok"])
        for news in self.tw.news():
            self.arrive(news)
            self.assertEqual([(v.pk, v.status) for v in self.visits()], [(appt.pk, "confirmed")])
        self.assertEqual(self.said("annullato sul gestionale esterno"), 0)
        self.back_online()
        self.assertEqual(self.tw.booked(), [(self.other.isoformat(), "10:00", GIULIA_TW, 5001)])
        self.assertEqual([(v.pk, v.start) for v in self.visits()], [(appt.pk, aware(self.other, 10))])
        self.assertNothingToWrite()

    def test_a_move_left_halfway_is_finished_and_not_followed(self):
        """Cambiato il giorno, i due servizi restano là alla stessa ora: non l'ha deciso la reception."""
        appt, _ = self.two_services()
        self.change(appt, start=aware(self.other, 10))
        self.tw.fail("PUT", r"/appointments/\d+\.json$", times=9)
        self.assertFalse(self.interrupted()["ok"])
        self.assertEqual([b[1] for b in self.tw.booked()], ["10:00", "10:00"])
        self.echo()
        self.assertEqual(self.said("da controllare"), 0)
        self.tw.failures.clear()
        self.back_online()
        self.assertEqual(
            self.tw.booked(),
            [(self.other.isoformat(), "10:00", GIULIA_TW, 5001), (self.other.isoformat(), "11:00", MARTA_TW, 5001)],
        )
        self.assertEqual([(v.pk, v.start) for v in self.visits()], [(appt.pk, aware(self.other, 10))])

    def test_what_the_reception_does_after_a_broken_attempt_is_followed(self):
        appt, [tw_id] = self.written()
        self.change(appt, start=aware(self.day, 15))
        self.assertTrue(self.interrupted()["ok"])
        self.tw._stamp = timezone.now() + dt.timedelta(minutes=30)
        self.tw.edit(tw_id, time="17:00")
        self.echo()
        self.back_online()
        appt.refresh_from_db()
        self.assertEqual(appt.start, aware(self.day, 17))
        self.assertEqual(self.tw.booked(), [(self.date, "17:00", GIULIA_TW, 5001)])


class ClosedThereTests(FollowTestBase):
    def test_put_back_there_it_is_back_here(self):
        """06-16: restava annullata qui, e l'app rivendeva l'orario."""
        appt, [tw_id] = self.written()
        self.change(appt, deposit_status=Deposit.PAID, deposit_amount=Decimal("20.00"))
        self.tw.edit(tw_id, state="canceled")
        self.echo()
        appt.refresh_from_db()
        self.assertEqual((appt.status, appt.deposit_status), ("cancelled", Deposit.REFUND_DUE))
        self.tw.edit(tw_id, state="booked", time="11:00")
        self.echo()
        appt.refresh_from_db()
        self.assertEqual((appt.status, appt.deposit_status, appt.start), ("confirmed", Deposit.PAID, aware(self.day, 11)))
        self.assertEqual(appt.cancel_reason, "")
        self.assertTrue(ActivityLog.objects.filter(type="appointment.restored", payload__source="treatwell").exists())
        self.assertNothingToWrite()

    def test_cancelled_here_and_active_there_is_a_new_booking(self):
        """L'ha annullata il salone: quella resta annullata, ma l'orario là è preso."""
        appt, [tw_id] = self.written()
        with self.captureOnCommitCallbacks(execute=True):
            cancel_appointment(appt, reason="chiusura")
        self.work()
        self.echo()
        self.tw._stamp = timezone.now() + dt.timedelta(minutes=5)
        self.tw.edit(tw_id, state="booked")
        self.echo()
        self.assertEqual(sorted(v.status for v in self.visits()), ["cancelled", "confirmed"])
        self.assertEqual(self.said("Prenotazione dal gestionale esterno"), 1)

    def test_a_no_show_there_keeps_the_deposit_and_counts(self):
        """06-20: la caparra restava «pagata» e l'affidabilità non se ne accorgeva."""
        appt, [tw_id] = self.written()
        self.change(appt, deposit_status=Deposit.PAID, deposit_amount=Decimal("20.00"))
        before = self.anna.reliability
        self.tw.edit(tw_id, state="missed")
        self.echo()
        appt.refresh_from_db()
        self.anna.refresh_from_db()
        self.assertEqual((appt.status, appt.deposit_status), ("no_show", Deposit.FORFEITED))
        self.assertLess(self.anna.reliability, before)
        self.assertTrue(ActivityLog.objects.filter(type="appointment.no_show").exists())
        # Segnata per sbaglio, torna com'era.
        self.tw.edit(tw_id, state="booked")
        self.echo()
        appt.refresh_from_db()
        self.anna.refresh_from_db()
        self.assertEqual((appt.status, appt.deposit_status), ("confirmed", Deposit.PAID))
        self.assertEqual(self.anna.reliability, before)


class BothSidesTests(FollowTestBase):
    """La stessa visita cambiata di qua e di là a plugin spento: vale l'ultima modifica."""

    def later_there(self):
        self.tw._stamp = timezone.now() + dt.timedelta(minutes=30)

    def test_ours_was_later(self):
        appt, [tw_id] = self.written()
        self.tw.edit(tw_id, time="14:00")
        self.change(appt, start=aware(self.day, 16))
        self.echo()
        self.work()
        appt.refresh_from_db()
        self.assertEqual(appt.start, aware(self.day, 16))
        self.assertEqual(self.tw.booked(), [(self.date, "16:00", GIULIA_TW, 5001)])

    def test_theirs_was_later(self):
        appt, [tw_id] = self.written()
        self.change(appt, start=aware(self.day, 16))
        self.later_there()
        self.tw.edit(tw_id, time="14:00")
        self.echo()
        self.work()
        appt.refresh_from_db()
        self.assertEqual(appt.start, aware(self.day, 14))
        self.assertEqual(self.tw.booked(), [(self.date, "14:00", GIULIA_TW, 5001)])

    def test_two_different_changes_are_both_kept(self):
        """Là cambiano l'operatrice, qui dopo si sposta l'orario: restano tutte e due."""
        appt, [tw_id] = self.written()
        self.tw.edit(tw_id, staff=MARTA_TW)
        self.change(appt, start=aware(self.day, 16))
        self.echo()
        self.work()
        appt.refresh_from_db()
        self.assertEqual((appt.start, appt.operator), (aware(self.day, 16), self.marta))
        self.assertEqual(self.tw.booked(), [(self.date, "16:00", MARTA_TW, 5001)])

    def test_the_same_thing_changed_twice_is_the_last_one(self):
        nora = self.operator("Nora")
        mapping.link(self.salon, mapping.STAFF, NEW_STAFF, nora)
        appt, [tw_id] = self.written()
        self.tw.edit(tw_id, staff=MARTA_TW, service=TAGLIO_TW)
        with self.captureOnCommitCallbacks(execute=True):
            appt.items.update(operator=nora, service=self.color30s20)
            self.change(appt, operator=nora)
        self.echo()
        self.assertEqual(self.items(appt), [("Colore", "Nora", 60, 0)])

    def test_a_visit_made_longer_here_after_they_moved_one_of_its_services(self):
        """Qui si allunga la manicure, là prima l'avevano anticipata: torna alle 10 anche là."""
        appt, [first, second] = self.two_services()
        self.tw.edit(first, time="09:00")
        with self.captureOnCommitCallbacks(execute=True):
            appt.items.filter(order=0).update(duration_min=90)
            self.change(appt, note="unghie lunghe")
        self.echo()
        self.work()
        self.assertEqual(
            self.tw.booked(), [(self.date, "10:00", GIULIA_TW, 5001), (self.date, "11:30", MARTA_TW, 5001)]
        )

    def test_moved_there_to_another_day_and_here_later(self):
        """Là l'appuntamento ha cambiato id: la nostra modifica in coda lo cercava con quello di prima."""
        appt, _ = self.written()
        other = self.day + dt.timedelta(days=1)
        self.tw.move_customer(5001, self.date, other.isoformat(), "12:00")
        self.change(appt, start=aware(self.day, 16))
        self.echo()
        [op] = TreatwellOp.objects.filter(status="pending")
        self.assertEqual(op.payload["treatwell_ids"], [a["id"] for a in self.tw.appointments.values() if a["state"] == "booked"])
        self.work()
        self.echo()
        self.assertEqual(self.tw.booked(), [(self.date, "16:00", GIULIA_TW, 5001)])
        self.assertEqual([(v.pk, v.status, v.start) for v in self.visits()], [(appt.pk, "confirmed", aware(self.day, 16))])

    def test_cancelled_there_while_we_were_moving_it(self):
        appt, [tw_id] = self.written()
        self.change(appt, start=aware(self.day, 16))
        self.later_there()
        self.tw.edit(tw_id, state="canceled")
        self.echo()
        self.work()
        appt.refresh_from_db()
        self.assertEqual((appt.status, self.tw.booked()), ("cancelled", []))
        self.assertEqual(self.ops(status="pending"), [])

    def test_without_writes_the_visit_follows_and_nothing_is_queued(self):
        appt, [tw_id] = self.written()
        TreatwellConnection.objects.filter(pk=self.conn.pk).update(writes_enabled=False)
        self.conn.refresh_from_db()
        signals.forget_cache(self.salon.id)
        self.change(appt, start=aware(self.day, 16))  # in prova: là non va
        self.tw.edit(tw_id, staff=MARTA_TW)
        self.echo()
        appt.refresh_from_db()
        self.assertEqual((appt.start, appt.operator), (aware(self.day, 16), self.marta))
        # La differenza d'orario non diventa «va bene così».
        self.assertEqual(TreatwellAppointment.objects.get().asked, {})


class ErrorsTests(FollowTestBase):
    def test_an_error_on_one_visit_leaves_the_others(self):
        appt, [tw_id] = self.written()
        other = self.tw.add(day=self.day, time="17:00")
        self.tw.edit(tw_id, time="12:00")
        broken = mock.patch.object(inbound, "Follow", side_effect=RuntimeError("boom"))
        with broken as called, self.assertLogs("youty.treatwell", "ERROR"):
            report = self.echo()
        self.assertTrue(called.called)
        self.assertEqual((report["created"], len(report["errors"])), (1, 1))
        self.assertTrue(TreatwellAppointment.objects.filter(treatwell_id=other).exists())
