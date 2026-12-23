from __future__ import annotations

import asyncio
import unittest

from lucifer_engine.broadcast import send_broadcast


class FakeBot:
    def __init__(self, fail=()):
        self.fail = set(fail)
        self.calls = []

    async def send_text(self, target, text, **kwargs):
        self.calls.append(target)
        if target in self.fail:
            raise RuntimeError(f"send failed for {target}")
        return {"messageId": f"mid-{target}"}


def run(coro):
    return asyncio.run(coro)


class SendBroadcastTest(unittest.TestCase):
    def test_all_succeed(self):
        bot = FakeBot()
        slept = []

        async def sleep(seconds):
            slept.append(seconds)

        result = run(
            send_broadcast(bot, "hi", [1, 2, 3], delay_ms=0, sleep=sleep)
        )
        self.assertEqual(result["total"], 3)
        self.assertEqual(
            result["sent"],
            [
                {"target": 1, "message_id": "mid-1"},
                {"target": 2, "message_id": "mid-2"},
                {"target": 3, "message_id": "mid-3"},
            ],
        )
        self.assertEqual(result["failed"], [])
        self.assertEqual(slept, [])

    def test_one_failure_does_not_stop_others(self):
        bot = FakeBot(fail={2})

        async def sleep(_seconds):
            return None

        result = run(
            send_broadcast(bot, "hi", [1, 2, 3], delay_ms=0, sleep=sleep)
        )
        self.assertEqual([entry["target"] for entry in result["sent"]], [1, 3])
        self.assertEqual(len(result["failed"]), 1)
        self.assertEqual(result["failed"][0]["target"], 2)
        self.assertIn("send failed", result["failed"][0]["error"])

    def test_delay_between_batches_sequential(self):
        bot = FakeBot()
        slept = []

        async def sleep(seconds):
            slept.append(seconds)

        run(send_broadcast(bot, "hi", [1, 2, 3], delay_ms=1000, sleep=sleep))
        self.assertEqual(slept, [1.0, 1.0])

    def test_parallel_sends_in_batches(self):
        bot = FakeBot()
        slept = []

        async def sleep(seconds):
            slept.append(seconds)

        run(
            send_broadcast(
                bot, "hi", [1, 2, 3], delay_ms=1000, parallel=2, sleep=sleep
            )
        )
        self.assertEqual(slept, [1.0])  # two batches: [1,2] then [3]

    def test_empty_targets(self):
        bot = FakeBot()

        async def sleep(_seconds):
            return None

        result = run(send_broadcast(bot, "hi", [], sleep=sleep))
        self.assertEqual(result, {"sent": [], "failed": [], "total": 0})

    def test_duplicate_targets_sent_once(self):
        bot = FakeBot()

        async def sleep(_seconds):
            return None

        result = run(send_broadcast(bot, "hi", [1, 1, 2], delay_ms=0, sleep=sleep))
        self.assertEqual(result["total"], 2)
        self.assertEqual(bot.calls, [1, 2])

    def test_on_each_called_per_target(self):
        bot = FakeBot(fail={2})
        seen = []

        async def sleep(_seconds):
            return None

        run(
            send_broadcast(
                bot,
                "hi",
                [1, 2, 3],
                delay_ms=0,
                on_each=seen.append,
                sleep=sleep,
            )
        )
        self.assertEqual(len(seen), 3)
        self.assertEqual([entry["ok"] for entry in seen], [True, False, True])


if __name__ == "__main__":
    unittest.main()
