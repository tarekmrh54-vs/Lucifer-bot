from __future__ import annotations

import asyncio
import unittest

from lucifer_engine.addlock import (
    AddLockManager,
    AddLockStore,
    extract_leave_events,
    extract_uid,
    is_already_member_text,
    is_group_full_text,
    normalize_uid,
    resolve_facebook_uid,
    unique_ids,
)
from lucifer_engine.fast_add import AddTimeoutError
from tests.support import Clock, temp_dir

TID = "2323641345149027"
UID1 = "61500000000001"
UID2 = "61500000000002"
UID3 = "61500000000003"


class UidHelpersTest(unittest.TestCase):
    def test_extract_uid(self):
        self.assertEqual(extract_uid(UID1), UID1)
        self.assertEqual(
            extract_uid("https://www.facebook.com/profile.php?id=61500000000001"),
            UID1,
        )
        self.assertEqual(extract_uid("https://facebook.com/60512345678901"), "60512345678901")
        self.assertEqual(extract_uid("x?y=1&id=61500000000002&z=2"), UID2)
        self.assertIsNone(extract_uid("https://facebook.com/john.doe"))
        self.assertIsNone(extract_uid("not a link"))

    def test_normalize_and_unique(self):
        self.assertEqual(normalize_uid('  "61500000000001", '), UID1)
        self.assertEqual(unique_ids([UID1, UID1, "", UID2]), [UID1, UID2])
        self.assertEqual(unique_ids([{"key": "x", "id": UID1}]), [UID1])

    def test_resolve_username_via_html(self):
        async def fake_get(url):
            self.assertIn("john.doe", url)
            return '{"userID":"61500000000001"}'

        result = asyncio.run(
            resolve_facebook_uid("https://www.facebook.com/john.doe", get_html=fake_get)
        )
        self.assertEqual(result, UID1)

    def test_resolve_bare_username(self):
        async def fake_get(url):
            return '{"entity_id":"61500000000002"}'

        result = asyncio.run(resolve_facebook_uid("@john.doe", get_html=fake_get))
        self.assertEqual(result, UID2)

    def test_resolve_reserved_segments_fail(self):
        async def fake_get(url):  # pragma: no cover - must not be called
            raise AssertionError("should not fetch")

        self.assertIsNone(
            asyncio.run(
                resolve_facebook_uid("https://www.facebook.com/groups/123", get_html=fake_get)
            )
        )


class ErrorTextTest(unittest.TestCase):
    def test_already_member(self):
        self.assertTrue(is_already_member_text("user is already a member"))
        self.assertTrue(is_already_member_text("already in this group"))
        self.assertFalse(is_already_member_text("permission denied"))

    def test_group_full(self):
        self.assertTrue(is_group_full_text("group is full"))
        self.assertTrue(is_group_full_text("maximum number of members reached"))
        self.assertTrue(is_group_full_text("المجموعة ممتلئة"))
        self.assertFalse(is_group_full_text("rate limit exceeded"))


class StoreTest(unittest.TestCase):
    def test_roundtrip(self):
        with temp_dir() as tmp:
            store = AddLockStore(tmp / "addlock.json")
            store.save({TID: {"enabled": True, "accounts": [UID1]}})
            self.assertEqual(store.load()[TID]["accounts"], [UID1])

    def test_missing_returns_empty(self):
        with temp_dir() as tmp:
            self.assertEqual(AddLockStore(tmp / "nope.json").load(), {})

    def test_corrupt_main_falls_back_to_bak(self):
        with temp_dir() as tmp:
            path = tmp / "addlock.json"
            store = AddLockStore(path)
            store.save({TID: {"enabled": True, "accounts": [UID1]}})
            store.save({TID: {"enabled": True, "accounts": [UID1, UID2]}})
            path.write_text("garbage{", encoding="utf-8")
            loaded = store.load()
            self.assertEqual(loaded[TID]["accounts"], [UID1])


def make_manager(tmp, add_fn=None, membership_fn=None, clock=None):
    clock = clock or Clock()
    store = AddLockStore(tmp / "addlock.json")
    manager = AddLockManager(
        store,
        add_fn=add_fn,
        membership_fn=membership_fn,
        bot_id="999",
        now_fn=clock,
        sleep=lambda _s: asyncio.sleep(0),
    )
    return manager, store, clock


