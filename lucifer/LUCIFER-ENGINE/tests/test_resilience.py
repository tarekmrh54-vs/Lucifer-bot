from __future__ import annotations

import unittest

from lucifer_engine.resilience import (
    classify_failure,
    next_backoff,
    redact,
    safe_error,
)


class ClassifyFailureTest(unittest.TestCase):
    def test_checkpoint_is_a_session_hold(self):
        failure = classify_failure(RuntimeError("checkpoint required"))
        self.assertEqual(failure.kind, "session")
        self.assertTrue(failure.hold)
        self.assertFalse(failure.retryable)

    def test_auth_required_is_a_session_hold(self):
        failure = classify_failure(RuntimeError("auth_required: login required"))
        self.assertTrue(failure.hold)

    def test_logged_out_cookie_message_is_a_session_hold(self):
        failure = classify_failure(
            RuntimeError("xs is missing or deleted (logged out session)")
        )
        self.assertTrue(failure.hold)

    def test_scraping_warning_is_not_a_hold(self):
        failure = classify_failure(RuntimeError("checkpoint_scraping_warning"))
        self.assertEqual(failure.kind, "scraping_warning")
        self.assertFalse(failure.hold)
        self.assertTrue(failure.retryable)

    def test_network_error_is_transient(self):
        failure = classify_failure(ConnectionResetError("ECONNRESET"))
        self.assertEqual(failure.kind, "transient")
        self.assertFalse(failure.hold)
        self.assertTrue(failure.retryable)

    def test_timeout_is_transient(self):
        self.assertEqual(classify_failure(TimeoutError("timed out")).kind, "transient")

    def test_rate_limit_is_transient(self):
        self.assertEqual(
            classify_failure(RuntimeError("too many requests (429)")).kind,
            "transient",
        )

    def test_unknown_error_retries_with_normal_backoff(self):
        failure = classify_failure(RuntimeError("something odd"))
        self.assertEqual(failure.kind, "unknown")
        self.assertFalse(failure.hold)
        self.assertTrue(failure.retryable)


class NextBackoffTest(unittest.TestCase):
    def test_grows_exponentially_without_jitter(self):
        values = [next_backoff(n, jitter=0, random_fn=lambda: 0.5) for n in range(4)]
        self.assertEqual(values, [1000, 2000, 4000, 8000])

    def test_is_capped_at_max(self):
        self.assertLessEqual(next_backoff(20, max_ms=5000, jitter=0), 5000)

    def test_never_below_250ms(self):
        self.assertGreaterEqual(
            next_backoff(0, base_ms=1, jitter=1, random_fn=lambda: 0), 250
        )

    def test_jitter_stays_within_spread(self):
        low = next_backoff(3, jitter=0.2, random_fn=lambda: 0)
        high = next_backoff(3, jitter=0.2, random_fn=lambda: 1)
        self.assertLess(low, high)


class RedactTest(unittest.TestCase):
    def test_cookie_values_are_removed(self):
        text = "Cookie: c_user=12345; xs=abcdef; fr=xyz"
        out = redact(text)
        self.assertNotIn("abcdef", out)
        self.assertNotIn("12345", out)
        self.assertIn("c_user=[REDACTED]", out)

    def test_json_credentials_are_removed(self):
        out = redact('{"password": "hunter2", "appstate": "big"}')
        self.assertNotIn("hunter2", out)
        self.assertIn("[REDACTED]", out)

    def test_generic_assignments_are_removed(self):
        out = redact("token=abc123 session=def456")
        self.assertNotIn("abc123", out)
        self.assertNotIn("def456", out)


class SafeErrorTest(unittest.TestCase):
    def test_never_includes_raw_payload_fields(self):
        class Boom(Exception):
            def __init__(self):
                super().__init__("failed c_user=1 cookie")
                self.response = {"cookies": "secret"}
                self.code = 42

        safe = safe_error(Boom())
        self.assertEqual(safe["name"], "Boom")
        self.assertEqual(safe["code"], 42)
        self.assertNotIn("c_user=1", safe["message"])
        self.assertNotIn("response", safe)

    def test_handles_none(self):
        self.assertEqual(safe_error(None), {"message": "None"})


if __name__ == "__main__":
    unittest.main()
