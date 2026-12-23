from __future__ import annotations

import asyncio
import unittest

from lucifer_engine.auto_engine import (
    EngineManager,
    format_delay,
    parse_engine_args,
)
from tests.support import Clock, temp_dir

TID = "2323641345149027"


class ParseEngineArgsTest(unittest.TestCase):
    def test_empty_is_status(self):
        self.assertEqual(parse_engine_args("")["action"], "status")

    def test_off(self):
        self.assertEqual(parse_engine_args("off")["action"], "off")
        self.assertEqual(parse_engine_args("تعطيل")["action"], "off")

    def test_fixed_interval(self):
        parsed = parse_engine_args("on -t 60s -m hi!")
        self.assertEqual(parsed["action"], "on")
        self.assertEqual(parsed["config"]["mode"], "fixed")
        self.assertEqual(parsed["config"]["fixedMs"], 60_000)
        self.assertEqual(parsed["message"], "hi!")

    def test_random_range(self):
        parsed = parse_engine_args("on -t r 45s-2m -m hi! -f bye")
        self.assertEqual(parsed["config"]["mode"], "random")
        self.assertEqual(parsed["config"]["minMs"], 45_000)
        self.assertEqual(parsed["config"]["maxMs"], 120_000)
        self.assertEqual(parsed["config"]["finale"], "bye")

    def test_random_default_range(self):
        parsed = parse_engine_args("on -t r -m hi!")
        self.assertEqual(parsed["config"]["minMs"], 20_000)
        self.assertEqual(parsed["config"]["maxMs"], 9 * 60 * 1000)

    def test_t_shorthand(self):
        parsed = parse_engine_args("t 30s -m hello")
        self.assertEqual(parsed["config"]["fixedMs"], 30_000)
        self.assertEqual(parsed["message"], "hello")

    def test_missing_message_error(self):
        parsed = parse_engine_args("on -t 60s")
        self.assertIn("Missing -m", parsed["error"])

    def test_missing_time_error(self):
        parsed = parse_engine_args("on -m hi")
        self.assertIn("Missing -t", parsed["error"])

    def test_too_short_interval_error(self):
        parsed = parse_engine_args("on -t 2s -m hi")
        self.assertIn("at least 5s", parsed["error"])

    def test_bad_range_error(self):
        parsed = parse_engine_args("on -t r 3m-1m -m hi")
        self.assertIn("error", parsed)

    def test_multiline_message_kept(self):
        parsed = parse_engine_args("on -t 60s -m line1\nline2")
        self.assertEqual(parsed["message"], "line1\nline2")


class FormatDelayTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(format_delay(500), "500ms")
        self.assertEqual(format_delay(45_000), "45s")
        self.assertEqual(format_delay(90_000), "1m 30s")
        self.assertEqual(format_delay(3_600_000), "1h")


