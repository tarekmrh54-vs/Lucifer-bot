from __future__ import annotations

import unittest

from lucifer_engine.watchdog import decide

NOW = 1_700_000_000_000
MIN = 60_000


def state(**overrides):
    base = {
        "now": NOW,
        "held": False,
        "restarting": False,
        "rss_mb": 100,
        "memory_breaches": 0,
        "event_loop_p99_ms": 10,
        "event_loop_breaches": 0,
        "restart_timestamps": [],
        "unhandled_rejections": [],
        "listener": {
            "expected": True,
            "connected": True,
            "started_at": NOW - 10 * MIN,
            "last_alive_at": NOW - 1 * MIN,
        },
        "e2ee": {
            "expected": True,
            "connected": True,
            "down_since": 0,
            "recoveries": 0,
        },
    }
    base.update(overrides)
    return base


class DecideTest(unittest.TestCase):
    def test_healthy_state_does_nothing(self):
        self.assertEqual(decide(state())["action"], "none")

    def test_busy_states_do_nothing(self):
        self.assertEqual(decide(state(held=True))["action"], "none")
        self.assertEqual(decide(state(restarting=True))["action"], "none")

    def test_rejection_storm_requests_restart(self):
        rejections = [NOW - i for i in range(25)]
        result = decide(state(unhandled_rejections=rejections))
        self.assertEqual(result["action"], "restart")
        self.assertEqual(result["reason"], "unhandled_rejections")
        self.assertFalse(result["hard_restart"])

    def test_old_rejections_are_ignored(self):
        rejections = [NOW - 10 * MIN - i for i in range(25)]
        self.assertEqual(decide(state(unhandled_rejections=rejections))["action"], "none")

    def test_first_memory_breach_requests_gc(self):
        result = decide(state(rss_mb=600))
        self.assertEqual(result["action"], "gc")
        self.assertEqual(result["reason"], "memory")

    def test_repeated_memory_breach_requests_hard_restart(self):
        result = decide(state(rss_mb=600, memory_breaches=2))
        self.assertEqual(result["action"], "restart")
        self.assertTrue(result["hard_restart"])

    def test_event_loop_lag_warns_then_restarts(self):
        self.assertEqual(decide(state(event_loop_p99_ms=5000))["action"], "warn")
        self.assertEqual(
            decide(state(event_loop_p99_ms=5000, event_loop_breaches=2))["action"],
            "restart",
        )

    def test_listener_down_restarts_after_threshold(self):
        down = state(
            listener={
                "expected": True,
                "connected": False,
                "started_at": NOW - 30 * MIN,
                "last_alive_at": NOW - 25 * MIN,
            }
        )
        self.assertEqual(decide(down)["action"], "restart")
        self.assertEqual(decide(down)["reason"], "listener_down")

    def test_listener_down_respects_restart_budget(self):
        down = state(
            listener={
                "expected": True,
                "connected": False,
                "started_at": NOW - 30 * MIN,
                "last_alive_at": NOW - 25 * MIN,
            },
            restart_timestamps=[NOW - i * MIN for i in range(5)],
        )
        self.assertEqual(decide(down)["action"], "warn")

    def test_e2ee_down_reconnects_then_restarts(self):
        e2ee = {"expected": True, "connected": False, "down_since": NOW - 6 * MIN, "recoveries": 0}
        self.assertEqual(decide(state(e2ee=e2ee))["action"], "reconnect_e2ee")
        e2ee = {"expected": True, "connected": False, "down_since": NOW - 31 * MIN, "recoveries": 2}
        self.assertEqual(decide(state(e2ee=e2ee))["action"], "restart")

    def test_e2ee_recoveries_are_capped(self):
        e2ee = {"expected": True, "connected": False, "down_since": NOW - 6 * MIN, "recoveries": 2}
        self.assertEqual(decide(state(e2ee=e2ee))["action"], "none")


if __name__ == "__main__":
    unittest.main()
