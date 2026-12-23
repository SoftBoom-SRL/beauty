"""Automazioni che inviano un modello WhatsApp approvato su Yourang (YR-1391).

«La bellezza è» aveva tre modelli approvati e nessun modo di farli partire:
la regola arrivava a Yourang, che non la eseguiva, e il costruttore mostrava
un testo di esempio. Qui: la scelta del modello (controllata su Yourang), il
giro che invia una volta sola, e chi NON deve ricevere il messaggio.
"""

import datetime as dt
import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import Membership, Role, User
from apps.agenda.models import Appointment, AppointmentService
from apps.agenda.services.importer import import_visits
from apps.catalog.models import Service, ServiceCategory
from apps.clients.models import Client
from apps.core.models import ActivityLog, Salon
from apps.integrations import client as yourang_client
from apps.integrations.client import TokenError
from apps.integrations.models import YourangConnection
from apps.staff.models import Operator
from common.testing import aware, bearer

from ..models import Automation, AutomationSend
from ..whatsapp import _error_text, due_at, run

SEND = "apps.integrations.client.YourangClient.send_whatsapp_template"
LIST = "apps.integrations.client.YourangClient.list_whatsapp_templates"

REMINDER = {
    "name": "promemoria",
    "language": "it",
    "category": "UTILITY",
    "body": "Ciao {{1}}, ti aspettiamo il {{2}} alle {{3}}.",
    "parameters": [{"key": "body:1", "label": "nome"}, {"key": "body:2"}, {"key": "body:3"}],
    "api_sendable": True,
}


def _http_error(status: int, reason: str) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://api.test/whatsapp/messages/template")
    response = httpx.Response(
        status, request=request, json={"error": {"details": {"reason": reason}}}
    )
    return httpx.HTTPStatusError(reason, request=request, response=response)


@override_settings(YOURANG_WHATSAPP_SCOPES=True)
class WhatsAppAutomationTestBase(TestCase):
    def setUp(self):
        self.salon = Salon.objects.create(name="La bellezza è", slug="la-bellezza")
        YourangConnection.objects.create(
            salon=self.salon, status=YourangConnection.Status.CONNECTED,
            scope="openid contacts:write whatsapp:read whatsapp:write",
        )
        self.client_obj = Client.objects.create(
            salon=self.salon, first_name="Sofia", last_name="Ricci", phone="+393331112222",
        )
        self.operator = Operator.objects.create(salon=self.salon, first_name="Giulia", last_name="B")
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Mani")
        self.service = Service.objects.create(
            salon=self.salon, category=category, name_it="Semipermanente", duration_min=60,
            price=Decimal("30.00"),
        )

    def automation(self, event="appointment_upcoming", **fields):
        values = {
            "name": "Promemoria", "event": event, "offset_direction": "before",
            "offset_value": 24, "offset_unit": "hours", "template_name": "promemoria",
            "template_language": "it", "template_category": "UTILITY",
            "template_parameters": ["first_name", "date", "time"],
        }
        values.update(fields)
        return Automation.objects.create(salon=self.salon, **values)

    def appointment(self, start, status=Appointment.Status.CONFIRMED):
        appointment = Appointment.objects.create(
            salon=self.salon, client=self.client_obj, operator=self.operator, start=start,
            status=status,
        )
        AppointmentService.objects.create(
            appointment=appointment, service=self.service, operator=self.operator,
            duration_min=60, price=Decimal("30.00"),
        )
        return appointment


