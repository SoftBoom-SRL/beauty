"""Turni e orari di apertura per sede (rilievo 11 della verifica generale).

Gli orari di lavoro non si configuravano per sede: un'operatrice aveva una
sede o tutte, le righe di turno (`WeeklyShift`) e l'orario del giorno
(`ShiftOverride`) non avevano sede, e gli orari del centro erano gli stessi in
ogni sede. Anna, lunedì-mercoledì al Centro e giovedì-sabato a Mare: con
«Tutte le sedi» risultava prenotabile a Mare anche il lunedì. Se Mare apre la
domenica e il Centro no, o la domenica era chiusa ovunque o aperta ovunque.

Ora una riga di turno, o l'orario di un giorno, possono valere in una sede, e
una sede può avere orari suoi. Senza niente di tutto questo ogni finestra è
quella di prima: lo provano i test «senza configurazione».
"""

import datetime as dt

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.core.models import Location, Salon, SalonSettings
from common.testing import aware, put_json

from ..models import Absence, Operator, ShiftOverride, WeeklyShift
from ..services import opening_windows, planned_windows, roster, shift_windows, today_status
from .base import StaffApiTestCase, _StaffSetup

MONDAY = dt.date(2026, 7, 6)
THURSDAY = MONDAY + dt.timedelta(days=3)
SUNDAY = MONDAY + dt.timedelta(days=6)
WEEKDAYS_9_19 = {str(d): [["09:00", "19:00"]] for d in range(6)} | {"6": []}


def _prefetched(operator):
    return (
        Operator.objects.select_related("salon", "salon__settings")
        .prefetch_related("shifts", "absences", "shift_overrides")
        .get(pk=operator.pk)
    )


class LocationShiftsBase(TestCase):
    def setUp(self):
        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.settings = SalonSettings.objects.create(salon=self.salon)
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.mare = Location.objects.create(salon=self.salon, name="Mare")
        # Anna gira fra le sedi («Tutte le sedi»)
        self.anna = Operator.objects.create(salon=self.salon, first_name="Anna", last_name="A")

    def shift(self, weekday, location=None, start=540, end=1140, **extra):
        return WeeklyShift.objects.create(
            operator=self.anna, week_index=0, weekday=weekday, start_min=start, end_min=end,
            location=location, **extra,
        )

    def anna_split(self):
        """Lunedì-mercoledì al Centro, giovedì-sabato a Mare."""
        for weekday in range(3):
            self.shift(weekday, self.centro)
        for weekday in range(3, 6):
            self.shift(weekday, self.mare)


class WithoutConfigurationTests(LocationShiftsBase):
    """Nessun turno legato a una sede, nessun orario di sede: con o senza la
    sede le finestre sono quelle di sempre, anche con pause, assenze a ore,
    orari del giorno e orari del salone."""

    def setUp(self):
        super().setUp()
        self.settings.opening_hours_week = {str(d): [["10:00", "13:00"], ["14:00", "18:00"]] for d in range(6)}
        self.settings.save()
        for weekday in range(6):
            self.shift(weekday, break_start_min=780, break_end_min=810)
        self.anna.location = self.centro  # anche con una sede assegnata
        self.anna.save(update_fields=["location"])
        Absence.objects.create(
            operator=self.anna, date_from=MONDAY + dt.timedelta(days=1), date_to=MONDAY + dt.timedelta(days=1),
            type=Absence.Type.PERMIT, start_time=dt.time(15), end_time=dt.time(16),
        )
        ShiftOverride.objects.create(operator=self.anna, date=MONDAY + dt.timedelta(days=2), windows=[[600, 720]])

    def test_the_windows_are_the_same_with_and_without_a_location(self):
        anna = _prefetched(self.anna)
        for offset in range(14):
            day = MONDAY + dt.timedelta(days=offset)
            plain = shift_windows(anna, day)
            for place in (self.centro, self.mare, self.mare.id):
                self.assertEqual(shift_windows(anna, day, place), plain, (day, place))
                self.assertEqual(planned_windows(anna, day, place), planned_windows(anna, day), (day, place))
            self.assertEqual(opening_windows(self.salon, day, self.mare), opening_windows(self.salon, day))
        self.assertEqual(shift_windows(anna, MONDAY), [(600, 780), (840, 1080)])

    def test_the_same_queries_with_and_without_a_location(self):
        anna = _prefetched(self.anna)
        with CaptureQueriesContext(connection) as plain:
            shift_windows(anna, MONDAY)
        with CaptureQueriesContext(connection) as placed:
            shift_windows(anna, MONDAY, self.mare)
        self.assertEqual(len(plain), 0)
        self.assertEqual(len(placed), 0)

    def test_the_roster_has_no_location_ids(self):
        anna = _prefetched(self.anna)
        days = roster(self.salon, [anna], MONDAY, 7)
        self.assertTrue(all(cell["location_ids"] == [] for day in days for cell in day["cells"]))


