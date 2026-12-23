from __future__ import annotations

import unittest

from lucifer_engine.crash_fingerprints import clear_all, get_report, record_crash
from tests.support import temp_dir


def crash(message):
    try:
        raise RuntimeError(message)
    except RuntimeError as error:
        return error


class CrashFingerprintsTest(unittest.TestCase):
    def test_first_crash_is_recorded(self):
        with temp_dir() as tmp:
            store = tmp / "crashes.json"
            entry = record_crash(crash("boom"), store_path=store)
            self.assertEqual(entry["count"], 1)
            self.assertEqual(entry["errorType"], "RuntimeError")
            self.assertTrue(store.exists())

    def test_same_signature_increments_count(self):
        with temp_dir() as tmp:
            store = tmp / "crashes.json"
            record_crash(crash("boom"), store_path=store)
            entry = record_crash(crash("boom"), store_path=store)
            self.assertEqual(entry["count"], 2)

    def test_different_messages_are_different_signatures(self):
        with temp_dir() as tmp:
            store = tmp / "crashes.json"
            record_crash(crash("boom"), store_path=store)
            record_crash(crash("bang"), store_path=store)
            self.assertEqual(get_report(store)["summary"]["uniqueSignatures"], 2)

    def test_report_totals(self):
        with temp_dir() as tmp:
            store = tmp / "crashes.json"
            record_crash(crash("boom"), store_path=store)
            record_crash(crash("boom"), store_path=store)
            record_crash(crash("bang"), store_path=store)
            summary = get_report(store)["summary"]
            self.assertEqual(summary["totalCrashes"], 3)
            self.assertEqual(summary["repeatedPatterns"], 1)

    def test_store_caps_signatures(self):
        with temp_dir() as tmp:
            store = tmp / "crashes.json"
            for i in range(70):
                record_crash(crash(f"unique-{i}"), store_path=store)
            self.assertEqual(len(get_report(store)["signatures"]), 60)

    def test_clear_all_empties_store(self):
        with temp_dir() as tmp:
            store = tmp / "crashes.json"
            record_crash(crash("boom"), store_path=store)
            clear_all(store)
            self.assertEqual(get_report(store)["summary"]["totalCrashes"], 0)

    def test_string_errors_are_accepted(self):
        with temp_dir() as tmp:
            entry = record_crash("something broke", store_path=tmp / "c.json")
            self.assertEqual(entry["errorType"], "ProcessEvent")

    def test_top_frame_is_normalized_to_a_basename(self):
        with temp_dir() as tmp:
            def inner():
                raise RuntimeError("deep")

            try:
                inner()
            except RuntimeError as error:
                entry = record_crash(error, store_path=tmp / "c.json")
            self.assertNotIn("\\", entry["topFrame"])
            self.assertNotIn("/", entry["topFrame"].split(":")[0])
            self.assertIn("test_crash_fingerprints.py", entry["topFrame"])


if __name__ == "__main__":
    unittest.main()
