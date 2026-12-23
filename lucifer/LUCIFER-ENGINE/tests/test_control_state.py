from __future__ import annotations

import asyncio
import unittest

from lucifer_engine.control_state import ControlState
from tests.support import Clock, temp_dir

TID = "2323641345149027"


class FakeThread:
    def __init__(self, participants, nicknames):
        self.participants = participants
        self.nicknames = dict(nicknames)
        self.changes = []

    async def info(self, tid):
        return {"participants": list(self.participants), "nicknames": dict(self.nicknames)}

    async def change(self, tid, uid, nickname):
        self.changes.append((uid, nickname))
        self.nicknames[uid] = nickname


def make(tmp, thread: FakeThread, **kwargs):
    return ControlState(
        tmp / "cp-control-state.json",
        thread_info_fn=thread.info,
        change_nickname_fn=thread.change,
        bot_id_fn=lambda: "999",
        now_fn=Clock(),
        sleep=asyncio.sleep,
        nick_lock_bot_seconds=3600,
        nick_lock_all_seconds=3600,
        protection_seconds=3600,
        **kwargs,
    )


class ControlStateTest(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_name_lock_roundtrip(self):
        with temp_dir() as tmp:
            thread = FakeThread([], {})
            state = make(tmp, thread)
            state.set_name_lock(TID, "My Group")
            self.assertEqual(state.get_name_lock(TID), "My Group")
            reloaded = make(tmp, thread)
            self.assertEqual(reloaded.get_name_lock(TID), "My Group")
            self.assertTrue(reloaded.stop_name_lock(TID))
            self.assertIsNone(reloaded.get_name_lock(TID))

    def test_bot_scope_only_writes_when_different(self):
        thread = FakeThread(["999", "42"], {"999": "OldNick", "42": "x"})

        async def run():
            with temp_dir() as tmp:
                state = make(tmp, thread)
                await state.set_nickname_lock(TID, "bot", "Boss")
                self.assertEqual(thread.changes, [("999", "Boss")])
                thread.changes.clear()
                await state.enforce_nickname_lock(TID)
                self.assertEqual(thread.changes, [])
                state.stop_nickname_lock(TID)

        self.run_async(run())

    def test_all_scope_template_rendering(self):
        thread = FakeThread(["42", "43"], {"42": "a", "43": "b"})

        async def fake_user(uid):
            return {"name": f"User{uid}"}

        async def run():
            with temp_dir() as tmp:
                state = make(tmp, thread, user_info_fn=fake_user)
                await state.set_nickname_lock(TID, "all", "{name}#{index}:{id}")
                self.assertEqual(
                    thread.changes,
                    [("42", "User42#1:42"), ("43", "User43#2:43")],
                )
                state.stop_nickname_lock(TID)

        self.run_async(run())

    def test_protection_snapshots_and_restores(self):
        thread = FakeThread(["42", "43"], {"42": "Ann", "43": "Bob"})

        async def run():
            with temp_dir() as tmp:
                state = make(tmp, thread)
                count = await state.set_nickname_protection(TID)
                self.assertEqual(count, 2)
                thread.nicknames["42"] = "Hacked"
                thread.changes.clear()
                await state.enforce_protection(TID)
                self.assertEqual(thread.changes, [("42", "Ann")])
                self.assertTrue(state.get_status(TID)["nicknameProtection"])
                self.assertTrue(state.stop_nickname_protection(TID))
                self.assertFalse(state.get_status(TID)["nicknameProtection"])

        self.run_async(run())

    def test_status_reports_locks(self):
        thread = FakeThread(["42"], {})

        async def run():
            with temp_dir() as tmp:
                state = make(tmp, thread)
                await state.set_nickname_lock(TID, "bot", "Boss")
                status = state.get_status(TID)
                self.assertEqual(status["nicknameLock"]["scope"], "bot")
                self.assertEqual(status["nicknameLock"]["nickname"], "Boss")
                state.stop_nickname_lock(TID)

        self.run_async(run())

    def test_invalid_scope_rejected(self):
        thread = FakeThread([], {})

        async def run():
            with temp_dir() as tmp:
                state = make(tmp, thread)
                with self.assertRaises(ValueError):
                    await state.set_nickname_lock(TID, "everyone", "x")

        self.run_async(run())


if __name__ == "__main__":
    unittest.main()