class ShiftsByLocationTests(LocationShiftsBase):
    def test_anna_works_only_where_her_shift_of_the_day_is(self):
        self.anna_split()
        anna = _prefetched(self.anna)
        self.assertEqual(shift_windows(anna, MONDAY, self.centro), [(540, 1140)])
        self.assertEqual(shift_windows(anna, MONDAY, self.mare), [])
        self.assertEqual(shift_windows(anna, THURSDAY, self.mare), [(540, 1140)])
        self.assertEqual(shift_windows(anna, THURSDAY, self.centro), [])
        # senza sede: il suo lavoro del giorno, ovunque lo faccia
        self.assertEqual(shift_windows(anna, MONDAY), [(540, 1140)])
        self.assertEqual(shift_windows(anna, THURSDAY), [(540, 1140)])
        # la sede si può passare anche come id
        self.assertEqual(shift_windows(anna, MONDAY, self.mare.id), [])

    def test_rows_without_location_count_in_every_location(self):
        self.shift(0, None, 540, 780)
        self.shift(0, self.mare, 840, 1140)
        anna = _prefetched(self.anna)
        self.assertEqual(shift_windows(anna, MONDAY, self.centro), [(540, 780)])
        self.assertEqual(shift_windows(anna, MONDAY, self.mare), [(540, 780), (840, 1140)])
        self.assertEqual(shift_windows(anna, MONDAY), [(540, 780), (840, 1140)])

    def test_a_day_override_at_one_location_empties_the_others(self):
        self.anna_split()
        ShiftOverride.objects.create(operator=self.anna, date=MONDAY, windows=[[600, 900]], location=self.mare)
        anna = _prefetched(self.anna)
        self.assertEqual(shift_windows(anna, MONDAY, self.mare), [(600, 900)])
        self.assertEqual(shift_windows(anna, MONDAY, self.centro), [])
        self.assertEqual(shift_windows(anna, MONDAY), [(600, 900)])

    def test_today_status_and_roster_follow_the_location(self):
        self.anna_split()
        anna = _prefetched(self.anna)
        self.assertFalse(today_status(anna, MONDAY, self.mare)["on_shift"])
        self.assertTrue(today_status(anna, MONDAY, self.centro)["on_shift"])
        self.assertTrue(today_status(anna, MONDAY)["on_shift"])
        week = roster(self.salon, [anna], MONDAY, 7, self.mare.id)
        self.assertEqual([day["cells"][0]["windows"] != [] for day in week], [False] * 3 + [True] * 3 + [False])
        self.assertEqual(week[3]["cells"][0]["location_ids"], [self.mare.id])
        everywhere = roster(self.salon, [anna], MONDAY, 7)
        self.assertEqual(
            [day["cells"][0]["location_ids"] for day in everywhere],
            [[self.centro.id]] * 3 + [[self.mare.id]] * 3 + [[]],
        )


