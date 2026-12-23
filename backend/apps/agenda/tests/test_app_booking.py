"""La prenotazione dall'app: mandata due volte fa una visita sola, i servizi hanno anche il
nome inglese, e la risposta dice se la conferma arriva su WhatsApp."""

from unittest import mock

from django.test import override_settings

from apps.core.models import OutboxEvent, Salon, SubmittedRequest

from ..models import Appointment
from ..services import transitions
from .base import RealShiftsTestBase, aware

BOOKINGS = "/api/agenda/client/appointments"


class SentTwiceTests(RealShiftsTestBase):
    """La risposta della prima richiesta si perde: l'app (o il browser) la rimanda con la stessa chiave
    (12-02 della revisione del 22/12/2026)."""

    def send(self, key="k1", hour=18, client=None, **extra):
        body = {
            "items": [{"service_id": self.cut30.id, "operator_id": None}],
            "start": aware(self.day, hour).isoformat(), "request_key": key, **extra,
        }
        return self.post(BOOKINGS, body, self.client_auth(client))

    def visits(self):
        return Appointment.objects.filter(client=self.anna)

    def test_the_same_request_gives_back_the_visit_it_made(self):
        with mock.patch("apps.agenda.services.deposits.send_deposit_link") as send_link:
            first = self.send()
            self.assertEqual(first.status_code, 200, first.content)
            again = self.send()
        self.assertEqual((again.status_code, again.json()["id"]), (200, first.json()["id"]))
        self.assertEqual(self.visits().count(), 1)
        # un messaggio e un link della caparra, non due
        self.assertEqual(OutboxEvent.objects.filter(event_type="appointment.created").count(), 1)
        send_link.assert_called_once()

    def test_another_key_is_another_booking(self):
        self.assertEqual(self.send("k1").status_code, 200)
        self.assertEqual(self.send("k2", hour=11).status_code, 200)
        self.assertEqual(self.visits().count(), 2)

    def test_the_note_written_before_the_second_tap_is_kept(self):
        visit = Appointment.objects.get(pk=self.send(client_note="Arrivo tardi").json()["id"])
        again = self.send(client_note=" Sono allergica al nichel ")
        self.assertEqual((again.status_code, again.json()["id"]), (200, visit.id))
        visit.refresh_from_db()
        self.assertEqual(visit.client_note, "Sono allergica al nichel")

    def test_a_refused_booking_can_be_sent_again(self):
        taken = [self.book(self.bea, op, aware(self.day, 18), [(self.cut30, 30, 0)]) for op in (self.giulia, self.marta)]
        self.assertEqual(self.send().status_code, 409)
        self.assertFalse(SubmittedRequest.objects.exists())
        transitions.cancel_appointment(taken[0])
        self.assertEqual(self.send().status_code, 200)

    def test_a_visit_cancelled_meanwhile_is_not_given_back(self):
        transitions.cancel_appointment(Appointment.objects.get(pk=self.send().json()["id"]), by_client=True)
        again = self.send()
        self.assertEqual(again.status_code, 409)
        self.assertIn("annullata", again.json()["detail"])
        self.assertEqual(self.visits().count(), 1)

    def test_the_key_of_someone_else_shows_nothing_of_theirs(self):
        self.send(client_note="Allergica al nichel")
        other = self.send(client=self.bea)
        self.assertEqual(other.status_code, 409)
        self.assertEqual(set(other.json()), {"detail"})
        self.assertFalse(Appointment.objects.filter(client=self.bea).exists())


class ServiceNamesTests(RealShiftsTestBase):
    """Chi usa l'app in inglese prenota «Haircut» e nelle sue prenotazioni leggeva «Taglio»
    (12-07 della revisione del 22/12/2026)."""

    def test_visits_and_waiting_list_carry_the_english_name(self):
        self.cut30.name_en = "Haircut"
        self.cut30.save()
        names = (self.cut30.name_it, "Haircut")
        body = {"items": [{"service_id": self.cut30.id, "operator_id": None}], "start": aware(self.day, 18).isoformat()}
        booked = self.post(BOOKINGS, body, self.client_auth())
        self.assertEqual(booked.status_code, 200, booked.content)
        listed = self.client.get(BOOKINGS, **self.client_auth()).json()
        for visit in (booked.json(), listed["upcoming"][0]):
            self.assertEqual([(s["name"], s["name_en"]) for s in visit["services"]], [names])
        joined = self.post("/api/agenda/client/waitlist", {"service_id": self.cut30.id}, self.client_auth())
        waiting = self.client.get("/api/agenda/client/waitlist", **self.client_auth()).json()
        for entry in (joined.json(), waiting[0]):
            self.assertEqual((entry["service_name"], entry["service_name_en"]), names)


@override_settings(YOURANG_API_URL="https://yourang.example/events")
class ConfirmationOnWhatsappTests(RealShiftsTestBase):
    """«Ti abbiamo inviato la conferma su WhatsApp» lo leggevano tutte, anche chi non riceve
    niente (12-10 della revisione del 22/12/2026)."""

    def told(self, hour=18):
        """La cliente prenota e poi sposta: che cosa dicono le due risposte."""
        body = {"items": [{"service_id": self.cut30.id, "operator_id": None}], "start": aware(self.day, hour).isoformat()}
        booked = self.post(BOOKINGS, body, self.client_auth())
        self.assertEqual(booked.status_code, 200, booked.content)
        moved = self.post(
            f"{BOOKINGS}/{booked.json()['id']}/move", {"start": aware(self.day, 11).isoformat()}, self.client_auth(),
        )
        self.assertEqual(moved.status_code, 200, moved.content)
        transitions.cancel_appointment(Appointment.objects.get(pk=booked.json()["id"]))
        return booked.json()["confirmation_on_whatsapp"], moved.json()["confirmation_on_whatsapp"]

    def test_only_when_the_message_leaves(self):
        self.assertEqual(self.told(), (True, True))
        for field in ("whatsapp_reminders", "wa"):
            with self.subTest(field):
                type(self.anna).objects.filter(pk=self.anna.pk).update(**{field: False})
                self.assertEqual(self.told(), (False, False))
                type(self.anna).objects.filter(pk=self.anna.pk).update(**{field: True})
        with override_settings(YOURANG_API_URL=""):
            self.assertEqual(self.told(), (False, False))
        Salon.objects.filter(pk=self.salon.pk).update(is_demo=True)
        self.assertEqual(self.told(), (False, False))
