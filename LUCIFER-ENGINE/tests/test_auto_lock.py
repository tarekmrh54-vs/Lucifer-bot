from __future__ import annotations

import unittest

from lucifer_engine.auto_lock import AutoLock
from tests.support import Clock


class AutoLockTest(unittest.TestCase):
    def make(self, **config):
        clock = Clock()
        return AutoLock(config or None, now_fn=clock), clock

    def test_normal_traffic_is_allowed(self):
        guard, _ = self.make()
        self.assertTrue(all(guard.check("u1") for _ in range(5)))

    def test_global_flood_locks_the_bot(self):
        guard, _ = self.make()
        for _ in range(15):
            guard.check("u1")
        self.assertTrue(guard.locked)
        self.assertFalse(guard.check("u2"))

    def test_unlocks_after_configured_minutes(self):
        guard, clock = self.make(unlock_after_minutes=1)
        for _ in range(15):
            guard.check("u1")
        self.assertTrue(guard.locked)
        clock.advance(61)
        self.assertTrue(guard.check("u2"))
        self.assertFalse(guard.locked)

    def test_single_sender_flood_locks(self):
        guard, _ = self.make()
        for _ in range(10):
            guard.check("spammer")
        self.assertTrue(guard.locked)

    def test_window_slides(self):
        guard, clock = self.make(max_commands=3, window_seconds=10)
        guard.check("u1")
        guard.check("u1")
        clock.advance(11)
        # The old attempts slid out of the window, so this is not a flood.
        self.assertTrue(guard.check("u1"))
        self.assertFalse(guard.locked)

    def test_camel_case_settings_are_honored(self):
        clock = Clock()
        guard = AutoLock(
            {
                "maxCommands": 2,
                "windowSeconds": 30,
                "unlockAfterMinutes": 1,
                "senderMaxCmds": 100,
                "senderWindowSeconds": 20,
            },
            now_fn=clock,
        )
        self.assertTrue(guard.check("u1"))
        self.assertTrue(guard.check("u2"))
        self.assertTrue(guard.locked)
        clock.advance(61)
        self.assertTrue(guard.check("u3"))
        self.assertFalse(guard.locked)

    def test_stats_report_counts(self):
        guard, _ = self.make(max_commands=2)
        guard.check("u1")
        guard.check("u1")
        guard.check("u1")
        stats = guard.stats()
        self.assertEqual(stats["lock_count"], 1)
        self.assertEqual(stats["accepted"], 2)
        self.assertEqual(stats["blocked"], 1)

    def test_sender_history_is_pruned(self):
        guard, clock = self.make(max_commands=1000)
        for index in range(100):
            guard.check(f"user-{index}")
        clock.advance(25)  # past the 20s sender window
        guard.check("fresh")
        self.assertLess(guard.stats()["senders_tracked"], 100)


if __name__ == "__main__":
    unittest.main()
