from __future__ import annotations

import unittest
from datetime import datetime, timezone

from lucifer_engine.protection import Protection
from tests.support import Clock


def make(clock: Clock, hour: int = 12, **settings):
    protection_settings = {
        k: v for k, v in settings.items() if k not in ("ownerCooldownMs", "ownerEnabled")
    }
    owner_settings = {
        "enabled": settings.get("ownerEnabled", True),
        "cooldownMs": settings.get("ownerCooldownMs", 60_000),
    }
    return Protection(
        protection_settings,
        owner_settings=owner_settings,
        now_fn=clock,
        clock_fn=lambda: datetime(2026, 12, 16, hour, tzinfo=timezone.utc),
        random_fn=lambda low, high: low,
    )


class ProtectionTest(unittest.TestCase):
    def test_exposes_the_sub_systems(self):
        protection = make(Clock())
        for name in ("sleep_hours", "presence", "activity", "owner_guard"):
            self.assertTrue(hasattr(protection, name), name)

    def test_online_is_false_while_sleeping(self):
        clock = Clock()
        protection = make(clock, hour=3, sleepHours={"enabled": True, "start": 1, "end": 7, "timezone": "UTC"})
        self.assertTrue(protection.is_sleeping())
        self.assertFalse(protection.is_online())

    def test_online_follows_presence_when_awake(self):
        clock = Clock()
        protection = make(clock, hour=12)
        self.assertTrue(protection.is_online())

    def test_activities_are_suspended_while_sleeping(self):
        clock = Clock()
        protection = make(clock, hour=3, sleepHours={"enabled": True, "start": 1, "end": 7})
        clock.advance(60 * 60)
        self.assertEqual(protection.due_activities(), [])

    def test_activities_are_due_when_awake(self):
        clock = Clock()
        protection = make(clock, hour=12)
        clock.advance(60 * 60)
        self.assertIn("ping", protection.due_activities())

    def test_mark_done_reschedules(self):
        clock = Clock()
        protection = make(clock, hour=12)
        clock.advance(60 * 60)
        protection.mark_done("ping")
        self.assertNotIn("ping", protection.due_activities())

    def test_owner_checks_are_throttled(self):
        clock = Clock()
        protection = make(clock)
        self.assertTrue(protection.should_ensure_owner(123))
        self.assertFalse(protection.should_ensure_owner(123))
        clock.advance(61)
        self.assertTrue(protection.should_ensure_owner(123))

    def test_owner_guard_can_be_disabled(self):
        protection = make(Clock(), ownerEnabled=False)
        self.assertFalse(protection.should_ensure_owner(123))


if __name__ == "__main__":
    unittest.main()
