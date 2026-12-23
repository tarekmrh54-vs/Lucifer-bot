from __future__ import annotations

import unittest

from lucifer_engine.presence import Presence
from tests.support import Clock


def make(clock: Clock, random_value: float = 0.0, **config):
    return Presence(
        config,
        now_fn=clock,
        random_fn=lambda low, high: low + (high - low) * random_value,
    )


class PresenceTest(unittest.TestCase):
    def test_disabled_is_always_online(self):
        clock = Clock()
        presence = make(clock, enabled=False)
        clock.advance(10_000)
        self.assertTrue(presence.is_online())

    def test_starts_offline_then_goes_online(self):
        clock = Clock()
        presence = make(clock)
        self.assertTrue(presence.is_online())  # first check opens a window
        self.assertTrue(presence.is_online())

    def test_online_window_expires_into_offline(self):
        clock = Clock()
        presence = make(clock)  # online duration = 36 min = 2160s
        self.assertTrue(presence.is_online())
        clock.advance(2160)
        self.assertFalse(presence.is_online())
        clock.advance(60)
        self.assertFalse(presence.is_online())

    def test_offline_window_expires_into_online(self):
        clock = Clock()
        presence = make(clock)
        presence.is_online()
        clock.advance(2160)  # online window over -> offline for 35 min
        self.assertFalse(presence.is_online())
        clock.advance(35 * 60)
        self.assertTrue(presence.is_online())

    def test_windows_honor_the_upper_bounds(self):
        clock = Clock()
        presence = make(clock, random_value=1.0)  # max durations
        self.assertTrue(presence.is_online())
        clock.advance(143 * 60 - 1)
        self.assertTrue(presence.is_online())
        clock.advance(1)
        self.assertFalse(presence.is_online())

    def test_reset_restarts_the_cycle(self):
        clock = Clock()
        presence = make(clock)
        presence.is_online()
        clock.advance(2160)
        presence.is_online()  # now offline
        presence.reset()
        self.assertTrue(presence.is_online())


if __name__ == "__main__":
    unittest.main()