class RunTests(WhatsAppAutomationTestBase):
    def test_reminder_goes_once_with_the_appointment_values(self):
        self.automation()
        start = timezone.now() + dt.timedelta(hours=24, minutes=5)
        self.appointment(start)
        later = timezone.now() + dt.timedelta(minutes=10)

        with patch(SEND) as send:
            self.assertEqual(run(later)["sent"], 1)
            run(later + dt.timedelta(minutes=5))  # giro successivo: niente doppioni

        send.assert_called_once()
        to_phone, name, language, values = send.call_args.args
        local = timezone.localtime(start)
        self.assertEqual((to_phone, name, language), ("+393331112222", "promemoria", "it"))
        self.assertEqual(values, ["Sofia", f"{local:%d/%m/%Y}", f"{local:%H:%M}"])

    def test_not_yet_due_cancelled_and_moved_appointments(self):
        self.automation()
        now = timezone.now()
        self.appointment(now + dt.timedelta(hours=30))  # promemoria fra 6 ore
        self.appointment(now + dt.timedelta(hours=24, minutes=5), Appointment.Status.CANCELLED)
        moved = self.appointment(now + dt.timedelta(hours=24, minutes=5))
        with patch(SEND) as send:
            run(now + dt.timedelta(minutes=10))
            self.assertEqual(send.call_count, 1)
            # Spostato dopo il promemoria: il nuovo orario ne merita un altro.
            Appointment.objects.filter(pk=moved.pk).update(start=moved.start + dt.timedelta(hours=1))
            run(now + dt.timedelta(hours=1, minutes=10))
        self.assertEqual(send.call_count, 2)

    def test_a_late_reminder_does_not_leave_once_the_visit_has_begun(self):
        """05-13 della revisione del 22/12/2026: cron fermo, poi il giro recupera."""
        self.automation(offset_value=1)
        Automation.objects.update(created_at=timezone.now() - dt.timedelta(days=1))
        start = timezone.now() + dt.timedelta(hours=1)
        self.appointment(start)
        Appointment.objects.update(created_at=timezone.now() - dt.timedelta(days=1))
        with patch(SEND) as send:
            run(start + dt.timedelta(minutes=30))
            send.assert_not_called()
            # In ritardo ma ancora in tempo: si recupera.
            run(start - dt.timedelta(minutes=5))
        send.assert_called_once()

    def test_who_books_after_the_reminder_was_due_does_not_get_it_with_the_confirmation(self):
        """N. 5 della revisione del 23/12/2026: «24 ore prima», prenotando 23 ore prima."""
        self.automation()
        now = timezone.now()
        Automation.objects.update(created_at=now - dt.timedelta(days=30))
        self.appointment(now + dt.timedelta(hours=23))
        with patch(SEND) as send:
            run(now + dt.timedelta(minutes=5))
            send.assert_not_called()
            # Presa in tempo e ritoccata adesso (una nota): il promemoria le serve.
            Appointment.objects.update(created_at=now - dt.timedelta(days=5))
            run(now + dt.timedelta(minutes=10))
        send.assert_called_once()

    def test_an_imported_visit_is_not_a_new_booking(self):
        self.automation()
        now = timezone.now()
        Automation.objects.update(created_at=now - dt.timedelta(days=30))
        self.appointment(now + dt.timedelta(hours=23))
        Appointment.objects.update(created_via=Appointment.CreatedVia.IMPORT)
        with patch(SEND) as send:
            run(now + dt.timedelta(minutes=5))
        send.assert_called_once()

    def test_a_visit_cancelled_during_the_round_is_left_out(self):
        """05-12 della revisione del 22/12/2026: il giro dura quanto le risposte di Yourang."""
        self.automation()
        start = timezone.now() + dt.timedelta(hours=24, minutes=5)
        self.appointment(start)
        second = self.appointment(start + dt.timedelta(minutes=1))
        later = timezone.now() + dt.timedelta(minutes=10)

        def cancel_the_second(*args, **kwargs):
            Appointment.objects.filter(pk=second.pk).update(status=Appointment.Status.CANCELLED)

        with patch(SEND, side_effect=cancel_the_second) as send:
            self.assertEqual(run(later), {"sent": 1, "failed": 0, "skipped": 0})
        send.assert_called_once()
        # Nessuna traccia che la escluda: rimessa in agenda, il promemoria parte.
        Appointment.objects.filter(pk=second.pk).update(status=Appointment.Status.CONFIRMED)
        with patch(SEND) as send:
            run(later + dt.timedelta(minutes=5))
        send.assert_called_once()

    def test_no_message_for_appointments_from_before_the_automation(self):
        start = timezone.now() + dt.timedelta(hours=24, minutes=5)
        self.appointment(start)
        automation = self.automation()
        # Creata DOPO che era già l'ora del promemoria: non lo recupera.
        Automation.objects.filter(pk=automation.pk).update(
            created_at=timezone.now() + dt.timedelta(minutes=7)
        )
        with patch(SEND) as send:
            run(timezone.now() + dt.timedelta(minutes=10))
        send.assert_not_called()

    def test_new_appointment_and_after_the_visit(self):
        created = self.automation("appointment_created", offset_direction="after", offset_value=0)
        completed = self.automation("visit_completed", offset_direction="after", offset_value=2)
        self.appointment(timezone.now() + dt.timedelta(days=3))  # appena prenotato
        # Visita di 60 minuti finita 2 ore e mezza fa, chiusa: il grazie parte.
        self.appointment(timezone.now() - dt.timedelta(hours=3, minutes=30), Appointment.Status.CLOSED)
        # Stessa ora ma mai chiusa: niente.
        self.appointment(timezone.now() - dt.timedelta(hours=3, minutes=30))
        Automation.objects.update(created_at=timezone.now() - dt.timedelta(days=1))
        with patch(SEND) as send:
            counts = run(timezone.now() + dt.timedelta(minutes=1))
        # «Nuovo appuntamento» per tutti e tre (appena inseriti), «dopo la
        # visita» solo per quella chiusa.
        self.assertEqual(counts["sent"], 4)
        self.assertEqual(send.call_count, 4)
        self.assertEqual(created.sends.count(), 3)
        self.assertEqual(completed.sends.count(), 1)

    def test_client_who_turned_off_whatsapp_messages_is_skipped(self):
        self.automation()
        Client.objects.filter(pk=self.client_obj.pk).update(whatsapp_reminders=False)
        self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
        with patch(SEND) as send:
            counts = run(timezone.now() + dt.timedelta(minutes=10))
        send.assert_not_called()
        self.assertEqual(counts["skipped"], 1)
        self.assertEqual(AutomationSend.objects.get().error, "messaggi WhatsApp disattivati dalla cliente")

    def test_a_client_without_a_number_is_reached_through_her_contact(self):
        """05-10 della revisione del 22/12/2026: la visita della bambina la segue la mamma."""
        mother, mia = self.client_obj, Client.objects.create(
            salon=self.salon, first_name="Mia", last_name="Ricci", phone="", contact_client=self.client_obj,
        )
        automation = self.automation()
        self.client_obj = mia

        def sent(category="UTILITY", child=None, holder=None):
            Appointment.objects.all().delete()
            Automation.objects.filter(pk=automation.pk).update(template_category=category)
            Client.objects.filter(pk=mia.pk).update(**{"wa": True, "whatsapp_reminders": True, **(child or {})})
            Client.objects.filter(pk=mother.pk).update(**{"wa": True, "whatsapp_reminders": True, **(holder or {})})
            self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
            with patch(SEND) as send:
                run(timezone.now() + dt.timedelta(minutes=10))
            return [(call.args[0], call.args[3][0]) for call in send.call_args_list]

        self.assertEqual(sent(), [("+393331112222", "Mia")])
        # Il numero è della mamma: vale anche ciò che ha scelto lei.
        self.assertEqual(sent(holder={"whatsapp_reminders": False}), [])
        self.assertEqual(sent(holder={"wa": False}), [])
        self.assertEqual(sent(child={"whatsapp_reminders": False}), [])
        yes = {"consents": {"marketing": True}}
        self.assertEqual(sent("MARKETING", child=yes, holder={"consents": {"marketing": False}}), [])
        self.assertEqual(len(sent("MARKETING", child=yes, holder=yes)), 1)

    def test_marketing_template_needs_marketing_consent(self):
        self.automation(template_category="MARKETING")
        self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
        with patch(SEND) as send:
            run(timezone.now() + dt.timedelta(minutes=10))
        send.assert_not_called()

    def test_server_error_is_retried_with_the_same_idempotency_key(self):
        self.automation()
        self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
        later = timezone.now() + dt.timedelta(minutes=10)
        with patch(SEND, side_effect=[_http_error(503, "internal_error"), {}]) as send:
            self.assertEqual(run(later)["failed"], 1)
            self.assertEqual(run(later + dt.timedelta(minutes=5))["sent"], 1)
        first, second = send.call_args_list
        self.assertEqual(first.kwargs["idempotency_key"], second.kwargs["idempotency_key"])

    def test_an_access_problem_does_not_burn_the_reminder(self):
        """05-06 della revisione del 22/12/2026: 401 al primo giro, Yourang a posto al secondo."""
        self.automation()
        self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
        later = timezone.now() + dt.timedelta(minutes=10)
        with patch(SEND, side_effect=[_http_error(401, "token_expired"), {}]) as send:
            self.assertEqual(run(later)["failed"], 1)
            self.assertEqual(run(later + dt.timedelta(minutes=5))["sent"], 1)
        self.assertEqual(send.call_count, 2)

    def test_without_a_valid_token_the_messages_wait(self):
        """Il servizio dei token è giù per mezz'ora: nessun tentativo consumato, una riga nel registro."""
        self.automation()
        start = timezone.now() + dt.timedelta(hours=24, minutes=5)
        self.appointment(start)
        self.appointment(start + dt.timedelta(minutes=1))
        later = timezone.now() + dt.timedelta(minutes=10)
        with patch(SEND, side_effect=TokenError("Accesso a Yourang non rinnovato (HTTP 503)")) as send:
            for minutes in range(0, 30, 5):
                run(later + dt.timedelta(minutes=minutes))
        self.assertEqual(send.call_count, 6)  # il giro si ferma al primo messaggio
        waiting = ActivityLog.objects.get(salon=self.salon, type="automation.send_failed")
        self.assertIn("in attesa", waiting.summary)
        with patch(SEND) as send:
            self.assertEqual(run(later + dt.timedelta(minutes=35))["sent"], 2)

    def test_a_failed_hourly_sync_does_not_stop_the_reminders(self):
        self.automation()
        self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
        later = timezone.now() + dt.timedelta(minutes=10)
        for status, sent in ((YourangConnection.Status.DISCONNECTED, 0), (YourangConnection.Status.ERROR, 1)):
            YourangConnection.objects.filter(salon=self.salon).update(status=status)
            with self.subTest(status=status), patch(SEND) as send:
                self.assertEqual(run(later)["sent"], sent)
            self.assertEqual(send.call_count, sent)

    def test_an_oauth_style_error_is_read_and_an_internal_one_is_written(self):
        request = httpx.Request("POST", "https://api.test/x")
        plain = httpx.HTTPStatusError(
            "503", request=request,
            response=httpx.Response(503, request=request, json={"error": "temporarily_unavailable"}),
        )
        self.assertEqual(_error_text(plain), ("temporarily_unavailable", True))
        self.assertEqual(_error_text(_http_error(400, "template_not_found")), ("template_not_found", False))
        self.automation()
        self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
        with patch(SEND, side_effect=ValueError("imprevisto")) as send:
            self.assertEqual(run(timezone.now() + dt.timedelta(minutes=10))["failed"], 1)
        send.assert_called_once()
        self.assertTrue(ActivityLog.objects.filter(salon=self.salon, type="automation.send_failed").exists())

    def test_a_send_cut_off_by_a_deploy_is_taken_up_again(self):
        """05-11 della revisione del 22/12/2026: la riga restava «in invio» per sempre."""
        self.automation()
        self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
        later = timezone.now() + dt.timedelta(minutes=10)
        with patch(SEND, side_effect=SystemExit) as killed, self.assertRaises(SystemExit):
            run(later)
        with patch(SEND) as send:
            # Presa in carico da poco: potrebbe essere di un altro giro ancora vivo.
            run(later)
            send.assert_not_called()
            AutomationSend.objects.update(updated_at=timezone.now() - dt.timedelta(minutes=6))
            self.assertEqual(run(later)["sent"], 1)
        self.assertEqual(killed.call_args.kwargs["idempotency_key"], send.call_args.kwargs["idempotency_key"])
        self.assertEqual(AutomationSend.objects.get().status, AutomationSend.Status.SENT)

    def test_a_send_that_kills_the_process_is_not_retried_forever(self):
        self.automation()
        self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
        later = timezone.now() + dt.timedelta(minutes=10)
        with patch(SEND, side_effect=SystemExit) as send:
            for _ in range(5):
                try:
                    run(later)
                except SystemExit:
                    AutomationSend.objects.update(updated_at=timezone.now() - dt.timedelta(minutes=6))
        self.assertEqual(send.call_count, 3)

    def test_refused_template_is_not_retried_and_lands_in_the_activity_log(self):
        self.automation()
        self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
        later = timezone.now() + dt.timedelta(minutes=10)
        with patch(SEND, side_effect=_http_error(400, "template_parameters_mismatch")) as send:
            run(later)
            run(later + dt.timedelta(minutes=5))
        send.assert_called_once()
        self.assertEqual(AutomationSend.objects.get().error, "template_parameters_mismatch")
        self.assertTrue(
            ActivityLog.objects.filter(salon=self.salon, type="automation.send_failed").exists()
        )

    def test_connection_without_whatsapp_scope_sends_nothing(self):
        YourangConnection.objects.filter(salon=self.salon).update(scope="openid contacts:write")
        self.automation()
        self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
        with patch(SEND) as send:
            run(timezone.now() + dt.timedelta(minutes=10))
        send.assert_not_called()

    def test_a_demo_salon_sends_nothing(self):
        """Un salone dimostrativo non scrive a nessuno, nemmeno collegato a Yourang
        e con un numero vero su una scheda (vedi core.services.emit_event)."""
        Salon.objects.filter(pk=self.salon.pk).update(is_demo=True)
        self.automation()
        self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
        with patch(SEND) as send:
            self.assertEqual(run(timezone.now() + dt.timedelta(minutes=10))["sent"], 0)
        send.assert_not_called()
        self.assertFalse(AutomationSend.objects.exists())
        # Lo stesso salone, vero: il promemoria parte (il mock è quello giusto).
        Salon.objects.filter(pk=self.salon.pk).update(is_demo=False)
        with patch(SEND) as send:
            self.assertEqual(run(timezone.now() + dt.timedelta(minutes=10))["sent"], 1)
        send.assert_called_once()


