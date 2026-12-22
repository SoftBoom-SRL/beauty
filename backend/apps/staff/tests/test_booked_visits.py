"""Turni e assenze cambiati dalla scheda Staff quando ci sono già visite prenotate.

07-06 della revisione del 22/12/2026: segnando due settimane di ferie che
comprendevano il martedì di una cliente già prenotata si leggeva «Assenza
aggiunta» e basta, e la visita restava nella colonna di chi non c'era. Lo stesso
gesto fatto dall'agenda chiedeva conferma dicendo quali visite restavano
scoperte (`test_shift_overrides`): ora lo chiedono anche le assenze della scheda
e il pattern dei turni.
"""

import datetime as dt

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.agenda.models import Appointment
from apps.core.models import ActivityLog
from common.testing import aware, post_json, put_json

from ..models import Absence, WeeklyShift
from .base import _StaffSetup


class _Booked(_StaffSetup):
    """Anna lavora tutti i giorni 9–19; Xenia è prenotata con lei fra una decina di giorni, alle 10."""

    def setUp(self):
        super().setUp()
        self.owner = self._member("titolare@theparlour.it", owner=True)
        today = timezone.localdate()
        # un martedì, così il pattern di prova si legge
        self.day = today + dt.timedelta(days=7 + (1 - today.weekday()) % 7)
        for weekday in range(7):
            WeeklyShift.objects.create(operator=self.anna, week_index=0, weekday=weekday, start_min=540, end_min=1140)
        self.visit = self._visit(aware(self.day, 10), [(self.cut, self.anna)])

    def _day(self, offset=0):
        return self.day + dt.timedelta(days=offset)

    def _label(self, offset, rest):
        day = self._day(offset)
        return f"{day.day}/{day.month} {rest}"


