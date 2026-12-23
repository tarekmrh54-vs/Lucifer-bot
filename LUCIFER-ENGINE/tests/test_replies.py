from __future__ import annotations

import unittest

from lucifer_engine.replies import ReplyRegistry
from tests.support import Clock


class ReplyRegistryTest(unittest.TestCase):
    def make(self, **kwargs):
        clock = Clock()
        return ReplyRegistry(now_fn=clock, clock_ms_fn=lambda: int(clock() * 1000), **kwargs), clock

    def test_exact_match_consumes(self):
        registry, _ = self.make()
        registry.register("m1", author="42", thread_id="7", kind="flags", data={"x": 1})
        session = registry.dispatch("m1", "42", "7")
        self.assertIsNotNone(session)
        self.assertEqual(session["kind"], "flags")
        self.assertEqual(session["data"], {"x": 1})
        self.assertIsNone(registry.dispatch("m1", "42", "7"))

    def test_wrong_author_does_not_match(self):
        registry, _ = self.make()
        registry.register("m1", author="42", thread_id="7", kind="flags")
        self.assertIsNone(registry.dispatch("m1", "99", "7"))
        self.assertIsNotNone(registry.dispatch("m1", "42", "7"))

    def test_wrong_thread_does_not_match(self):
        registry, _ = self.make()
        registry.register("m1", author="42", thread_id="7", kind="flags")
        self.assertIsNone(registry.dispatch("m1", "42", "8"))

    def test_single_fresh_fallback(self):
        registry, clock = self.make()
        registry.register("m1", author="42", thread_id="7", kind="flags")
        clock.advance(10)
        session = registry.dispatch("other-id", "42", "7")
        self.assertIsNotNone(session)
        self.assertEqual(session["kind"], "flags")

    def test_no_fallback_with_two_candidates(self):
        registry, _ = self.make()
        registry.register("m1", author="42", thread_id="7", kind="flags")
        registry.register("m2", author="42", thread_id="7", kind="truth")
        self.assertIsNone(registry.dispatch("other-id", "42", "7"))

    def test_expired_sessions_are_dropped(self):
        registry, clock = self.make(ttl_ms=60_000)
        registry.register("m1", author="42", thread_id="7", kind="flags")
        clock.advance(61)
        self.assertIsNone(registry.dispatch("m1", "42", "7"))

    def test_cap_evicts_oldest(self):
        registry, clock = self.make(max_entries=2)
        registry.register("m1", author="42", thread_id="7", kind="a")
        clock.advance(1)
        registry.register("m2", author="42", thread_id="7", kind="b")
        clock.advance(1)
        registry.register("m3", author="42", thread_id="7", kind="c")
        self.assertIsNone(registry.dispatch("m1", "42", "7"))


if __name__ == "__main__":
    unittest.main()