class ManagerTest(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_configure_and_status(self):
        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp)
            manager.configure(TID, [UID1, UID1, UID2])
            group = manager.status(TID)
            self.assertEqual(group["accounts"], [UID1, UID2])
            self.assertTrue(group["enabled"])
            manager.configure(TID, [UID3])
            self.assertEqual(manager.status(TID)["accounts"], [UID1, UID2, UID3])
            self.assertIn(TID, manager.list_groups())

    def test_set_enabled_and_clear(self):
        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp)
            manager.configure(TID, [UID1])
            manager.set_enabled(TID, False)
            self.assertFalse(manager.status(TID)["enabled"])
            manager.clear(TID)
            self.assertIsNone(manager.status(TID))

    def test_successful_attempt_removes_account(self):
        async def add_fn(uid, tid):
            return {"via": "bridge", "ms": 12}

        async def membership(tid, uid):
            return "member"

        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp, add_fn=add_fn, membership_fn=membership)
            manager.configure(TID, [UID1, UID2])
            result = self.run_async(manager.attempt_account(TID, UID1))
            self.assertEqual(result["status"], "success")
            self.assertEqual(manager.status(TID)["accounts"], [UID2])

    def test_already_member_confirmed_is_success_existing(self):
        async def add_fn(uid, tid):
            raise RuntimeError("user is already a member")

        async def membership(tid, uid):
            return "member"

        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp, add_fn=add_fn, membership_fn=membership)
            manager.configure(TID, [UID1])
            result = self.run_async(manager.attempt_account(TID, UID1))
            self.assertEqual(result["status"], "success-existing")
            self.assertEqual(manager.status(TID)["accounts"], [])

    def test_already_member_unconfirmed_fails_after_limit(self):
        async def add_fn(uid, tid):
            raise RuntimeError("user is already a member")

        async def membership(tid, uid):
            return "unknown"

        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp, add_fn=add_fn, membership_fn=membership)
            manager.configure(TID, [UID1])
            result = self.run_async(manager.attempt_account(TID, UID1))
            self.assertEqual(result["status"], "failed")
            self.assertTrue(result["unconfirmed"])

    def test_timeout_confirmed_absent_fails(self):
        async def add_fn(uid, tid):
            raise AddTimeoutError()

        async def membership(tid, uid):
            return "absent"

        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp, add_fn=add_fn, membership_fn=membership)
            manager.configure(TID, [UID1])
            result = self.run_async(manager.attempt_account(TID, UID1))
            self.assertEqual(result["status"], "failed")

    def test_timeout_unknown_is_uncertain_and_keeps_account(self):
        async def add_fn(uid, tid):
            raise AddTimeoutError()

        async def membership(tid, uid):
            return "unknown"

        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp, add_fn=add_fn, membership_fn=membership)
            manager.configure(TID, [UID1])
            result = self.run_async(manager.attempt_account(TID, UID1))
            self.assertEqual(result["status"], "uncertain")
            self.assertEqual(manager.status(TID)["accounts"], [UID1])

    def test_group_full_status(self):
        async def add_fn(uid, tid):
            raise RuntimeError("group is full, cannot add")

        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp, add_fn=add_fn)
            manager.configure(TID, [UID1])
            result = self.run_async(manager.attempt_account(TID, UID1))
            self.assertEqual(result["status"], "full")

    def test_successful_add_is_not_consumed_until_membership_is_confirmed(self):
        async def add_fn(uid, tid):
            return {"via": "bridge"}

        async def membership(tid, uid):
            return "unknown"

        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp, add_fn=add_fn, membership_fn=membership)
            manager.configure(TID, [UID1])
            result = self.run_async(manager.attempt_account(TID, UID1))
            self.assertEqual(result["status"], "uncertain")
            self.assertEqual(manager.status(TID)["accounts"], [UID1])

    def test_retry_chain_reschedules_after_a_retry_fails(self):
        attempts = []

        async def add_fn(uid, tid):
            attempts.append(uid)
            raise RuntimeError("temporary failure")

        async def no_wait(_seconds):
            return None

        with temp_dir() as tmp:
            store = AddLockStore(tmp / "addlock.json")
            manager = AddLockManager(
                store,
                add_fn=add_fn,
                membership_fn=None,
                bot_id="999",
                sleep=no_wait,
            )
            manager.configure(TID, [UID1])
            manager.queue_leave(TID, 1)

            async def scenario():
                await manager.run_worker(TID)
                first_retry = manager._state(TID).retry_task
                self.assertIsNotNone(first_retry)
                await first_retry
                second_retry = manager._state(TID).retry_task
                self.assertIsNotNone(second_retry)
                self.assertIsNot(second_retry, first_retry)
                self.assertGreaterEqual(len(attempts), 2)

            self.run_async(scenario())

    def test_no_accounts_keeps_compensation_queued(self):
        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp)
            manager.configure(TID, [])
            manager.queue_leave(TID, 1)

            async def scenario():
                await manager.run_worker(TID)
                self.assertEqual(manager.queue_for(TID), 1)
                self.assertIsNotNone(manager._state(TID).retry_task)

            self.run_async(scenario())

    def test_multi_member_event_queues_one_compensation(self):
        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp)
            manager.configure(TID, [UID1])
            event = {
                "type": "log:unsubscribe",
                "threadID": TID,
                "messageID": "multi-1",
                "logMessageData": {"removed_participants": ["111", "222", "333"]},
            }
            self.assertTrue(manager.handle_leave_event(event))
            self.assertEqual(manager.queue_for(TID), 1)

    def test_worker_rotates_failed_account_and_consumes_queue(self):
        attempts = []

        async def add_fn(uid, tid):
            attempts.append(uid)
            if uid == UID1:
                raise RuntimeError("boom")
            return {"via": "bridge", "ms": 1}

        async def membership(tid, uid):
            return "member"

        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp, add_fn=add_fn, membership_fn=membership)
            manager.configure(TID, [UID1, UID2])
            manager.queue_leave(TID, 1)
            self.run_async(manager.run_worker(TID))
            self.assertEqual(attempts, [UID1, UID2])
            self.assertEqual(manager.queue_for(TID), 0)
            # UID1 rotated to the back, UID2 consumed on success.
            self.assertEqual(manager.status(TID)["accounts"], [UID1])

    def test_duplicate_leave_events_are_ignored(self):
        async def add_fn(uid, tid):
            return {"via": "bridge", "ms": 1}

        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp, add_fn=add_fn)
            manager.configure(TID, [UID1])
            event = {
                "type": "log:unsubscribe",
                "threadID": TID,
                "messageID": "mid-1",
                "logMessageData": {"leftParticipantFbId": "111"},
            }

            async def run():
                self.assertTrue(manager.handle_leave_event(event))
                self.assertEqual(manager.queue_for(TID), 1)
                self.assertFalse(manager.handle_leave_event(event))
                self.assertEqual(manager.queue_for(TID), 1)

            self.run_async(run())

    def test_bot_removed_is_never_compensated(self):
        async def add_fn(uid, tid):
            return {"via": "bridge", "ms": 1}

        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp, add_fn=add_fn)
            manager.configure(TID, [UID1])
            event = {
                "type": "log:unsubscribe",
                "threadID": TID,
                "messageID": "mid-9",
                "logMessageData": {"leftParticipantFbId": "999"},  # bot_id
            }
            self.assertFalse(manager.handle_leave_event(event))
            self.assertEqual(manager.queue_for(TID), 0)

    def test_disabled_group_ignores_leaves(self):
        with temp_dir() as tmp:
            manager, _, _ = make_manager(tmp)
            manager.configure(TID, [UID1])
            manager.set_enabled(TID, False)
            event = {
                "type": "log:thread-remove-members",
                "threadID": TID,
                "messageID": "mid-2",
                "logMessageData": {"removedParticipantFbId": "111"},
            }
            self.assertFalse(manager.handle_leave_event(event))

    def test_bridge_raw_table_event_extraction(self):
        event = {
            "type": "raw",
            "data": {
                "from": "lightspeed",
                "type": "LSTable",
                "data": {
                    "LSRemoveParticipantFromThread": [
                        {"ThreadKey": int(TID), "ParticipantId": 111},
                        {"ThreadKey": int(TID), "ParticipantId": 222},
                    ]
                },
            },
        }
        self.assertEqual(extract_leave_events(event), [(TID, ["111", "222"])])


if __name__ == "__main__":
    unittest.main()
