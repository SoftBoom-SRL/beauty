"""Lista d'attesa: iscrizione dall'app, elenco dello staff, avvisi quando uno slot si libera.

Le classi con un reperto della caccia del 22/09 nella docstring (NN-MM)
descrivono il comportamento giusto: prima delle correzioni fallivano.
"""

import datetime as dt

from django.utils import timezone

from apps.core.models import ActivityLog, OutboxEvent
from common.testing import bearer, client_bearer, post_json

from ..models import WaitlistEntry
from ..services.appointments import create_appointment
from ..services.transitions import cancel_appointment
from .base import AgendaTestBase, MessagesTestBase, RealShiftsTestBase, _aware


class WaitlistTests(AgendaTestBase):
    """Lista d'attesa: iscrizione, elenco, cancellazione e abbinamento allo slot libero."""

    def setUp(self):
        from apps.accounts.models import Membership, Role, User

        self.client_auth = client_bearer(self.client_obj)
        user = User.objects.create_user(email="desk@theparlour.it", password="x" * 10)
        role = Role.objects.create(salon=self.salon, name="Front desk di prova", scopes=["agenda"])
        Membership.objects.create(user=user, salon=self.salon, role=role)
        self.staff_auth = bearer(user, self.salon)

    def _subscribe(self, body):
        return post_json(self.client, "/api/agenda/client/waitlist", body, **self.client_auth)

    def test_subscribe_list_and_leave(self):
        res = self._subscribe({"service_id": self.svc60.id, "preference": "morning"})
        self.assertEqual(res.status_code, 200, res.content)
        entry_id = res.json()["id"]
        self.assertEqual(res.json()["status"], WaitlistEntry.Status.ACTIVE)

        listed = self.client.get("/api/agenda/waitlist", **self.staff_auth)
        self.assertEqual([e["id"] for e in listed.json()], [entry_id])
        self.assertEqual(listed.json()[0]["client_name"], self.client_obj.full_name)

        marked = self.client.post(
            f"/api/agenda/waitlist/{entry_id}/contacted", **self.staff_auth
        )
        self.assertEqual(marked.json()["status"], WaitlistEntry.Status.CONTACTED)
        # resta in elenco, segnata (09-14)
        listed = self.client.get("/api/agenda/waitlist", **self.staff_auth).json()
        self.assertEqual([(e["id"], e["status"]) for e in listed], [(entry_id, "contacted")])

        gone = self.client.delete(
            f"/api/agenda/client/waitlist/{entry_id}", **self.client_auth
        )
        self.assertEqual(gone.status_code, 200, gone.content)
        self.assertFalse(WaitlistEntry.objects.filter(id=entry_id).exists())
        # la cancellazione lascia traccia: l'operatrice sa perché è sparita
        self.assertTrue(
            ActivityLog.objects.filter(salon=self.salon, type="waitlist.deleted").exists()
        )

    def test_bad_preference_and_bad_days_are_refused(self):
        self.assertEqual(
            self._subscribe({"service_id": self.svc60.id, "preference": "quandocapita"}).status_code,
            400,
        )
        self.assertEqual(
            self._subscribe(
                {"service_id": self.svc60.id, "preference": "exact", "exact_days": [9]}
            ).status_code,
            400,
        )

    def test_a_freed_slot_names_the_people_waiting_for_that_service(self):
        self._no_automation_delay()
        mine = WaitlistEntry.objects.create(
            salon=self.salon, client=self.bea, service=self.svc60, operator=self.op1
        )
        any_operator = WaitlistEntry.objects.create(
            salon=self.salon, client=self.bea, service=self.svc60
        )
        other_service = WaitlistEntry.objects.create(
            salon=self.salon, client=self.bea, service=self.svc30
        )
        contacted = WaitlistEntry.objects.create(
            salon=self.salon, client=self.bea, service=self.svc60,
            status=WaitlistEntry.Status.CONTACTED,
        )
        with self._windows({self.op1.id: [(9 * 60, 18 * 60)]}):
            appointment = create_appointment(
                self.salon, self.client_obj,
                [{"service_id": self.svc60.id, "operator_id": self.op1.id}],
                _aware(self.day, 10), via="dashboard",
            )
            cancel_appointment(appointment)
        freed = OutboxEvent.objects.filter(event_type="slot.freed").latest("id")
        self.assertEqual(
            set(freed.payload["matching_waitlist"]), {mine.id, any_operator.id}
        )
        self.assertNotIn(other_service.id, freed.payload["matching_waitlist"])
        self.assertNotIn(contacted.id, freed.payload["matching_waitlist"])


