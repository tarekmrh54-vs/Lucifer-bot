from __future__ import annotations

import unittest

from lucifer_engine.owner_guard import OwnerGuard
from tests.support import Clock


class OwnerGuardTest(unittest.TestCase):
    def test_first_check_per_thread_passes(self):
        guard = OwnerGuard(now_fn=Clock())
        self.assertTrue(guard.take(123))

    def test_immediate_repeat_is_throttled(self):
        clock = Clock()
        guard = OwnerGuard(cooldown_ms=60_000, now_fn=clock)
        self.assertTrue(guard.take(123))
        self.assertFalse(guard.take(123))

    def test_other_threads_are_independent(self):
        clock = Clock()
        guard = OwnerGuard(cooldown_ms=60_000, now_fn=clock)
        self.assertTrue(guard.take(123))
        self.assertTrue(guard.take(456))

    def test_passes_again_after_the_cooldown(self):
        clock = Clock()
        guard = OwnerGuard(cooldown_ms=60_000, now_fn=clock)
        guard.take(123)
        clock.advance(60)
        self.assertTrue(guard.take(123))

    def test_reset_clears_throttling(self):
        clock = Clock()
        guard = OwnerGuard(now_fn=clock)
        guard.take(123)
        guard.reset()
        self.assertTrue(guard.take(123))


if __name__ == "__main__":
    unittest.main()
