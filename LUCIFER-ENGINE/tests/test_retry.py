from __future__ import annotations

import asyncio
import unittest

from lucifer_engine.retry import is_transient_read_error, retry_read


class Error(Exception):
    def __init__(self, status_code=None, code="", message=""):
        super().__init__(message or code)
        self.status_code = status_code
        self.code = code


class TransientClassificationTest(unittest.TestCase):
    def test_5xx_429_408_are_transient(self):
        for status in (500, 502, 503, 429, 408, 425):
            self.assertTrue(is_transient_read_error(Error(status_code=status)), status)

    def test_4xx_client_errors_are_not_transient(self):
        for status in (400, 401, 403, 404):
            self.assertFalse(is_transient_read_error(Error(status_code=status)), status)

    def test_network_codes_are_transient(self):
        for code in ("ETIMEDOUT", "ECONNRESET", "ECONNREFUSED", "EAI_AGAIN", "ENOTFOUND"):
            self.assertTrue(is_transient_read_error(Error(code=code)), code)

    def test_timeout_message_is_transient(self):
        self.assertTrue(is_transient_read_error(Error(message="read timeout")))

    def test_unknown_error_is_not_transient(self):
        self.assertFalse(is_transient_read_error(Error(message="permission denied")))


async def _no_sleep(_seconds):
    return None


class RetryReadTest(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_returns_first_success(self):
        calls = []

        async def op():
            calls.append(1)
            return "ok"

        self.assertEqual(self.run_async(retry_read(op, sleep=_no_sleep)), "ok")
        self.assertEqual(len(calls), 1)

    def test_retries_transient_then_succeeds(self):
        attempts = []

        async def op():
            attempts.append(1)
            if len(attempts) < 3:
                raise Error(status_code=503)
            return "done"

        self.assertEqual(
            self.run_async(retry_read(op, sleep=_no_sleep)), "done"
        )
        self.assertEqual(len(attempts), 3)

    def test_gives_up_after_retries(self):
        async def op():
            raise Error(status_code=500)

        with self.assertRaises(Error):
            self.run_async(retry_read(op, retries=2, sleep=_no_sleep))

    def test_does_not_retry_non_transient(self):
        attempts = []

        async def op():
            attempts.append(1)
            raise Error(status_code=403)

        with self.assertRaises(Error):
            self.run_async(retry_read(op, sleep=_no_sleep))
        self.assertEqual(len(attempts), 1)

    def test_on_retry_receives_attempt_and_delay(self):
        events = []

        async def op():
            raise Error(status_code=500)

        async def run():
            with self.assertRaises(Error):
                await retry_read(
                    op,
                    retries=1,
                    base_delay_ms=100,
                    on_retry=events.append,
                    sleep=_no_sleep,
                )

        self.run_async(run())
        self.assertEqual(events[0]["attempt"], 1)
        self.assertGreaterEqual(events[0]["delay_ms"], 100)


if __name__ == "__main__":
    unittest.main()
