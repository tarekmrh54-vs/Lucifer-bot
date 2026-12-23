from __future__ import annotations

import asyncio
import json
import unittest

from lucifer_engine.fast_add import (
    AddTimeoutError,
    FastAdder,
    build_ls_add_request,
    generate_offline_threading_id,
    has_ls_error,
    parse_ls_resp,
)


class LsHelpersTest(unittest.TestCase):
    def test_build_ls_add_request_shape(self):
        result = build_ls_add_request(
            ["61500000000001", "61500000000002"],
            "2323641345149027",
            request_id=42,
            task_id=7,
            otid="999888777",
        )
        outer = json.loads(result["form"])
        self.assertEqual(outer["app_id"], "772021112871879")
        self.assertEqual(outer["type"], 3)
        self.assertEqual(outer["request_id"], 42)
        payload = json.loads(outer["payload"])
        self.assertEqual(payload["version_id"], "24502707779384158")
        self.assertEqual(payload["epoch_id"], "999888777")
        self.assertEqual(payload["tasks"][0]["label"], "23")
        self.assertEqual(payload["tasks"][0]["task_id"], 7)
        self.assertEqual(payload["tasks"][0]["queue_name"], "2323641345149027")
        task_payload = json.loads(payload["tasks"][0]["payload"])
        self.assertEqual(
            task_payload,
            {
                "thread_key": "2323641345149027",
                "contact_ids": ["61500000000001", "61500000000002"],
                "sync_group": 1,
            },
        )

    def test_generate_offline_threading_id_is_numeric(self):
        value = generate_offline_threading_id(now_ms=1_700_000_000_000)
        self.assertTrue(value.isdigit())
        self.assertGreaterEqual(len(value), 15)

    def test_parse_ls_resp_matches_request_id(self):
        ok = parse_ls_resp(
            json.dumps({"request_id": 42, "payload": json.dumps({"ok": 1})}), 42
        )
        self.assertEqual(ok, {"ok": 1})
        self.assertIsNone(
            parse_ls_resp(json.dumps({"request_id": 41, "payload": "{}"}), 42)
        )
        self.assertIsNone(parse_ls_resp("not json", 42))

    def test_has_ls_error(self):
        self.assertFalse(has_ls_error({"ok": 1}))
        self.assertTrue(has_ls_error({"error_code": 8}))
        self.assertTrue(has_ls_error({"tasks": [{"error_code": 5}]}))
        self.assertFalse(has_ls_error(None))


class FastAdderTest(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_bridge_success_no_fallback(self):
        calls = {"bridge": [], "http": []}

        async def bridge_add(thread_id, uids):
            calls["bridge"].append((thread_id, uids))
            return {"via": "bridge"}

        async def http_add(thread_id, uids):
            calls["http"].append((thread_id, uids))
            return {"via": "http-fallback"}

        adder = FastAdder(bridge_add=bridge_add, http_add=http_add, timeout_ms=500)
        result = self.run_async(adder.add("61500000000001", "2323641345149027"))
        self.assertEqual(result["via"], "bridge")
        self.assertIn("ms", result)
        self.assertEqual(calls["http"], [])

    def test_bridge_failure_falls_back_to_http(self):
        async def bridge_add(thread_id, uids):
            raise RuntimeError("unknown method addUserToGroup")

        async def http_add(thread_id, uids):
            return {"via": "http-fallback"}

        adder = FastAdder(bridge_add=bridge_add, http_add=http_add, timeout_ms=500)
        result = self.run_async(adder.add("61500000000001", "2323641345149027"))
        self.assertEqual(result["via"], "http-fallback")

    def test_no_bridge_goes_straight_to_http(self):
        async def http_add(thread_id, uids):
            return {"via": "http-fallback"}

        adder = FastAdder(http_add=http_add)
        result = self.run_async(adder.add_many(["1", "2"], "99"))
        self.assertEqual(result["via"], "http-fallback")

    def test_bridge_timeout_falls_back_to_http(self):
        async def bridge_add(thread_id, uids):
            await asyncio.sleep(10)
            return {"via": "bridge"}

        async def http_add(thread_id, uids):
            return {"via": "http-fallback"}

        adder = FastAdder(
            bridge_add=bridge_add, http_add=http_add, timeout_ms=20
        )
        result = self.run_async(adder.add("61500000000001", "2323641345149027"))
        self.assertEqual(result["via"], "http-fallback")

    def test_both_fail_raises_original_error(self):
        async def bridge_add(thread_id, uids):
            raise RuntimeError("bridge down")

        async def http_add(thread_id, uids):
            raise RuntimeError("http 500")

        adder = FastAdder(bridge_add=bridge_add, http_add=http_add, timeout_ms=500)
        with self.assertRaises(RuntimeError):
            self.run_async(adder.add("61500000000001", "2323641345149027"))

    def test_both_timeout_raises_add_timeout(self):
        async def slow(thread_id, uids):
            await asyncio.sleep(10)
            return {"via": "x"}

        adder = FastAdder(
            bridge_add=slow, http_add=slow, timeout_ms=20, fallback_timeout_ms=20
        )
        with self.assertRaises(AddTimeoutError) as caught:
            self.run_async(adder.add("61500000000001", "2323641345149027"))
        self.assertTrue(caught.exception.uncertain)

    def test_add_requires_at_least_one_uid(self):
        adder = FastAdder()
        with self.assertRaises(ValueError):
            self.run_async(adder.add_many([], "99"))


if __name__ == "__main__":
    unittest.main()