class LateJoinerOfTheWaitlistTests(MessagesTestBase):
    """03-10: chi si è messa in lista mentre lo slot era occupato viene avvisata."""

    def test_only_who_joined_after_the_booking_hears_of_it(self):
        before = WaitlistEntry.objects.create(salon=self.salon, client=self.bea, service=self.svc60)
        WaitlistEntry.objects.filter(pk=before.pk).update(created_at=timezone.now() - dt.timedelta(hours=1))
        appointment = self._book(10)
        later = WaitlistEntry.objects.create(salon=self.salon, client=self.bea, service=self.svc60)
        cancel_appointment(appointment, actor=self.user)
        (event,) = self._pending("slot:")
        self.assertEqual(event.payload["matching_waitlist"], [later.id])

    def test_nobody_new_nothing_said(self):
        early = WaitlistEntry.objects.create(salon=self.salon, client=self.bea, service=self.svc60)
        WaitlistEntry.objects.filter(pk=early.pk).update(created_at=timezone.now() - dt.timedelta(hours=1))
        appointment = self._book(10)
        cancel_appointment(appointment, actor=self.user)
        self.assertEqual(self._pending("slot:"), [])


class OncePlacedTests(MessagesTestBase):
    """01-03 della revisione del 22/12/2026: chi ha preso il posto non è più in lista d'attesa.

    Bea prenotava il servizio che aspettava e restava in elenco: i posti
    liberati continuavano a essere proposti a lei.
    """

    def _waits(self, **fields):
        return WaitlistEntry.objects.create(salon=self.salon, client=self.bea, service=self.svc60, **fields)

    def _bea_books(self, hour=15, operator=None, **kwargs):
        return create_appointment(
            self.salon, self.bea,
            [{"service_id": self.svc60.id, "operator_id": (operator or self.op1).id}],
            _aware(self.day, hour), via="dashboard", actor=self.user, **kwargs,
        )

    def _lists(self):
        """(elenco del banco, elenco dell'app di Bea)"""
        desk = self.client.get("/api/agenda/waitlist", **self.auth).json()
        app = self.client.get("/api/agenda/client/waitlist", **client_bearer(self.bea)).json()
        return [e["id"] for e in desk], [e["id"] for e in app]

    def _matched_when_sofia_cancels(self):
        appointment = self._book(10)
        self._all_sent()
        cancel_appointment(appointment, actor=self.user)
        (event,) = self._pending("slot:")
        return event.payload["matching_waitlist"]

    def test_who_booked_leaves_both_lists_and_the_announcements(self):
        self._waits()
        self._waits(status=WaitlistEntry.Status.CONTACTED)
        self._bea_books()
        self.assertEqual(self._lists(), ([], []))
        self.assertEqual(self._matched_when_sofia_cancels(), [])

    def test_a_cancelled_visit_puts_her_back_but_not_on_her_own_slot(self):
        entry = self._waits()
        visit = self._bea_books()
        self._all_sent()
        cancel_appointment(visit, by_client=True)
        self.assertEqual(self._lists(), ([entry.id], [entry.id]))
        (own,) = self._pending("slot:")
        self.assertEqual(own.payload["matching_waitlist"], [])  # le 15 le ha appena lasciate lei
        self._all_sent()
        self.assertEqual(self._matched_when_sofia_cancels(), [entry.id])

    def test_undoing_the_booking_puts_her_back(self):
        entry = self._waits()
        self._bea_books()
        self.assertEqual(self._undo().status_code, 200)
        self.assertEqual(self._lists(), ([entry.id], [entry.id]))

    def test_another_operator_or_another_service_is_not_what_she_waits_for(self):
        self.op2.services.add(self.svc60)
        with_giulia = self._waits(operator=self.op1)
        copper = WaitlistEntry.objects.create(salon=self.salon, client=self.bea, service=self.svc30)
        self._waits(operator=self.op2)
        self._waits()
        self._bea_books(operator=self.op2)
        self.assertEqual(self._lists()[0], [with_giulia.id, copper.id])

    def test_a_visit_she_already_had_does_not_count(self):
        """Ha il posto delle 15 e si mette in lista sperando in uno prima."""
        self._bea_books()
        entry = self._waits()
        self.assertEqual(self._lists(), ([entry.id], [entry.id]))
        self.assertEqual(self._matched_when_sofia_cancels(), [entry.id])

    def test_a_service_split_off_her_visit_is_still_the_one_she_had(self):
        """N. 4 della revisione del 23/12/2026: staccata la manicure, Bea spariva dalla lista."""
        from ..services.appointments import split_appointment

        visit = create_appointment(
            self.salon, self.bea,
            [{"service_id": s.id, "operator_id": self.op1.id} for s in (self.svc30, self.svc60)],
            _aware(self.day, 14), via="dashboard", actor=self.user,
        )
        entry = self._waits()
        _, piece = split_appointment(visit, visit.items.get(service=self.svc60).id, _aware(self.day, 17), actor=self.user)
        self.assertEqual(piece.booked_at, visit.created_at)
        self.assertEqual(self._lists(), ([entry.id], [entry.id]))
        self.assertEqual(self._matched_when_sofia_cancels(), [entry.id])

    def test_another_location_is_not_what_she_waits_for(self):
        from apps.core.models import Location

        centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        mare = Location.objects.create(salon=self.salon, name="Mare")
        at_centro = self._waits(location=centro)
        at_mare = self._waits(location=mare)
        self._waits()
        self._bea_books(location=mare)
        self.assertEqual(self._lists()[0], [at_centro.id])
        # una visita senza sede è nella principale
        self._bea_books(17)
        self.assertEqual(self._lists()[0], [])
        self.assertNotEqual(at_mare.id, at_centro.id)