class FixedTimeTests(WhatsAppAutomationTestBase):
    """05-02 della revisione del 22/12/2026: «1 giorno prima alle 10:00» è la vigilia alle 10.

    Si prendeva la prima volta che erano le 10 dopo «24 ore prima»: per ogni
    visita dalle 10 in poi il promemoria partiva il giorno stesso, e quella
    delle 11 lo riceveva un'ora prima, oltre il preavviso per disdire.
    """

    MONDAY = dt.date(2026, 11, 16)

    def appointment(self, start, **kwargs):
        """Presa un mese prima: chi prenota a promemoria già partito non lo riceve."""
        appointment = super().appointment(start, **kwargs)
        Appointment.objects.filter(pk=appointment.pk).update(created_at=start - dt.timedelta(days=30))
        return appointment

    def _due(self, event, direction, value, unit, at, hour, minute=0, day=MONDAY):
        """L'invio di una visita di un'ora che comincia (o è finita, o è nata) a quell'ora."""
        rule = Automation(
            salon=self.salon, event=event, offset_direction=direction, offset_value=value,
            offset_unit=unit, send_time=at,
        )
        moment = aware(day, hour, minute)
        visit = SimpleNamespace(created_at=moment, start=moment, end=moment)
        due = timezone.localtime(due_at(rule, visit))
        return (due.date() - day).days, f"{due:%H:%M}"

    def test_a_reminder_leaves_on_the_day_it_says(self):
        ten, nine = dt.time(10), dt.time(9)
        for value, unit, at, visit_hour, expected in (
            (1, "days", ten, 9, (-1, "10:00")),
            (1, "days", ten, 11, (-1, "10:00")),
            (1, "days", ten, 18, (-1, "10:00")),
            (2, "days", ten, 18, (-2, "10:00")),
            (24, "hours", ten, 9, (-1, "10:00")),
            (24, "hours", ten, 18, (-1, "10:00")),
            (2, "hours", nine, 15, (0, "09:00")),
            # lo stesso giorno le 10 sarebbero a visita cominciata
            (1, "hours", ten, 9, (-1, "10:00")),
            (0, "hours", ten, 9, (-1, "10:00")),
            (0, "hours", ten, 10, (-1, "10:00")),
            (0, "hours", ten, 15, (0, "10:00")),
        ):
            with self.subTest(value=value, unit=unit, at=at, visit_hour=visit_hour):
                self.assertEqual(
                    self._due("appointment_upcoming", "before", value, unit, at, visit_hour), expected
                )

    def test_after_the_visit_the_days_are_those_of_the_calendar(self):
        ten = dt.time(10)
        for value, unit, end_hour, expected in (
            # visita finita la sera: il giorno dopo, non fra due giorni
            (1, "days", 18, (1, "10:00")),
            (1, "days", 9, (1, "10:00")),
            (0, "days", 18, (1, "10:00")),
            (0, "days", 9, (0, "10:00")),
            # un ritardo in ore vale tutto
            (2, "hours", 9, (1, "10:00")),
            (2, "hours", 7, (0, "10:00")),
        ):
            with self.subTest(value=value, unit=unit, end_hour=end_hour):
                self.assertEqual(self._due("visit_completed", "after", value, unit, ten, end_hour), expected)

    def test_the_clock_change_does_not_move_the_hour(self):
        for day in (dt.date(2026, 10, 25), dt.date(2027, 3, 28)):  # i due cambi dell'ora
            with self.subTest(day=day):
                self.assertEqual(
                    self._due("appointment_upcoming", "before", 1, "days", dt.time(10), 18, day=day),
                    (-1, "10:00"),
                )
                self.assertEqual(
                    self._due("visit_completed", "after", 1, "days", dt.time(10), 18, day=day),
                    (1, "10:00"),
                )

    def test_the_round_writes_the_day_before_and_only_then(self):
        self.automation(offset_value=1, offset_unit="days", send_time=dt.time(10))
        Automation.objects.update(created_at=aware(self.MONDAY - dt.timedelta(days=30), 9))
        self.appointment(aware(self.MONDAY, 18))
        self.appointment(aware(self.MONDAY, 9))
        eve = self.MONDAY - dt.timedelta(days=1)
        with patch(SEND) as send:
            run(aware(eve, 9, 55))
            send.assert_not_called()
            run(aware(eve, 10, 3))
            self.assertEqual(send.call_count, 2)
            for hour in (10, 18):
                run(aware(self.MONDAY, hour, 3))
        self.assertEqual(send.call_count, 2)

    def test_a_reminder_missed_in_the_morning_leaves_in_the_afternoon(self):
        """Server fermo (o versione nuova messa in linea) all'ora del promemoria:
        dopo due ore quello della vigilia si perdeva, e domani non viene nessuno
        ad avvisare la cliente."""
        self.automation(offset_value=1, offset_unit="days", send_time=dt.time(10))
        Automation.objects.update(created_at=aware(self.MONDAY - dt.timedelta(days=30), 9))
        eve = self.MONDAY - dt.timedelta(days=1)

        def visit(hour, *, touched):
            appointment = self.appointment(aware(self.MONDAY, hour))
            Appointment.objects.filter(pk=appointment.pk).update(updated_at=touched)
            return appointment.pk

        old = visit(15, touched=aware(eve, 9))
        # prenotata (o spostata) dopo le 10 per domani: lo sa già
        visit(16, touched=aware(eve, 14))
        with patch(SEND) as send:
            for hour in (7, 21, 23):
                with self.subTest(hour=hour):  # troppo presto o troppo tardi per un messaggio
                    run(aware(eve, hour, 30))
                    send.assert_not_called()
            run(aware(eve, 15, 30))
            self.assertEqual([s.appointment_id for s in AutomationSend.objects.all()], [old])
            run(aware(eve, 16, 30))
            run(aware(self.MONDAY, 9, 30))
        self.assertEqual(send.call_count, 1)

    def test_a_reminder_missed_in_the_evening_waits_for_the_morning(self):
        self.automation(offset_value=1, offset_unit="days", send_time=dt.time(18))
        Automation.objects.update(created_at=aware(self.MONDAY - dt.timedelta(days=30), 9))
        eve = self.MONDAY - dt.timedelta(days=1)
        for hour in (7, 15):
            self.appointment(aware(self.MONDAY, hour))
        Appointment.objects.update(updated_at=aware(eve, 9))
        with patch(SEND) as send:
            run(aware(eve, 22))
            run(aware(self.MONDAY, 6))
            send.assert_not_called()
            run(aware(self.MONDAY, 8, 5))
        # quella delle 7 è già cominciata
        self.assertEqual([f"{timezone.localtime(s.appointment.start):%H}" for s in AutomationSend.objects.all()], ["15"])

    def test_a_reminder_for_the_same_day_is_not_recovered_hours_later(self):
        self.automation(offset_value=2, offset_unit="hours", send_time=dt.time(9))
        Automation.objects.update(created_at=aware(self.MONDAY - dt.timedelta(days=30), 9))
        self.appointment(aware(self.MONDAY, 15))
        Appointment.objects.update(updated_at=aware(self.MONDAY, 8))
        with patch(SEND) as send:
            run(aware(self.MONDAY, 11, 30))
            send.assert_not_called()

    def test_the_round_finds_the_visits_at_both_ends_of_the_day(self):
        """La finestra larga dei candidati deve contenere ogni visita del giorno scritto."""
        reminder = self.automation(offset_value=1, offset_unit="days", send_time=dt.time(23, 55))
        thanks = self.automation(
            "visit_completed", offset_direction="after", offset_value=1, offset_unit="days",
            send_time=dt.time(0, 5),
        )
        Automation.objects.update(created_at=aware(self.MONDAY - dt.timedelta(days=30), 9))
        self.appointment(aware(self.MONDAY, 0, 30))
        self.appointment(aware(self.MONDAY, 22, 30))
        with patch(SEND):
            run(aware(self.MONDAY - dt.timedelta(days=1), 23, 57))
        self.assertEqual(reminder.sends.count(), 2)
        Appointment.objects.update(status=Appointment.Status.CLOSED)
        with patch(SEND):
            run(aware(self.MONDAY + dt.timedelta(days=1), 0, 7))
        self.assertEqual(thanks.sends.count(), 2)


