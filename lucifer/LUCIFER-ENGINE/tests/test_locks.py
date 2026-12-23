from __future__ import annotations

import asyncio
import unittest

from lucifer_engine.locks import GroupLocks
from tests.support import Clock


class FakeThread:
    def __init__(self, name="Group", participants=(), nicknames=None, is_group=True):
        self.name = name
        self.participants = list(participants)
        self.nicknames = dict(nicknames or {})
        self.is_group = is_group
        self.title_calls = []
        self.nick_calls = []

    async def info(self, tid):
        return {
            "name": self.name,
            "is_group": self.is_group,
            "participants": list(self.participants),
            "nicknames": dict(self.nicknames),
        }

    async def set_title(self, tid, name):
        self.title_calls.append((tid, name))
        self.name = name

    async def change_nickname(self, tid, uid, nickname):
        self.nick_calls.append((tid, uid, nickname))
        self.nicknames[uid] = nickname


def make(thread: FakeThread, **kwargs):
    return GroupLocks(
        thread_info_fn=thread.info,
        set_title_fn=thread.set_title,
        change_nickname_fn=thread.change_nickname,
        bot_id_fn=lambda: "999",
        now_fn=Clock(),
        sleep=asyncio.sleep,
        nm_poll_seconds=3600,
        dm_poll_seconds=3600,
        **kwargs,
    )


class NameLockTest(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_nm_restores_changed_name_on_check(self):
        thread = FakeThread(name="Renamed", participants=["999", "42"])

        async def run():
            locks = make(thread)
            await locks.start_nm("1001", "Original")
            thread.name = "Renamed"
            await locks.check_nm("1001")
            self.assertEqual(thread.title_calls, [("1001", "Original")])
            self.assertTrue(locks.stop_nm("1001"))
            self.assertIsNone(locks.nm_state("1001"))

        self.run_async(run())

    def test_nm_check_noop_when_name_matches(self):
        thread = FakeThread(name="Original", participants=["999"])

        async def run():
            locks = make(thread)
            await locks.start_nm("1001", "Original")
            await locks.check_nm("1001")
            self.assertEqual(thread.title_calls, [])
            locks.stop_nm("1001")

        self.run_async(run())


class NicknamesCyclerTest(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_change_one_skips_bot_and_already_correct(self):
        thread = FakeThread(
            participants=["999", "42", "43"],
            nicknames={"999": "x", "42": "Boss", "43": "Old"},
        )

        async def run():
            locks = make(thread, random_fn=lambda: 0)
            await locks.start_nicknames("1001", "Boss", 30_000)
            # 42 already Boss, 999 is the bot -> only 43 eligible
            self.assertEqual(thread.nick_calls, [("1001", "43", "Boss")])
            locks.stop_nicknames("1001")

        self.run_async(run())

    def test_interval_is_clamped_to_minimum(self):
        thread = FakeThread(participants=["42"], nicknames={})

        async def run():
            locks = make(thread)
            state = await locks.start_nicknames("1001", "Boss", 1000)
            self.assertEqual(state["interval_ms"], 30_000)
            locks.stop_nicknames("1001")

        self.run_async(run())


class DmNickLockTest(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_lock_apply_and_stop_restores_originals(self):
        thread = FakeThread(
            participants=["999", "42"],
            nicknames={"999": "", "42": "Buddy"},
            is_group=False,
        )

        async def run():
            locks = make(thread)
            result = await locks.start_dm_nick_lock("2001")
            self.assertEqual(result["nickname"], "Buddy")
            self.assertEqual(thread.nicknames, {"999": "Buddy", "42": "Buddy"})
            self.assertTrue(locks.dm_nick_state("2001")["enabled"])
            thread.nicknames["555"] = "unused"
            self.assertTrue(await locks.stop_dm_nick_lock("2001"))
            self.assertEqual(thread.nicknames["42"], "Buddy")  # original kept
            self.assertEqual(thread.nicknames["999"], "")

        self.run_async(run())

    def test_lock_requires_a_nickname_when_unreadable(self):
        thread = FakeThread(participants=["999", "42"], nicknames={}, is_group=False)

        async def run():
            locks = make(thread)
            with self.assertRaises(ValueError):
                await locks.start_dm_nick_lock("2001")

        self.run_async(run())

    def test_lock_rejected_for_groups(self):
        thread = FakeThread(participants=["999", "42"], nicknames={"42": "Buddy"}, is_group=True)

        async def run():
            locks = make(thread)
            with self.assertRaises(ValueError):
                await locks.start_dm_nick_lock("2001", "Buddy")

        self.run_async(run())

    def test_poll_restores_tampered_nickname(self):
        thread = FakeThread(
            participants=["999", "42"], nicknames={"42": "Buddy"}, is_group=False
        )

        async def run():
            locks = make(thread)
            await locks.start_dm_nick_lock("2001", "Locked")
            thread.nick_calls.clear()
            thread.nicknames["42"] = "Tampered"
            await locks.check_dm_nick_lock("2001")
            self.assertIn(("2001", "42", "Locked"), thread.nick_calls)
            await locks.stop_dm_nick_lock("2001")

        self.run_async(run())


if __name__ == "__main__":
    unittest.main()
