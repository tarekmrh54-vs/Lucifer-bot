from __future__ import annotations

import unittest

from lucifer_engine import runtime
from lucifer_engine.health import score_session


class RuntimeTest(unittest.TestCase):
    def test_touch_event_updates_state(self):
        before = runtime.last_event_at_ms
        try:
            runtime.touch_event(now_ms=123456)
            self.assertEqual(runtime.last_event_at_ms, 123456)
        finally:
            runtime.last_event_at_ms = before

    def test_snapshot_has_expected_keys(self):
        snapshot = runtime.snapshot()
        for key in (
            "started_at_ms",
            "last_event_at_ms",
            "cookie_count",
            "e2ee_expected",
            "e2ee_connected",
            "restart_times",
        ):
            self.assertIn(key, snapshot)

    def test_health_inputs_are_accepted_by_score_session(self):
        result = score_session(
            runtime.health_inputs(now_ms=runtime.started_at_ms + 1000)
        )
        self.assertIn("score", result)
        self.assertIsInstance(result["score"], int)


if __name__ == "__main__":
    unittest.main()
