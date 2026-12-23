from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from lucifer_engine.sleep_hours import SleepHours


def at(hour: int, minute: int = 0, offset_hours: int = 0) -> datetime:
    return datetime(
        2026, 12, 16, hour, minute, tzinfo=timezone(timedelta(hours=offset_hours))
    )


def make(now: datetime, **config) -> SleepHours:
    return SleepHours(config, now_fn=lambda: now)


class SleepHoursTest(unittest.TestCase):
    def test_disabled_never_sleeps(self):
        self.assertFalse(make(at(3), enabled=False, start=1, end=7).is_sleeping())

    def test_inside_window_sleeps(self):
        self.assertTrue(make(at(3), start=1, end=7).is_sleeping())

    def test_outside_window_awake(self):
        self.assertFalse(make(at(12), start=1, end=7).is_sleeping())

    def test_window_is_start_inclusive_end_exclusive(self):
        self.assertTrue(make(at(1), start=1, end=7).is_sleeping())
        self.assertFalse(make(at(7), start=1, end=7).is_sleeping())

    def test_wrap_around_window(self):
        for hour, expected in (
            (22, True),
            (23, True),
            (5, True),
            (6, False),
            (12, False),
        ):
            self.assertEqual(
                make(at(hour), start=22, end=6).is_sleeping(), expected, hour
            )

    def test_uses_the_timezone_of_the_given_datetime(self):
        # 03:00 at UTC+2 is inside 01-07 even though UTC is 01:00.
        self.assertTrue(
            make(at(3, offset_hours=2), start=1, end=7).is_sleeping()
        )

    def test_equal_start_end_never_sleeps(self):
        self.assertFalse(make(at(3), start=5, end=5).is_sleeping())

    def test_invalid_hours_do_not_raise(self):
        self.assertIsInstance(make(at(3), start="oops", end=None).is_sleeping(), bool)


if __name__ == "__main__":
    unittest.main()
