from __future__ import annotations

import asyncio
import unittest

from lucifer_engine.humanize import Humanizer
from tests.support import Clock


def make(**config):
    clock = Clock()
    slept: list[float] = []
    typed: list[bool] = []

    async def sleep(seconds):
        slept.append(seconds)
        clock.advance(seconds)

    async def typing(state):
        typed.append(state)

    guard = Humanizer(
        config or None,
        prefix=".",
        now_fn=clock,
        random_fn=lambda low, high: (low + high) / 2,
    )
    return guard, clock, slept, typed, sleep, typing


class HumanizerTest(unittest.TestCase):
    def test_non_command_passes_immediately(self):
        guard, _, slept, typed, sleep, typing = make()
        result = asyncio.run(guard.process("hello there", 1, typing=typing, sleep=sleep))
        self.assertTrue(result)
        self.assertEqual(slept, [])
        self.assertEqual(typed, [])

    def test_command_is_delayed_with_typing(self):
        guard, _, slept, typed, sleep, typing = make()
        result = asyncio.run(guard.process(".ping", 1, typing=typing, sleep=sleep))
        self.assertTrue(result)
        self.assertEqual(slept, [2.5])
        self.assertEqual(typed, [True, False])

    def test_same_command_in_cooldown_is_dropped(self):
        guard, _, _, _, sleep, typing = make()
        asyncio.run(guard.process(".ping", 1, typing=typing, sleep=sleep))
        result = asyncio.run(guard.process(".ping", 1, typing=typing, sleep=sleep))
        self.assertFalse(result)

    def test_different_command_passes(self):
        guard, _, _, _, sleep, typing = make()
        asyncio.run(guard.process(".ping", 1, typing=typing, sleep=sleep))
        self.assertTrue(
            asyncio.run(guard.process(".server", 1, typing=typing, sleep=sleep))
        )

    def test_per_thread_isolation(self):
        guard, _, _, _, sleep, typing = make()
        asyncio.run(guard.process(".ping", 1, typing=typing, sleep=sleep))
        self.assertTrue(
            asyncio.run(guard.process(".ping", 2, typing=typing, sleep=sleep))
        )

    def test_global_cap_drops_extra_commands(self):
        guard, clock, _, _, sleep, typing = make(maxPerMinute=2)
        self.assertTrue(asyncio.run(guard.process(".a", 1, typing=typing, sleep=sleep)))
        clock.advance(10)
        self.assertTrue(asyncio.run(guard.process(".b", 1, typing=typing, sleep=sleep)))
        clock.advance(10)
        self.assertFalse(asyncio.run(guard.process(".c", 1, typing=typing, sleep=sleep)))

    def test_cooldown_resets_after_idle(self):
        guard, clock, _, _, sleep, typing = make()
        asyncio.run(guard.process(".ping", 1, typing=typing, sleep=sleep))
        clock.advance(20)
        self.assertTrue(
            asyncio.run(guard.process(".ping", 1, typing=typing, sleep=sleep))
        )

    def test_typing_failure_does_not_break_the_command(self):
        guard, _, _, _, sleep, _ = make()

        async def broken_typing(_state):
            raise RuntimeError("no typing here")

        self.assertTrue(
            asyncio.run(guard.process(".ping", 1, typing=broken_typing, sleep=sleep))
        )

    def test_disabled_passes_everything(self):
        guard, _, slept, _, sleep, typing = make(enabled=False)
        self.assertTrue(asyncio.run(guard.process(".ping", 1, typing=typing, sleep=sleep)))
        self.assertEqual(slept, [])

    def test_stats_count_accepted_and_dropped(self):
        guard, _, _, _, sleep, typing = make()
        asyncio.run(guard.process(".ping", 1, typing=typing, sleep=sleep))
        asyncio.run(guard.process(".ping", 1, typing=typing, sleep=sleep))
        stats = guard.stats()
        self.assertEqual(stats["accepted"], 1)
        self.assertEqual(stats["dropped"], 1)


if __name__ == "__main__":
    unittest.main()
