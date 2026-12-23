from __future__ import annotations

import unittest

from lucifer_engine.health import score_session

NOW = 1_700_000_000_000
MIN = 60_000


def healthy(**overrides):
    state = {
        "now": NOW,
        "held": False,
        "cookie_count": 8,
        "listener_last_event_at": NOW - 2 * MIN,
        "e2ee_expected": True,
        "e2ee_connected": True,
        "last_ping_at": NOW - 5 * MIN,
        "last_cookie_save_at": NOW - 10 * MIN,
        "rss_mb": 120,
        "max_rss_mb": 512,
        "recent_restarts": 0,
    }
    state.update(overrides)
    return state


class HealthScoreTest(unittest.TestCase):
    def test_perfect_state_scores_100(self):
        result = score_session(healthy())
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["label"], "Excellent")

    def test_hold_is_an_automatic_zero(self):
        result = score_session(healthy(held=True))
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["label"], "Held")

    def test_few_cookies_penalizes(self):
        result = score_session(healthy(cookie_count=2))
        self.assertEqual(result["score"], 75)
        self.assertFalse(
            next(c for c in result["checks"] if c["name"] == "cookies")["ok"]
        )

    def test_stale_listener_penalizes(self):
        result = score_session(healthy(listener_last_event_at=NOW - 30 * MIN))
        self.assertLess(result["score"], 100)

    def test_never_had_events_penalizes(self):
        result = score_session(healthy(listener_last_event_at=None))
        self.assertLess(result["score"], 100)

    def test_e2ee_down_penalizes_only_when_expected(self):
        down = score_session(healthy(e2ee_connected=False))
        not_expected = score_session(healthy(e2ee_expected=False, e2ee_connected=False))
        self.assertLess(down["score"], not_expected["score"])

    def test_memory_pressure_penalizes(self):
        self.assertLess(
            score_session(healthy(rss_mb=500, max_rss_mb=512))["score"], 100
        )

    def test_many_restarts_penalize(self):
        self.assertLess(score_session(healthy(recent_restarts=4))["score"], 100)

    def test_labels_are_reported(self):
        result = score_session(
            healthy(
                cookie_count=2,
                listener_last_event_at=None,
                e2ee_connected=False,
            )
        )
        self.assertIn(
            result["label"], {"Excellent", "Good", "Degraded", "Poor", "Critical"}
        )


if __name__ == "__main__":
    unittest.main()