class OpeningHoursByLocationTests(LocationShiftsBase):
    """Mare è aperta la domenica, il Centro (e il salone) no."""

    def setUp(self):
        super().setUp()
        self.settings.opening_hours_week = WEEKDAYS_9_19
        self.settings.location_opening_hours = {
            str(self.mare.id): WEEKDAYS_9_19 | {"6": [["10:00", "14:00"]]},
        }
        self.settings.save()

    def test_opening_windows_of_a_location_are_its_own_or_the_salons(self):
        self.assertEqual(opening_windows(self.salon, SUNDAY, self.mare), [(600, 840)])
        self.assertEqual(opening_windows(self.salon, SUNDAY, self.centro), [])
        self.assertEqual(opening_windows(self.salon, SUNDAY), [])
        self.assertEqual(opening_windows(self.salon, MONDAY, self.mare), [(540, 1140)])

    def test_the_sunday_shift_at_mare_is_kept_only_at_mare(self):
        self.shift(6, self.mare, 540, 1140)
        anna = _prefetched(self.anna)
        self.assertEqual(shift_windows(anna, SUNDAY, self.mare), [(600, 840)])
        self.assertEqual(shift_windows(anna, SUNDAY, self.centro), [])
        # senza sede la riga di Mare segue gli orari di Mare: le ore della
        # domenica contano per HR e statistiche
        self.assertEqual(shift_windows(anna, SUNDAY), [(600, 840)])
        self.assertEqual(planned_windows(anna, SUNDAY), [(600, 840)])

    def test_an_operator_of_mare_follows_the_hours_of_mare(self):
        self.anna.location = self.mare
        self.anna.save(update_fields=["location"])
        self.shift(6, None, 540, 1140)
        anna = _prefetched(self.anna)
        self.assertEqual(shift_windows(anna, SUNDAY), [(600, 840)])
        self.assertEqual(shift_windows(anna, SUNDAY, self.mare), [(600, 840)])

    def test_rows_of_two_locations_on_the_same_day_each_with_its_hours(self):
        self.settings.location_opening_hours = {str(self.mare.id): {"0": [["14:00", "20:00"]]}}
        self.settings.save()
        # 9–13 al Centro (aperto 9–19), 13–20 a Mare (aperta 14–20)
        self.shift(0, self.centro, 540, 780)
        self.shift(0, self.mare, 780, 1200)
        anna = _prefetched(self.anna)
        # ogni riga con gli orari della sua sede: non 9–19 tutto attaccato
        self.assertEqual(shift_windows(anna, MONDAY), [(540, 780), (840, 1200)])
        self.assertEqual(shift_windows(anna, MONDAY, self.mare), [(840, 1200)])
        self.assertEqual(shift_windows(anna, MONDAY, self.centro), [(540, 780)])