class EngineLifecycleTest(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_start_sends_first_message_then_pauses_at_cap(self):
        sent = []

        async def send_fn(tid, text):
            sent.append((tid, text))
            return {"messageId": "x"}

        async def run():
            with temp_dir() as tmp:
                manager = EngineManager(
                    tmp / "engine-state.json",
                    send_fn=send_fn,
                    now_fn=Clock(),
                    silence_ms=60_000,
                )
                await manager.start(TID, "hello", {"mode": "fixed", "fixedMs": 60_000})
                self.assertEqual(sent, [(TID, "hello")])
                state = manager.state(TID)
                self.assertTrue(state["paused"])  # cap = 1 consecutive
                self.assertTrue(manager.stop(TID))

        self.run_async(run())

    def test_human_activity_resumes_paused_engine(self):
        async def send_fn(tid, text):
            return {"messageId": "x"}

        async def run():
            with temp_dir() as tmp:
                manager = EngineManager(
                    tmp / "engine-state.json",
                    send_fn=send_fn,
                    now_fn=Clock(),
                    silence_ms=60_000,
                )
                await manager.start(TID, "hello", {"mode": "fixed", "fixedMs": 60_000})
                self.assertTrue(manager.state(TID)["paused"])
                manager.note_human_activity(TID)
                state = manager.state(TID)
                self.assertFalse(state["paused"])
                self.assertEqual(state["consecutive"], 0)
                manager.stop(TID)

        self.run_async(run())

    def test_custom_consecutive_limit_pauses_after_configured_sends(self):
        sent = []

        async def send_fn(tid, text):
            sent.append((tid, text))
            return {"messageId": "x"}

        async def run():
            with temp_dir() as tmp:
                manager = EngineManager(
                    tmp / "engine-state.json",
                    send_fn=send_fn,
                    now_fn=Clock(),
                    silence_ms=60_000,
                )
                await manager.start(
                    TID,
                    "hello",
                    {
                        "mode": "fixed",
                        "fixedMs": 60_000,
                        "consecutiveLimit": 3,
                    },
                )
                state = manager.state(TID)
                self.assertFalse(state["paused"])
                await manager._tick(TID, state["generation"])
                state = manager.state(TID)
                self.assertFalse(state["paused"])
                await manager._tick(TID, state["generation"])
                state = manager.state(TID)
                self.assertTrue(state["paused"])
                self.assertEqual(state["consecutive"], 3)
                self.assertEqual(len(sent), 3)
                manager.stop(TID)

        self.run_async(run())

    def test_finale_sends_reports_and_leaves_group(self):
        sent = []
        reported = []
        left = []

        async def send_fn(tid, text):
            sent.append((tid, text))
            if tid == "admin-1":
                reported.append(text)
            return {"messageId": "x"}

        async def leave_fn(tid):
            left.append(tid)

        async def info_fn(tid):
            return {"is_group": True, "name": "My Group"}

        async def run():
            with temp_dir() as tmp:
                manager = EngineManager(
                    tmp / "engine-state.json",
                    send_fn=send_fn,
                    leave_fn=leave_fn,
                    thread_info_fn=info_fn,
                    admin_targets=["admin-1"],
                    now_fn=Clock(),
                    silence_ms=100,
                    finale_leave_delay_ms=0,
                )
                await manager.start(
                    TID,
                    "hello",
                    {"mode": "fixed", "fixedMs": 60_000, "finale": "bye!"},
                )
                await asyncio.sleep(0.5)
                self.assertIn((TID, "bye!"), sent)
                self.assertTrue(any("finale sent" in text for text in reported))
                self.assertEqual(left, [TID])
                self.assertIsNone(manager.state(TID))

        self.run_async(run())

    def test_suppressed_finale_does_not_leave(self):
        left = []

        async def send_fn(tid, text):
            return {"suppressed": True}

        async def leave_fn(tid):
            left.append(tid)

        async def run():
            with temp_dir() as tmp:
                manager = EngineManager(
                    tmp / "engine-state.json",
                    send_fn=send_fn,
                    leave_fn=leave_fn,
                    now_fn=Clock(),
                    silence_ms=100,
                    finale_retry_ms=50,
                )
                await manager.start(
                    TID, "hello", {"mode": "fixed", "fixedMs": 60_000, "finale": "bye!"}
                )
                await asyncio.sleep(0.35)
                self.assertEqual(left, [])
                self.assertIsNotNone(manager.state(TID))
                manager.stop(TID)

        self.run_async(run())

    def test_configured_group_leaves_if_finale_send_fails(self):
        left = []

        async def send_fn(tid, text):
            if text == "😂":
                raise RuntimeError("send failed")
            return {"messageId": "x"}

        async def leave_fn(tid):
            left.append(tid)

        async def run():
            with temp_dir() as tmp:
                manager = EngineManager(
                    tmp / "engine-state.json",
                    send_fn=send_fn,
                    leave_fn=leave_fn,
                    now_fn=Clock(),
                    silence_ms=30,
                    finale_leave_delay_ms=0,
                )
                await manager.start(
                    TID,
                    "hello",
                    {
                        "mode": "fixed",
                        "fixedMs": 60_000,
                        "consecutiveLimit": 3,
                        "isGroup": True,
                        "leaveOnFinaleFailure": True,
                    },
                )
                manager._pause(TID)
                await asyncio.sleep(0.1)
                self.assertEqual(left, [TID])

        self.run_async(run())

    def test_persist_and_restore(self):
        async def send_fn(tid, text):
            return {"messageId": "x"}

        async def run():
            with temp_dir() as tmp:
                path = tmp / "engine-state.json"
                clock = Clock()
                first = EngineManager(
                    path, send_fn=send_fn, now_fn=clock, silence_ms=60_000
                )
                await first.start(
                    TID,
                    "hello",
                    {
                        "mode": "fixed",
                        "fixedMs": 60_000,
                        "consecutiveLimit": 3,
                    },
                )
                first.stop_all()

                second = EngineManager(
                    path, send_fn=send_fn, now_fn=clock, silence_ms=60_000
                )
                restored = await second.restore()
                self.assertEqual(restored, 1)
                state = second.state(TID)
                self.assertIsNotNone(state)
                self.assertEqual(state["message"], "hello")
                self.assertEqual(state["consecutiveLimit"], 3)
                second.stop(TID)

        self.run_async(run())


if __name__ == "__main__":
    unittest.main()