class ConfirmedElsewhereTests(WhatsAppAutomationTestBase):
    """05-01 della revisione del 22/12/2026: «nuovo appuntamento» solo a chi ha prenotato qui.

    Il giro guardava soltanto la data di creazione. Portando l'agenda dal
    gestionale di prima, o collegando Treatwell, entro cinque minuti ogni
    cliente riceveva la conferma di una visita che conosceva da settimane.
    """

    def setUp(self):
        super().setUp()
        self.automation("appointment_created", offset_direction="after", offset_value=0)
        Automation.objects.update(created_at=timezone.now() - dt.timedelta(days=1))

    def _sent(self, now) -> int:
        with patch(SEND) as send:
            run(now)
        return send.call_count

    def _import(self, start, count=3):
        self.operator.services.add(self.service)
        result = import_visits(self.salon, [
            {
                "first_name": f"Cliente{n}", "last_name": "Importata", "phone": f"+39333555000{n}", "email": "",
                "start": start + dt.timedelta(hours=n), "note": "",
                "items": [{
                    "service_id": self.service.id, "operator_id": self.operator.id,
                    "duration_min": 60, "price": None,
                }],
            }
            for n in range(count)
        ])
        self.assertEqual((result["created"], result["errors"]), (count, []))

    def test_importing_an_agenda_writes_to_nobody(self):
        self._import(timezone.now() + dt.timedelta(days=3))
        self.assertEqual(self._sent(timezone.now() + dt.timedelta(minutes=5)), 0)
        self.assertFalse(AutomationSend.objects.exists())

    def test_the_reminder_reaches_the_imported_clients_too(self):
        Automation.objects.all().delete()
        self.automation()  # 24 ore prima
        start = timezone.now() + dt.timedelta(hours=24, minutes=2)
        self._import(start, count=1)
        self.assertEqual(self._sent(timezone.now() + dt.timedelta(minutes=5)), 1)

    def test_only_visits_born_on_another_system_are_left_out(self):
        via = Appointment.CreatedVia
        for created_via, event_id, expected in (
            (via.DASHBOARD, "", 1),
            (via.APP, "", 1),
            # presa al telefono dall'assistente vocale: nasce qui
            (via.YOURANG, "", 1),
            (via.YOURANG, "ev-1", 0),
            (via.TREATWELL, "", 0),
            (via.IMPORT, "", 0),
        ):
            with self.subTest(created_via=created_via, event_id=event_id):
                appointment = self.appointment(timezone.now() + dt.timedelta(days=3))
                Appointment.objects.filter(pk=appointment.pk).update(
                    created_via=created_via, yourang_event_id=event_id
                )
                self.assertEqual(self._sent(timezone.now() + dt.timedelta(minutes=1)), expected)