class ShiftsApiTests(StaffApiTestCase):
    def setUp(self):
        super().setUp()
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.mare = Location.objects.create(salon=self.salon, name="Mare")
        self.anna = Operator.objects.create(salon=self.salon, first_name="Anna", last_name="A")

    def put_shifts(self, rows, operator=None):
        return put_json(
            self.client, f"/api/staff/{(operator or self.anna).id}/shifts", {"shifts": rows}, **self.auth
        )

    def test_rows_keep_their_location(self):
        res = self.put_shifts([
            {"weekday": 0, "start_min": 540, "end_min": 1140, "location_id": self.centro.id},
            {"weekday": 3, "start_min": 540, "end_min": 1140, "location_id": self.mare.id},
            {"weekday": 5, "start_min": 540, "end_min": 780, "location_id": None},
        ])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual([row["location_id"] for row in res.json()], [self.centro.id, self.mare.id, None])
        detail = self.client.get(f"/api/staff/{self.anna.id}", **self.auth).json()
        self.assertEqual([row["location_id"] for row in detail["shifts"]], [self.centro.id, self.mare.id, None])

    def test_rows_sent_without_location_keep_the_one_of_their_day(self):
        """La dashboard di prima, aperta durante l'aggiornamento, non manda la
        sede: riscrivendo gli orari non deve perderla."""
        self.put_shifts([
            {"weekday": 0, "start_min": 540, "end_min": 1140, "location_id": self.centro.id},
            {"weekday": 3, "start_min": 540, "end_min": 1140, "location_id": self.mare.id},
        ])
        res = self.put_shifts([
            {"weekday": 0, "start_min": 600, "end_min": 1080},
            {"weekday": 3, "start_min": 600, "end_min": 1080},
            {"weekday": 4, "start_min": 600, "end_min": 1080},
        ])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(
            [(row["weekday"], row["location_id"]) for row in res.json()],
            [(0, self.centro.id), (3, self.mare.id), (4, None)],
        )

    def test_a_location_of_another_salon_is_404(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        elsewhere = Location.objects.create(salon=other, name="Altrove")
        res = self.put_shifts([{"weekday": 0, "start_min": 540, "end_min": 1140, "location_id": elsewhere.id}])
        self.assertEqual(res.status_code, 404)
        self.assertFalse(WeeklyShift.objects.filter(operator=self.anna).exists())

    def test_an_operator_of_one_location_cannot_have_shifts_elsewhere(self):
        self.anna.location = self.centro
        self.anna.save(update_fields=["location"])
        res = self.put_shifts([{"weekday": 0, "start_min": 540, "end_min": 1140, "location_id": self.mare.id}])
        self.assertEqual(res.status_code, 400)
        ok = self.put_shifts([{"weekday": 0, "start_min": 540, "end_min": 1140, "location_id": self.centro.id}])
        self.assertEqual(ok.status_code, 200, ok.content)

    def test_moving_her_to_one_location_with_shifts_elsewhere_is_refused(self):
        self.put_shifts([{"weekday": 3, "start_min": 540, "end_min": 1140, "location_id": self.mare.id}])
        res = put_json(self.client, f"/api/staff/{self.anna.id}", {"location_id": self.centro.id}, **self.auth)
        self.assertEqual(res.status_code, 400)
        self.assertIn("Mare", res.json()["detail"])
        self.anna.refresh_from_db()
        self.assertIsNone(self.anna.location_id)
        ok = put_json(self.client, f"/api/staff/{self.anna.id}", {"location_id": self.mare.id}, **self.auth)
        self.assertEqual(ok.status_code, 200, ok.content)

    def test_moving_her_to_one_location_with_a_day_elsewhere_is_refused(self):
        """Anna, «Tutte le sedi», giovedì prossimo ha un orario del giorno a Mare.
        Assegnata al Centro, quel giorno spariva da tutte e due le agende: l'orario
        del giorno è di Mare, e a Mare non compariva più perché ora è del Centro."""
        day = timezone.localdate() + dt.timedelta(days=7)
        ShiftOverride.objects.create(operator=self.anna, date=day, windows=[[600, 960]], location=self.mare)
        # un orario del giorno passato, o senza sede, non conta
        ShiftOverride.objects.create(
            operator=self.anna, date=timezone.localdate() - dt.timedelta(days=1), windows=[[600, 960]], location=self.mare,
        )
        ShiftOverride.objects.create(operator=self.anna, date=day + dt.timedelta(days=1), windows=[[600, 960]])
        res = put_json(self.client, f"/api/staff/{self.anna.id}", {"location_id": self.centro.id}, **self.auth)
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn("Mare", res.json()["detail"])
        self.assertIn(day.strftime("%d/%m/%Y"), res.json()["detail"])
        self.anna.refresh_from_db()
        self.assertIsNone(self.anna.location_id)
        ok = put_json(self.client, f"/api/staff/{self.anna.id}", {"location_id": self.mare.id}, **self.auth)
        self.assertEqual(ok.status_code, 200, ok.content)

    def centro_member(self):
        from apps.accounts.models import Membership, Role, User
        from common.testing import bearer

        user = User.objects.create_user(email="centro@theparlour.it", password="x" * 10)
        role = Role.objects.create(salon=self.salon, name="Team del Centro", scopes=["team"])
        membership = Membership.objects.create(user=user, salon=self.salon, role=role)
        membership.locations.set([self.centro])
        return bearer(user, self.salon)

    def test_a_member_of_centro_cannot_put_a_shift_at_mare(self):
        auth = self.centro_member()
        WeeklyShift.objects.create(operator=self.anna, weekday=3, start_min=540, end_min=1140, location=self.mare)
        url = f"/api/staff/{self.anna.id}/shifts"
        # i turni di Mare che c'erano tornano com'erano, uno nuovo a Mare no
        keep = put_json(self.client, url, {"shifts": [
            {"weekday": 3, "start_min": 540, "end_min": 1140, "location_id": self.mare.id},
        ]}, **auth)
        self.assertEqual(keep.status_code, 200, keep.content)
        new = put_json(self.client, url, {"shifts": [
            {"weekday": 3, "start_min": 540, "end_min": 1140, "location_id": self.mare.id},
            {"weekday": 4, "start_min": 600, "end_min": 1140, "location_id": self.mare.id},
        ]}, **auth)
        self.assertEqual(new.status_code, 403)

    def test_a_member_of_centro_leaves_the_shifts_at_mare_as_they_are(self):
        """Profili sede e turni per sede insieme: chi vede solo il Centro
        riscrive gli orari di Anna, che gira fra le sedi, ma i suoi turni di
        Mare restano quelli che ha deciso chi vede Mare. Spostando il giovedì
        di Mare al Centro, o togliendolo, Anna spariva dall'agenda e dalle
        prenotazioni di Mare del giovedì: è la manager di Nord che spostava
        Giulia su Nord (rilievo 17), un turno alla volta."""
        auth = self.centro_member()
        WeeklyShift.objects.create(operator=self.anna, weekday=0, start_min=540, end_min=1140, location=self.centro)
        WeeklyShift.objects.create(
            operator=self.anna, weekday=3, start_min=540, end_min=1140, location=self.mare,
            break_start_min=780, break_end_min=840,
        )
        url = f"/api/staff/{self.anna.id}/shifts"
        centro = {"weekday": 0, "start_min": 600, "end_min": 1080, "location_id": self.centro.id}
        mare = {
            "weekday": 3, "start_min": 540, "end_min": 1140, "location_id": self.mare.id,
            "break_start_min": 780, "break_end_min": 840,
        }
        for changed in (
            {**mare, "start_min": 600},  # un altro orario
            {**mare, "location_id": self.centro.id},  # portato al Centro
            {**mare, "location_id": None},  # in tutte le sedi
        ):
            res = put_json(self.client, url, {"shifts": [centro, changed]}, **auth)
            self.assertEqual(res.status_code, 403, changed)
            self.assertIn("sedi a cui non hai accesso", res.json()["detail"])
        res = put_json(self.client, url, {"shifts": [centro]}, **auth)  # tolto
        self.assertEqual(res.status_code, 403)
        self.assertEqual(
            sorted(WeeklyShift.objects.filter(operator=self.anna).values_list("weekday", "start_min", "location_id")),
            [(0, 540, self.centro.id), (3, 540, self.mare.id)],
        )
        # il Centro sì, con Mare com'era; anche in due righe al posto della
        # pausa (la scheda le scrive così), che sono lo stesso orario
        same_hours = [
            {"weekday": 3, "start_min": 540, "end_min": 780, "location_id": self.mare.id},
            {"weekday": 3, "start_min": 840, "end_min": 1140, "location_id": self.mare.id},
        ]
        for rows in ([centro, mare], [centro, *same_hours]):
            res = put_json(self.client, url, {"shifts": rows}, **auth)
            self.assertEqual(res.status_code, 200, res.content)
        # chi le vede tutte cambia anche Mare, come prima
        res = self.put_shifts([centro, {**mare, "start_min": 600}])
        self.assertEqual(res.status_code, 200, res.content)

    def test_deleting_a_location_takes_its_shifts_away(self):
        """Non diventano «di tutte le sedi»: Anna non deve comparire al Centro
        nei giorni in cui lavorava a Mare."""
        self.put_shifts([
            {"weekday": 0, "start_min": 540, "end_min": 1140, "location_id": self.centro.id},
            {"weekday": 3, "start_min": 540, "end_min": 1140, "location_id": self.mare.id},
        ])
        self.mare.delete()
        self.assertEqual(list(WeeklyShift.objects.filter(operator=self.anna).values_list("weekday", flat=True)), [0])


class RosterByLocationApiTests(StaffApiTestCase):
    def setUp(self):
        super().setUp()
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.mare = Location.objects.create(salon=self.salon, name="Mare")
        SalonSettings.objects.create(
            salon=self.salon, opening_hours_week=WEEKDAYS_9_19,
            location_opening_hours={str(self.mare.id): WEEKDAYS_9_19 | {"6": [["10:00", "14:00"]]}},
        )
        self.anna = Operator.objects.create(salon=self.salon, first_name="Anna", last_name="A")
        for weekday in range(3):
            WeeklyShift.objects.create(operator=self.anna, weekday=weekday, start_min=540, end_min=1140, location=self.centro)
        for weekday in range(3, 7):
            WeeklyShift.objects.create(operator=self.anna, weekday=weekday, start_min=540, end_min=1140, location=self.mare)

    def get(self, **params):
        res = self.client.get("/api/staff/roster", {"start": MONDAY.isoformat(), "days": 7, **params}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_the_roster_of_mare_has_her_mare_days_and_the_hours_of_mare(self):
        out = self.get(location_id=self.mare.id)
        cells = [day["cells"][0] for day in out["days"]]
        self.assertEqual([bool(cell["windows"]) for cell in cells], [False] * 3 + [True] * 4)
        self.assertEqual(cells[6]["windows"], [["10:00", "14:00"]])
        self.assertEqual(out["days"][6]["opening"], [["10:00", "14:00"]])
        centro = self.get(location_id=self.centro.id)
        self.assertEqual([bool(day["cells"][0]["windows"]) for day in centro["days"]], [True] * 3 + [False] * 4)
        self.assertEqual(centro["days"][6]["opening"], [])

    def test_without_location_every_day_with_where(self):
        out = self.get()
        cells = [day["cells"][0] for day in out["days"]]
        self.assertTrue(all(cell["windows"] for cell in cells))
        self.assertEqual(cells[0]["location_ids"], [self.centro.id])
        self.assertEqual(cells[6]["location_ids"], [self.mare.id])
        self.assertEqual(out["days"][6]["opening"], [])  # gli orari del salone


class LocationHoursAndHrTests(LocationShiftsBase):
    """Il riepilogo HR conta un giorno di ferie se quel giorno avrebbe
    lavorato: la domenica a Mare (aperta) conta, anche se il salone è chiuso."""

    def test_a_sunday_of_vacation_at_mare_counts(self):
        from ..hr import hr_summary

        self.settings.opening_hours_week = WEEKDAYS_9_19
        self.settings.location_opening_hours = {str(self.mare.id): WEEKDAYS_9_19 | {"6": [["10:00", "14:00"]]}}
        self.settings.save()
        self.shift(6, self.mare, 540, 1140)
        Absence.objects.create(operator=self.anna, date_from=SUNDAY, date_to=SUNDAY, type=Absence.Type.VACATION)
        summary = hr_summary(_prefetched(self.anna), SUNDAY.year)
        self.assertEqual(summary["vacation"]["used_days"], 1)

    def test_without_shifts_the_sunday_counts_if_her_location_is_open(self):
        """Senza turni si guarda se il centro era aperto: per un'operatrice di
        Mare, gli orari di Mare."""
        from ..hr import hr_summary

        self.settings.opening_hours_week = WEEKDAYS_9_19
        self.settings.location_opening_hours = {str(self.mare.id): WEEKDAYS_9_19 | {"6": [["10:00", "14:00"]]}}
        self.settings.save()
        Absence.objects.create(operator=self.anna, date_from=SUNDAY, date_to=SUNDAY, type=Absence.Type.VACATION)
        self.assertEqual(hr_summary(_prefetched(self.anna), SUNDAY.year)["vacation"]["used_days"], 0)
        self.anna.location = self.mare
        self.anna.save(update_fields=["location"])
        self.assertEqual(hr_summary(_prefetched(self.anna), SUNDAY.year)["vacation"]["used_days"], 1)


class DayOverrideByLocationApiTests(_StaffSetup):
    """L'orario di un giorno cambiato dall'agenda di una sede."""

    def setUp(self):
        super().setUp()
        self.owner = self._member("titolare@theparlour.it", owner=True)
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.mare = Location.objects.create(salon=self.salon, name="Mare")
        self.day = timezone.localdate() + dt.timedelta(days=10)
        self.url = f"/api/staff/{self.anna.id}/days/{self.day.isoformat()}"

    def pattern(self, location):
        for weekday in range(7):
            WeeklyShift.objects.create(
                operator=self.anna, weekday=weekday, start_min=540, end_min=1140, location=location
            )

    def test_without_shifts_by_location_the_day_is_valid_everywhere_as_before(self):
        self.pattern(None)
        day = self.client.get(self.url, {"location_id": self.mare.id}, **self.owner).json()
        self.assertEqual(day["windows"], [["09:00", "19:00"]])
        self.assertIsNone(day["location_id"])
        res = put_json(self.client, self.url, {"windows": [{"start_min": 600, "end_min": 900}]}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIsNone(ShiftOverride.objects.get().location_id)
        anna = _prefetched(self.anna)
        self.assertEqual(shift_windows(anna, self.day, self.centro), [(600, 900)])
        self.assertEqual(shift_windows(anna, self.day, self.mare), [(600, 900)])

    def test_the_view_of_mare_shows_the_mare_shifts_and_saves_at_mare(self):
        self.pattern(self.centro)
        at_mare = self.client.get(self.url, {"location_id": self.mare.id}, **self.owner).json()
        self.assertEqual((at_mare["windows"], at_mare["pattern_windows"]), ([], []))
        self.assertEqual(at_mare["location_id"], self.mare.id, "con turni per sede, la sede della vista")
        at_centro = self.client.get(self.url, {"location_id": self.centro.id}, **self.owner).json()
        self.assertEqual(at_centro["windows"], [["09:00", "19:00"]])
        # dall'agenda di Mare: quel giorno lavora a Mare, al Centro non c'è
        res = put_json(
            self.client, self.url + f"?location_id={self.mare.id}",
            {"windows": [{"start_min": 600, "end_min": 900}], "location_id": self.mare.id}, **self.owner,
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["windows"], [["10:00", "15:00"]])
        self.assertEqual(res.json()["override"]["location_id"], self.mare.id)
        anna = _prefetched(self.anna)
        self.assertEqual(shift_windows(anna, self.day, self.mare), [(600, 900)])
        self.assertEqual(shift_windows(anna, self.day, self.centro), [])

    def test_saved_without_location_it_keeps_the_one_it_had_or_the_one_of_her_shifts(self):
        """La dashboard di prima non manda la sede: un orario nuovo prende
        quella dei turni di quel giorno, uno già salvato tiene la sua."""
        self.pattern(self.centro)
        put_json(self.client, self.url, {"windows": [{"start_min": 600, "end_min": 900}]}, **self.owner)
        self.assertEqual(ShiftOverride.objects.get().location_id, self.centro.id)
        ShiftOverride.objects.update(location=self.mare)
        put_json(self.client, self.url, {"windows": [{"start_min": 660, "end_min": 900}]}, **self.owner)
        self.assertEqual(ShiftOverride.objects.get().location_id, self.mare.id)
        # null detto = in tutte le sue sedi
        put_json(self.client, self.url, {"windows": [{"start_min": 660, "end_min": 900}], "location_id": None}, **self.owner)
        self.assertIsNone(ShiftOverride.objects.get().location_id)

    def test_visits_are_checked_in_their_own_location(self):
        """Una visita al Centro non sta nell'orario di Mare, anche se l'ora coincide."""
        self.pattern(None)
        visit = self._visit(aware(self.day, 11), [(self.cut, self.anna)])
        visit.location = self.centro
        visit.save(update_fields=["location"])
        res = put_json(
            self.client, self.url, {"windows": [{"start_min": 600, "end_min": 900}], "location_id": self.mare.id},
            **self.owner,
        )
        self.assertEqual(res.status_code, 409, res.content)
        res = put_json(
            self.client, self.url, {"windows": [{"start_min": 600, "end_min": 900}], "location_id": None},
            **self.owner,
        )
        self.assertEqual(res.status_code, 200, res.content)

    def test_a_location_of_another_salon_or_not_hers_is_refused(self):
        self.pattern(None)
        other = Location.objects.create(salon=Salon.objects.create(name="Altro", slug="altro"), name="Altrove")
        res = put_json(self.client, self.url, {"windows": [], "location_id": other.id}, **self.owner)
        self.assertEqual(res.status_code, 404)
        self.anna.location = self.centro
        self.anna.save(update_fields=["location"])
        res = put_json(self.client, self.url, {"windows": [], "location_id": self.mare.id}, **self.owner)
        self.assertEqual(res.status_code, 400)
        self.assertFalse(ShiftOverride.objects.exists())


class DayAtOtherLocationsApiTests(_StaffSetup):
    """Profili sede e orario del giorno per sede insieme.

    L'orario di un giorno sostituisce i turni di quel giorno in tutte le sedi
    in cui valgono: scritto dall'agenda del Centro sul giovedì che Anna passa a
    Mare, la toglieva da Mare (o le cambiava l'orario lì) senza che chi vede
    Mare lo sapesse. Chi vede solo il Centro cambia l'orario dei giorni senza
    turni di altre sedi, come prima; quello di un giorno con un turno (o un
    orario del giorno) a Mare lo cambia chi vede Mare.
    """

    def setUp(self):
        super().setUp()
        from apps.accounts.models import Membership

        self.owner = self._member("titolare@theparlour.it", owner=True)
        self.centro = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.mare = Location.objects.create(salon=self.salon, name="Mare")
        self.day = timezone.localdate() + dt.timedelta(days=10)
        self.url = f"/api/staff/{self.anna.id}/days/{self.day.isoformat()}"
        self.centro_only = self._member("centro@theparlour.it", scopes=["team", "agenda"])
        Membership.objects.get(user__email="centro@theparlour.it").locations.set([self.centro])
        self.body = {"windows": [{"start_min": 600, "end_min": 900}]}

    pattern = DayOverrideByLocationApiTests.pattern

    def test_a_day_at_mare_stays_as_it_is(self):
        self.pattern(self.mare)
        for extra in ({}, {"location_id": self.centro.id}, {"location_id": None}):
            res = put_json(self.client, self.url, {**self.body, **extra}, **self.centro_only)
            self.assertEqual(res.status_code, 403, extra)
            self.assertIn("sede a cui non hai accesso", res.json()["detail"])
        self.assertFalse(ShiftOverride.objects.exists())
        ShiftOverride.objects.create(operator=self.anna, date=self.day, windows=[[540, 1140]], location=self.mare)
        res = put_json(self.client, self.url, {**self.body, "location_id": self.centro.id}, **self.centro_only)
        self.assertEqual(res.status_code, 403)
        self.assertEqual(self.client.delete(self.url, **self.centro_only).status_code, 403)
        self.assertEqual(ShiftOverride.objects.get().windows, [[540, 1140]])
        # chi vede anche Mare sì
        res = put_json(self.client, self.url, self.body, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)

    def test_a_day_at_centro_or_without_location_is_hers_to_change(self):
        for location in (self.centro, None):
            WeeklyShift.objects.all().delete()
            ShiftOverride.objects.all().delete()
            self.pattern(location)
            res = put_json(self.client, self.url, self.body, **self.centro_only)
            self.assertEqual(res.status_code, 200, res.content)
            self.assertEqual(ShiftOverride.objects.get().location_id, location.id if location else None)
            self.assertEqual(self.client.delete(self.url, **self.centro_only).status_code, 200)
            self.assertFalse(ShiftOverride.objects.exists())
