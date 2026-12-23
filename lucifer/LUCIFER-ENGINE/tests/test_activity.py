from __future__ import annotations

import unittest

from lucifer_engine.activity import Activity
from tests.support import Clock


def make(clock: Clock, random_value: float = 0.0, settings=None):
    return Activity(
        settings,
        now_fn=clock,
        random_fn=lambda low, high: low + (high - low) * random_value,
    )


class ActivityTest(unittest.TestCase):
    def test_nothing_is_due_at_start(self):
        clock = Clock()
        activity = make(clock)
        self.assertEqual(activity.due(), [])

    def test_ping_becomes_due_after_its_min_interval(self):
        clock = Clock()
        activity = make(clock)
        clock.advance(10 * 60)
        self.assertEqual(activity.due(), ["ping"])

    def test_visit_becomes_due_after_its_min_interval(self):
        clock = Clock()
        activity = make(clock)
        clock.advance(15 * 60)
        self.assertEqual(activity.due(), ["ping", "visit"])

    def test_asleep_returns_nothing(self):
        clock = Clock()
        activity = make(clock)
        clock.advance(60 * 60)
        self.assertEqual(activity.due(awake=False), [])

    def test_mark_done_reschedules(self):
        clock = Clock()
        activity = make(clock)
        clock.advance(10 * 60)
        self.assertIn("ping", activity.due())
        activity.mark_done("ping")
        self.assertGreater(activity.next_due("ping"), clock())
        self.assertEqual(activity.due(), [])

    def test_disabled_activity_is_never_due(self):
        clock = Clock()
        activity = make(
            clock, settings={"autoPing": {"enabled": False}}
        )
        clock.advance(10 * 60)
        self.assertEqual(activity.due(), [])

    def test_intervals_honor_the_upper_bound(self):
        clock = Clock()
        activity = make(clock, random_value=1.0)  # max intervals
        clock.advance(25 * 60 - 1)
        self.assertEqual(activity.due(), [])
        clock.advance(1)
        self.assertEqual(activity.due(), ["ping"])

    def test_next_due_is_exposed(self):
        clock = Clock()
        activity = make(clock)
        self.assertEqual(activity.next_due("ping"), clock() + 10 * 60)
        self.assertIsNone(activity.next_due("nope"))


if __name__ == "__main__":
    unittest.main()