class TemplateApiTests(WhatsAppAutomationTestBase):
    def setUp(self):
        super().setUp()
        user = User.objects.create_user(email="titolare@labellezza.test", password="pw12345!")
        role = Role.objects.create(salon=self.salon, name="Manager di prova", scopes=["marketing"])
        Membership.objects.create(user=user, salon=self.salon, role=role, is_owner=True)
        self.auth = bearer(user, self.salon)

    def _create(self, **fields):
        payload = {
            "name": "Promemoria 24h", "event": "appointment_upcoming",
            "offset_direction": "before", "offset_value": 24, "offset_unit": "hours",
            "template_name": "promemoria", "template_language": "it",
            "template_parameters": ["first_name", "date", "time"],
        }
        payload.update(fields)
        return self.client.post(
            "/api/automations/", data=json.dumps(payload), content_type="application/json",
            **self.auth,
        )

    def test_lists_the_approved_templates(self):
        with patch(LIST, return_value=[REMINDER, {**REMINDER, "name": "x", "api_sendable": False}]):
            body = self.client.get("/api/automations/whatsapp-templates", **self.auth).json()
        self.assertEqual(body["state"], "ok")
        self.assertEqual([t["name"] for t in body["templates"]], ["promemoria"])
        self.assertIn("appointment_upcoming", body["events"])

    def test_tells_an_old_connection_to_reconnect(self):
        YourangConnection.objects.filter(salon=self.salon).update(scope="openid contacts:write")
        body = self.client.get("/api/automations/whatsapp-templates", **self.auth).json()
        self.assertEqual(body["state"], "needs_reconnect")

    def test_saving_a_template_checks_it_on_yourang_and_shows_its_text(self):
        with patch(LIST, return_value=[REMINDER]):
            resp = self._create()
        self.assertEqual(resp.status_code, 200, resp.content)
        automation = Automation.objects.get()
        self.assertEqual(automation.message_preview, REMINDER["body"])
        self.assertEqual(automation.template_category, "UTILITY")

    def test_refuses_unknown_template_wrong_values_and_events_that_cannot_send(self):
        with patch(LIST, return_value=[REMINDER]):
            unknown = self._create(template_name="non_esiste")
            short = self._create(template_parameters=["first_name"])
            bad_field = self._create(template_parameters=["first_name", "date", "password"])
            birthday = self._create(event="birthday")
            # un valore ancora da scegliere (il modello ne ha uno in più di prima)
            hole = self._create(template_parameters=["first_name", "", "time"])
        for resp in (unknown, short, bad_field, birthday, hole):
            self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(hole.json()["detail"], "Ogni valore del modello deve avere un campo")
        self.assertFalse(Automation.objects.exists())

    def test_rule_without_template_still_saves_without_yourang(self):
        with patch(LIST, side_effect=AssertionError("Yourang non va chiamato")):
            resp = self._create(template_name="", template_parameters=[], event="birthday")
        self.assertEqual(resp.status_code, 200, resp.content)