class AbsenceOverBookedVisitsTests(_Booked):
    def setUp(self):
        super().setUp()
        self.url = f"/api/staff/{self.anna.id}/absences"

    def _body(self, first=-3, last=10, **extra):
        return {
            "date_from": self._day(first).isoformat(), "date_to": self._day(last).isoformat(),
            "type": "vacation", **extra,
        }

    def test_a_period_over_a_booked_visit_asks_first(self):
        res = post_json(self.client, self.url, self._body(), **self.owner)
        self.assertEqual(res.status_code, 409, res.content)
        detail = res.json()["detail"]
        self.assertIn("1 visita cade nell'assenza", detail)
        self.assertIn(self._label(0, "10:00 Xenia"), detail, "si dice anche il giorno")
        self.assertFalse(Absence.objects.exists(), "senza conferma non si salva niente")

        res = post_json(self.client, self.url, self._body(force=True), **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertNotIn("force", res.json())
        self.assertEqual(Absence.objects.get().date_to, self._day(10))
        self.assertEqual(ActivityLog.objects.get(type="operator.absence_created").payload["visits_outside"], 1)
        self.visit.refresh_from_db()
        self.assertEqual((self.visit.status, self.visit.start), (Appointment.Status.CONFIRMED, aware(self.day, 10)))

    def test_more_visits_are_counted_once_each(self):
        for offset in (1, 2, 3):
            self._visit(aware(self._day(offset), 15), [(self.cut, self.anna), (self.color, self.anna)])
        detail = post_json(self.client, self.url, self._body(), **self.owner).json()["detail"]
        self.assertIn("4 visite cadono nell'assenza", detail)
        self.assertIn(self._label(2, "15:00 Xenia e un'altra"), detail)

    def test_who_is_not_touched_does_not_ask(self):
        """Periodo senza visite, visite annullate, della collega o fuori dalla fascia: si salva subito."""
        self._visit(aware(self._day(1), 10), [(self.cut, self.bea)])
        cancelled = self._visit(aware(self._day(2), 10), [(self.cut, self.anna)])
        Appointment.objects.filter(pk=cancelled.pk).update(status=Appointment.Status.CANCELLED)
        self.assertEqual(post_json(self.client, self.url, self._body(1, 3), **self.owner).status_code, 200)
        hours = {"start_time": "10:30", "end_time": "12:00"}
        res = post_json(self.client, self.url, self._body(0, 0, **hours), **self.owner)
        self.assertEqual(res.status_code, 200, "la visita finisce alle 10:30")

    def test_an_absence_of_some_hours_asks_only_for_the_visits_it_touches(self):
        res = post_json(self.client, self.url, self._body(start_time="10:15", end_time="12:00"), **self.owner)
        self.assertEqual(res.status_code, 409, res.content)

    def test_days_already_past_do_not_ask(self):
        """La malattia della settimana scorsa si segna dopo: le visite di allora non sono da spostare."""
        past = timezone.localdate() - dt.timedelta(days=3)
        self._visit(aware(past, 10), [(self.cut, self.anna)])
        body = {"date_from": past.isoformat(), "date_to": past.isoformat(), "type": "sick"}
        self.assertEqual(post_json(self.client, self.url, body, **self.owner).status_code, 200)

    def test_an_edit_asks_only_for_the_visits_it_adds(self):
        saved = post_json(self.client, self.url, self._body(force=True), **self.owner).json()
        url = f"{self.url}/{saved['id']}"
        # la nota, il tipo, un periodo più corto: quella visita è già stata detta
        res = put_json(self.client, url, self._body(-1, 10, type="sick", note="influenza"), **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self._visit(aware(self._day(12), 9), [(self.cut, self.anna)])
        res = put_json(self.client, url, self._body(-1, 14), **self.owner)
        self.assertEqual(res.status_code, 409, res.content)
        self.assertIn("1 visita cade", res.json()["detail"])
        self.assertIn(self._label(12, "09:00 Xenia"), res.json()["detail"])
        self.assertEqual(Absence.objects.get().date_to, self._day(10), "senza conferma resta com'era")
        self.assertEqual(put_json(self.client, url, self._body(-1, 14, force=True), **self.owner).status_code, 200)
        self.assertEqual(Absence.objects.get().date_to, self._day(14))


class PatternOverBookedVisitsTests(_Booked):
    def setUp(self):
        super().setUp()
        self.url = f"/api/staff/{self.anna.id}/shifts"

    def _rows(self, weekdays, start=540, end=1140, weeks=(0,)):
        return [
            {"week_index": week, "weekday": weekday, "start_min": start, "end_min": end}
            for week in weeks for weekday in weekdays
        ]

    def test_a_day_taken_off_the_pattern_asks_first(self):
        no_tuesday = self._rows([0, 2, 3, 4, 5])
        res = put_json(self.client, self.url, {"shifts": no_tuesday}, **self.owner)
        self.assertEqual(res.status_code, 409, res.content)
        self.assertIn("1 visita resta fuori dal nuovo orario", res.json()["detail"])
        self.assertIn(self._label(0, "10:00 Xenia"), res.json()["detail"])
        self.assertEqual(self.anna.shifts.count(), 7, "senza conferma i turni restano com'erano")

        res = put_json(self.client, self.url, {"shifts": no_tuesday, "force": True}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.anna.shifts.count(), 5)
        self.assertEqual(ActivityLog.objects.get(type="operator.shifts_updated").payload["visits_outside"], 1)
        self.visit.refresh_from_db()
        self.assertEqual(self.visit.start, aware(self.day, 10))

    def test_hours_that_still_hold_the_visits_do_not_ask(self):
        res = put_json(self.client, self.url, {"shifts": self._rows(range(7), 600, 1080)}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)

    def test_a_visit_already_outside_does_not_ask_again(self):
        """Quella messa apposta fuori turno non c'entra con i turni nuovi."""
        self.anna.shifts.filter(weekday=1).delete()
        res = put_json(self.client, self.url, {"shifts": self._rows([0, 2])}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)

    def test_a_visit_covered_by_an_absence_does_not_ask(self):
        Absence.objects.create(operator=self.anna, date_from=self.day, date_to=self.day, type=Absence.Type.SICK)
        res = put_json(self.client, self.url, {"shifts": self._rows([0])}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)

    def test_the_cycle_is_written_with_the_shifts_or_not_at_all(self):
        """La scheda scriveva il ciclo prima, da solo: coi turni rifiutati restava il
        ciclo di due settimane col pattern di una, e la seconda senza turni."""
        body = {"shifts": self._rows([0], weeks=(0, 1)), "cycle_weeks": 2}
        self.assertEqual(put_json(self.client, self.url, body, **self.owner).status_code, 409)
        self.anna.refresh_from_db()
        self.assertEqual((self.anna.cycle_weeks, self.anna.shifts.count()), (1, 7))
        res = put_json(self.client, self.url, {**body, "force": True}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.anna.refresh_from_db()
        self.assertEqual((self.anna.cycle_weeks, self.anna.shifts.count()), (2, 2))
        # una riga fuori dal ciclo nuovo, o un ciclo impossibile: 400 e niente di scritto
        for bad in ({"shifts": self._rows([0], weeks=(1,)), "cycle_weeks": 1}, {"shifts": [], "cycle_weeks": 0}):
            self.assertEqual(put_json(self.client, self.url, {**bad, "force": True}, **self.owner).status_code, 400)
        self.anna.refresh_from_db()
        self.assertEqual((self.anna.cycle_weeks, self.anna.shifts.count()), (2, 2))

    def test_a_full_month_does_not_cost_a_query_per_day(self):
        body = {"shifts": self._rows(range(7))}

        def queries():
            with CaptureQueriesContext(connection) as done:
                self.assertEqual(put_json(self.client, self.url, body, **self.owner).status_code, 200)
            return len(done)

        one_visit = queries()
        for offset in range(1, 25):
            self._visit(aware(self._day(offset), 11), [(self.cut, self.anna)])
        self.assertEqual(queries(), one_visit)
