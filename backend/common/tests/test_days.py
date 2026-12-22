"""I giorni del salone come istanti (`common.days`)."""

import datetime as dt

from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from common.days import day_bounds, in_days


class DayBoundsTests(SimpleTestCase):
    def test_a_day_goes_from_one_midnight_of_the_salon_to_the_next(self):
        start, end = day_bounds(dt.date(2026, 12, 22))
        self.assertEqual(start.isoformat(), "2026-12-22T00:00:00+01:00")
        self.assertEqual(end.isoformat(), "2026-12-23T00:00:00+01:00")

    def test_the_last_day_is_included(self):
        start, end = day_bounds(dt.date(2026, 12, 22), dt.date(2026, 12, 28))
        self.assertEqual((timezone.localdate(start), timezone.localdate(end)), (dt.date(2026, 12, 22), dt.date(2026, 12, 29)))

    def test_the_sundays_when_the_clock_changes(self):
        for day, hours in ((dt.date(2027, 3, 28), 23), (dt.date(2026, 10, 25), 25)):
            start, end = (instant.astimezone(dt.timezone.utc) for instant in day_bounds(day))
            self.assertEqual((end - start).total_seconds() / 3600, hours)

    def test_an_absurd_date_is_not_an_error(self):
        """Battendo l'anno a mano nel filtro delle vendite il campo manda «0001-01-01»."""
        for day in (dt.date.min, dt.date.max):
            start, end = (instant.astimezone(dt.timezone.utc) for instant in day_bounds(day))
            self.assertLess(start, end)


class InDaysTests(TestCase):
    def test_it_keeps_what_the_cast_to_date_kept(self):
        from apps.agenda.models import Pause
        from apps.core.models import Salon
        from apps.staff.models import Operator

        salon = Salon.objects.create(name="Giorni", slug="giorni")
        operator = Operator.objects.create(salon=salon, first_name="Giulia", last_name="B")
        day = dt.date(2026, 12, 22)
        for start in ("2026-12-21T23:59", "2026-12-22T00:00", "2026-12-22T23:45", "2026-12-23T00:00", "2026-12-23T12:00"):
            Pause.objects.create(
                salon=salon, operator=operator, duration_min=5,
                start=timezone.make_aware(dt.datetime.fromisoformat(start)),
            )
        self.assertEqual(Pause.objects.filter(in_days("start", day)).count(), 2)
        two_days = Pause.objects.filter(in_days("start", day, day + dt.timedelta(days=1)))
        self.assertQuerySetEqual(
            two_days.order_by("start"), Pause.objects.filter(start__date__gte=day).order_by("start"),
        )