class LocationFieldsTests(WhatsAppAutomationTestBase):
    """Rilievo #9: un modello WhatsApp può dire in quale sede è l'appuntamento.

    I valori offerti erano solo quelli della cliente, dell'orario e il nome del
    salone: con due sedi «Ti aspettiamo da {{salon}} il {{date}}» non diceva
    dove andare. Ora ci sono «Sede» e «Indirizzo della sede»; una visita senza
    sede è della principale, come in agenda.
    """

    _create = TemplateApiTests._create

    def setUp(self):
        super().setUp()
        from apps.core.models import Location

        user = User.objects.create_user(email="titolare@labellezza.test", password="pw12345!")
        role = Role.objects.create(salon=self.salon, name="Manager di prova", scopes=["marketing"])
        Membership.objects.create(user=user, salon=self.salon, role=role, is_owner=True)
        self.auth = bearer(user, self.salon)
        self.centro = Location.objects.create(salon=self.salon, name="Centro", address="Via Roma 1", is_default=True)
        self.mare = Location.objects.create(salon=self.salon, name="Mare", address="Lungomare 5")

    def _values(self, location=None):
        self.automation(template_parameters=["first_name", "location_name", "location_address"])
        appointment = self.appointment(timezone.now() + dt.timedelta(hours=24, minutes=5))
        if location is not None:
            Appointment.objects.filter(pk=appointment.pk).update(location=location)
        with patch(SEND) as send:
            run(timezone.now() + dt.timedelta(minutes=10))
        send.assert_called_once()
        return send.call_args.args[3]

    def test_the_message_says_the_location_of_the_visit(self):
        self.assertEqual(self._values(self.mare), ["Sofia", "Mare", "Lungomare 5"])

    def test_a_visit_without_a_location_is_in_the_main_one(self):
        self.assertEqual(self._values(), ["Sofia", "Centro", "Via Roma 1"])

    def test_the_builder_offers_the_location_fields(self):
        with patch(LIST, return_value=[REMINDER]):
            body = self.client.get("/api/automations/whatsapp-templates", **self.auth).json()
        fields = {f["value"]: f["label_it"] for f in body["fields"]}
        self.assertEqual(fields["location_name"], "Sede")
        self.assertEqual(fields["location_address"], "Indirizzo della sede")
        with patch(LIST, return_value=[REMINDER]):
            resp = self._create(template_parameters=["first_name", "location_name", "location_address"])
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_with_one_location_the_builder_is_that_of_before(self):
        self.mare.delete()
        with patch(LIST, return_value=[REMINDER]):
            body = self.client.get("/api/automations/whatsapp-templates", **self.auth).json()
        self.assertEqual(
            [f["value"] for f in body["fields"]],
            ["first_name", "full_name", "date", "time", "services", "operator", "salon"],
        )

    def test_a_field_already_in_use_stays_in_the_menu_with_one_location(self):
        """Senza la sua voce il menu mostrava «Nome cliente» al posto dell'indirizzo."""
        self.automation(template_parameters=["first_name", "date", "location_address"])
        self.mare.delete()
        with patch(LIST, return_value=[REMINDER]):
            body = self.client.get("/api/automations/whatsapp-templates", **self.auth).json()
        offered = [f["value"] for f in body["fields"]]
        self.assertIn("location_address", offered)
        self.assertNotIn("location_name", offered)


class OAuthScopeTests(TestCase):
    def test_whatsapp_scopes_only_when_enabled(self):
        # Yourang rifiuta l'intero login per uno scope non ammesso: spenti di serie.
        with override_settings(YOURANG_WHATSAPP_SCOPES=False):
            self.assertNotIn("whatsapp", yourang_client.oauth_scopes())
        with override_settings(YOURANG_WHATSAPP_SCOPES=True):
            self.assertIn("whatsapp:write", yourang_client.oauth_scopes().split())