class ContactedTests(MessagesTestBase):
    """09-14 della revisione del 22/12/2026: chi è segnata «Contattata» si ritrova in elenco.

    Il pannello la mostrava in fondo con «Proponi», ma alla riapertura non
    c'era più: se richiamava per dire di sì non la si poteva proporre da lì, e un
    clic sbagliato la toglieva per sempre dalla lista e dagli annunci.
    """

    def _mark(self, entry, what="contacted"):
        res = post_json(self.client, f"/api/agenda/waitlist/{entry.id}/{what}", {}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def _listed(self):
        return {e["id"]: e["status"] for e in self.client.get("/api/agenda/waitlist", **self.auth).json()}

    def test_she_stays_two_weeks_after_the_call(self):
        entry = WaitlistEntry.objects.create(salon=self.salon, client=self.bea, service=self.svc60)
        self.assertIsNotNone(self._mark(entry)["contacted_at"])
        self.assertEqual(self._listed(), {entry.id: "contacted"})
        for days, seen in ((13, True), (15, False)):
            WaitlistEntry.objects.filter(pk=entry.pk).update(contacted_at=timezone.now() - dt.timedelta(days=days))
            self.assertEqual(entry.id in self._listed(), seen, f"dopo {days} giorni")

    def test_who_was_contacted_before_the_date_existed_does_not_come_back(self):
        WaitlistEntry.objects.create(
            salon=self.salon, client=self.bea, service=self.svc60, status=WaitlistEntry.Status.CONTACTED,
        )
        self.assertEqual(self._listed(), {})

    def test_back_to_waiting_she_hears_of_the_freed_slots_again(self):
        entry = WaitlistEntry.objects.create(salon=self.salon, client=self.bea, service=self.svc60)
        self._mark(entry)
        back = self._mark(entry, "waiting")
        self.assertEqual((back["status"], back["contacted_at"]), ("active", None))
        self._mark(entry, "waiting")  # due clic: una riga sola nel registro
        self.assertEqual(ActivityLog.objects.filter(salon=self.salon, type="waitlist.waiting").count(), 1)
        appointment = self._book(10)
        self._all_sent()
        cancel_appointment(appointment, actor=self.user)
        (event,) = self._pending("slot:")
        self.assertEqual(event.payload["matching_waitlist"], [entry.id])


class FreedPieceForWhoCanUseItTests(RealShiftsTestBase):
    """01-04 della revisione del 22/12/2026: il pezzo liberato si propone solo a chi ci può stare."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # Giulia fa tutto, Marta solo la manicure
        cls.marta.services.set([cls.man60])

    def _waits(self, service, **fields):
        return WaitlistEntry.objects.create(salon=self.salon, client=self.bea, service=service, **fields).id

    def _visit(self, items, hour=10, **kwargs):
        return create_appointment(
            self.salon, self.anna, [{"service_id": s.id, "operator_id": op.id} for s, op in items],
            _aware(self.day, hour), via="dashboard", **kwargs,
        )

    def _freed_by_cancelling(self, visit):
        """{operatrice: chi viene avvisata} dopo aver annullato la visita di Anna."""
        cancel_appointment(visit)
        return {
            e.payload["operator_id"]: e.payload["matching_waitlist"]
            for e in OutboxEvent.objects.filter(event_type="slot.freed", payload__appointment_id=visit.id)
        }

    def test_each_piece_is_offered_only_for_what_that_operator_does(self):
        cut, manicure = self._waits(self.cut30), self._waits(self.man60)
        freed = self._freed_by_cancelling(self._visit([(self.cut30, self.giulia), (self.man60, self.marta)]))
        # nei 30' di Giulia la manicure (60') non ci sta; Marta il taglio non lo fa
        self.assertEqual(freed, {self.giulia.id: [cut], self.marta.id: [manicure]})

    def test_the_duration_is_the_one_of_the_location(self):
        from apps.catalog.models import ServiceLocationOverride
        from apps.core.models import Location

        Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        mare = Location.objects.create(salon=self.salon, name="Mare")
        entry = self._waits(self.cut30, location=mare)
        at_ten, at_noon, at_two = (
            self._visit([(self.cut30, self.giulia)], hour, location=mare) for hour in (10, 12, 14)
        )
        self.assertEqual(self._freed_by_cancelling(at_ten), {self.giulia.id: [entry]})
        # a Mare il taglio passa a 60': i 30' della visita presa prima non bastano più
        row = ServiceLocationOverride.objects.create(service=self.cut30, location=mare, duration_min=60)
        self.assertEqual(self._freed_by_cancelling(at_noon), {self.giulia.id: []})
        # e dove il servizio non si prenota più, non si propone
        row.duration_min, row.available = None, False
        row.save()
        self.assertEqual(self._freed_by_cancelling(at_two), {self.giulia.id: []})

    def test_a_service_nobody_is_set_for_is_offered_as_before(self):
        """Chi usa solo l'agenda, senza dire chi fa cosa, non smette di avvisare la lista d'attesa."""
        self.cut30.operators.clear()
        entry = self._waits(self.cut30)
        visit = self._visit([(self.cut30, self.giulia)], any_operator=True)
        self.assertEqual(self._freed_by_cancelling(visit), {self.giulia.id: [entry]})


class WaitlistByLocationTests(MessagesTestBase):
    """Rilievo #1: la lista d'attesa conosce la sede.

    L'iscrizione non aveva sede e il posto liberato in una sede veniva proposto
    a tutte, senza dire dove: la cliente di Milano riceveva «si è liberato un
    posto alle 10» per una visita annullata a Monza. Ora la cliente sceglie la
    sede (solo con più sedi prenotabili); senza sede vale per qualsiasi sede,
    come le iscrizioni di prima.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from apps.core.models import Location

        cls.milano = Location.objects.create(salon=cls.salon, name="Milano", is_default=True)
        cls.monza = Location.objects.create(salon=cls.salon, name="Monza", bookable_online=True)
        cls.fiera = Location.objects.create(salon=cls.salon, name="Fiera")

    def _subscribe(self, **body):
        return post_json(
            self.client, "/api/agenda/client/waitlist",
            {"service_id": self.svc60.id, "preference": "any", **body}, **client_bearer(self.bea),
        )

    def _matched_when_freed(self, location=None):
        appointment = self._book(10, location=location)
        self._all_sent()
        cancel_appointment(appointment, actor=self.user)
        (event,) = self._pending("slot:")
        return set(event.payload["matching_waitlist"])

    def test_the_client_chooses_the_location_and_hears_only_of_it(self):
        res = self._subscribe(location_id=self.monza.id)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.json()["location_id"], res.json()["location_name"]), (self.monza.id, "Monza"))
        at_monza = res.json()["id"]
        anywhere = WaitlistEntry.objects.create(salon=self.salon, client=self.bea, service=self.svc60)
        at_milano = WaitlistEntry.objects.create(
            salon=self.salon, client=self.bea, service=self.svc60, location=self.milano,
        )
        matched = self._matched_when_freed(self.monza)
        self.assertEqual(matched, {at_monza, anywhere.id})
        self.assertNotIn(at_milano.id, matched)

    def test_a_visit_without_a_location_is_in_the_main_one(self):
        at_milano = WaitlistEntry.objects.create(
            salon=self.salon, client=self.bea, service=self.svc60, location=self.milano,
        )
        WaitlistEntry.objects.create(salon=self.salon, client=self.bea, service=self.svc60, location=self.monza)
        self.assertEqual(self._matched_when_freed(), {at_milano.id})

    def test_without_a_location_it_is_any_location_as_before(self):
        res = self._subscribe()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIsNone(res.json()["location_id"])
        self.assertIsNone(res.json()["location_name"])
        self.assertEqual(self._matched_when_freed(self.monza), {res.json()["id"]})

    def test_a_location_not_open_online_or_of_another_salon_is_refused(self):
        from apps.core.models import Location, Salon

        self.assertEqual(self._subscribe(location_id=self.fiera.id).status_code, 400)
        other = Salon.objects.create(name="Altro", slug="altro-attesa")
        foreign = Location.objects.create(salon=other, name="Fuori", is_default=True)
        self.assertEqual(self._subscribe(location_id=foreign.id).status_code, 404)
        self.assertFalse(WaitlistEntry.objects.exists())

    def test_a_service_not_bookable_at_the_location_is_refused(self):
        """A Monza il servizio non si prenota (`ServiceLocationOverride.available` falso): l'iscrizione
        nasceva lo stesso e non riceveva mai un posto. Ora è il 400 della prenotazione dalla web app."""
        from apps.catalog.models import ServiceLocationOverride

        from ..services.occupancy import UNAVAILABLE_AT_LOCATION_MESSAGE

        ServiceLocationOverride.objects.create(service=self.svc60, location=self.monza, available=False)
        res = self._subscribe(location_id=self.monza.id)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["detail"], UNAVAILABLE_AT_LOCATION_MESSAGE)
        self.assertFalse(WaitlistEntry.objects.exists())
        # dove si prenota, e senza sede (qualsiasi sede), come prima
        self.assertEqual(self._subscribe(location_id=self.milano.id).status_code, 200)
        self.assertEqual(self._subscribe().status_code, 200)
        self.assertEqual(WaitlistEntry.objects.count(), 2)
