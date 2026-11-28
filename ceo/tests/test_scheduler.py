"""Cadence tests: the difference between 'always on' and 'sometimes catches up'."""
import unittest
from datetime import datetime, timedelta, timezone

from ceo import scheduler

SAT = timezone.utc


def at(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=SAT)


class ParseSpec(unittest.TestCase):
    def test_daily(self):
        self.assertEqual(scheduler.parse_spec("daily@06:15"), ("daily", None, 6, 15))

    def test_weekly(self):
        self.assertEqual(scheduler.parse_spec("weekly@mon 07:30"), ("weekly", 0, 7, 30))
        self.assertEqual(scheduler.parse_spec("weekly@fri 17:00"), ("weekly", 4, 17, 0))

    def test_event(self):
        self.assertEqual(scheduler.parse_spec("event:new_order")[0], "event")

    def test_rejects_nonsense(self):
        for bad in ["daily", "hourly@10:00", "daily@25:00", "weekly@funday 09:00",
                    "weekly@mon", "event:"]:
            with self.assertRaises(scheduler.SpecError):
                scheduler.parse_spec(bad)


class Occurrence(unittest.TestCase):
    def test_daily_before_time_uses_yesterday(self):
        # 05:00 on the 10th, job is 06:15 -> last occurrence is the 9th
        self.assertEqual(scheduler.last_occurrence("daily@06:15", at(2026, 3, 10, 5)),
                         at(2026, 3, 9, 6, 15))

    def test_daily_after_time_is_today(self):
        self.assertEqual(scheduler.last_occurrence("daily@06:15", at(2026, 3, 10, 9)),
                         at(2026, 3, 10, 6, 15))

    def test_weekly_lands_on_the_right_weekday(self):
        # 2026-03-11 is a Wednesday; the Monday job last fired on the 9th
        self.assertEqual(scheduler.last_occurrence("weekly@mon 07:30",
                                                   at(2026, 3, 11, 12)),
                         at(2026, 3, 9, 7, 30))

    def test_weekly_before_the_hour_falls_back_a_week(self):
        # Monday 06:00, job at 07:30 -> the previous Monday
        self.assertEqual(scheduler.last_occurrence("weekly@mon 07:30",
                                                   at(2026, 3, 9, 6)),
                         at(2026, 3, 2, 7, 30))


class IsDue(unittest.TestCase):
    def test_never_run_is_due(self):
        self.assertTrue(scheduler.is_due("daily@06:15", None, at(2026, 3, 10, 9)))

    def test_already_run_today_is_not_due(self):
        self.assertFalse(scheduler.is_due("daily@06:15", at(2026, 3, 10, 6, 15),
                                          at(2026, 3, 10, 23)))

    def test_downtime_coalesces_to_one_run(self):
        """Three days off is still one run - not a backlog of three."""
        last = at(2026, 3, 6, 6, 15)
        now = at(2026, 3, 10, 12)
        self.assertTrue(scheduler.is_due("daily@06:15", last, now))
        occurrence = scheduler.last_occurrence("daily@06:15", now)
        after = occurrence + timedelta(minutes=1)
        self.assertFalse(scheduler.is_due("daily@06:15", after, now))

    def test_event_specs_never_fire_on_the_clock(self):
        self.assertFalse(scheduler.is_due("event:new_lead", None, at(2026, 3, 10, 9)))

    def test_key_is_stable_within_an_occurrence(self):
        first = scheduler.occurrence_key("daily@06:15", at(2026, 3, 10, 9))
        second = scheduler.occurrence_key("daily@06:15", at(2026, 3, 10, 22))
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
