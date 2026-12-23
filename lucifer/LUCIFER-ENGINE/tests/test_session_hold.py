from __future__ import annotations

import unittest

from lucifer_engine.session_hold import (
    HOLD_LADDER_MS,
    begin_hold,
    clear_hold,
    describe_hold,
    hold_duration_ms,
    read_hold,
)
from tests.support import temp_dir

HOUR_MS = 3_600_000


class HoldDurationTest(unittest.TestCase):
    def test_first_attempt_is_30_minutes(self):
        self.assertEqual(hold_duration_ms(1), 30 * 60 * 1000)

    def test_ladder_escalates_and_caps(self):
        self.assertEqual(hold_duration_ms(2), 2 * HOUR_MS)
        self.assertEqual(hold_duration_ms(6), 72 * HOUR_MS)
        self.assertEqual(hold_duration_ms(99), 72 * HOUR_MS)

    def test_custom_bounds(self):
        self.assertEqual(hold_duration_ms(1, base_ms=5 * 60 * 1000), HOLD_LADDER_MS[0])
        self.assertEqual(hold_duration_ms(99, max_ms=HOUR_MS), HOUR_MS)


class HoldFileTest(unittest.TestCase):
    def test_no_file_means_inactive(self):
        with temp_dir() as tmp:
            state = read_hold(tmp / "hold.json", now_ms=1000)
            self.assertFalse(state.active)
            self.assertIsNone(state.record)

    def test_hold_is_active_until_expiry_then_expired(self):
        with temp_dir() as tmp:
            path = tmp / "hold.json"
            record = begin_hold(path, reason="checkpoint", now_ms=1000)
            self.assertEqual(record["attempts"], 1)
            self.assertTrue(read_hold(path, now_ms=2000).active)
            state = read_hold(path, now_ms=record["until"] + 1)
            self.assertFalse(state.active)
            self.assertTrue(state.expired)

    def test_repeat_offence_escalates_only_when_recent(self):
        with temp_dir() as tmp:
            path = tmp / "hold.json"
            first = begin_hold(path, reason="checkpoint", now_ms=1000)
            second = begin_hold(path, reason="checkpoint", now_ms=first["until"] + 1000)
            self.assertEqual(second["attempts"], 2)
            # A hold from months ago does not escalate.
            old = begin_hold(
                path, reason="checkpoint", now_ms=second["until"] + 90 * 24 * HOUR_MS
            )
            self.assertEqual(old["attempts"], 1)

    def test_clear_removes_the_file(self):
        with temp_dir() as tmp:
            path = tmp / "hold.json"
            begin_hold(path, reason="checkpoint", now_ms=1000)
            self.assertTrue(clear_hold(path))
            self.assertFalse(read_hold(path, now_ms=2000).active)

    def test_reason_is_redacted_and_truncated(self):
        with temp_dir() as tmp:
            record = begin_hold(
                tmp / "hold.json", reason="c_user=123 xs=secret " + "x" * 400
            )
            self.assertNotIn("secret", record["reason"])
            self.assertLessEqual(len(record["reason"]), 300)

    def test_describe_mentions_reason_and_remaining_time(self):
        record = {"reason": "checkpoint", "attempts": 2, "until": 1000 + 5 * 60 * 1000}
        text = describe_hold(record, now_ms=1000)
        self.assertIn("checkpoint", text)
        self.assertIn("attempt 2", text)
        self.assertIn("5 min remaining", text)


if __name__ == "__main__":
    unittest.main()
