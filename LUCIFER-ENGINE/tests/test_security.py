from __future__ import annotations

import json
import os
import stat
import unittest

from lucifer_engine.security import (
    parse_appstate_payload,
    validate_appstate,
    write_appstate,
)
from tests.support import temp_dir


def cookies(**overrides):
    base = [
        {"key": "c_user", "value": "61597560686059"},
        {"key": "xs", "value": "4:abc"},
        {"key": "datr", "value": "d"},
        {"key": "sb", "value": "s"},
        {"key": "fr", "value": "f"},
    ]
    for item in base:
        if item["key"] in overrides:
            item["value"] = overrides[item["key"]]
    return base


class ValidateAppStateTest(unittest.TestCase):
    def test_valid_state_passes(self):
        result = validate_appstate(cookies())
        self.assertTrue(result.ok)
        self.assertIsNone(result.reason)
        self.assertEqual(result.count, 5)

    def test_name_value_shape_is_accepted(self):
        items = [{"name": c["key"], "value": c["value"]} for c in cookies()]
        self.assertTrue(validate_appstate(items).ok)

    def test_non_list_is_rejected(self):
        result = validate_appstate({"c_user": "1"})
        self.assertFalse(result.ok)
        self.assertIn("not a list", result.reason)

    def test_too_few_cookies_is_rejected(self):
        result = validate_appstate(cookies()[:3])
        self.assertFalse(result.ok)
        self.assertIn("only 3 usable cookies", result.reason)

    def test_missing_identity_is_rejected(self):
        items = [c for c in cookies() if c["key"] != "c_user"]
        items.append({"key": "x", "value": "1"})
        result = validate_appstate(items)
        self.assertFalse(result.ok)
        self.assertIn("c_user", result.reason)

    def test_non_numeric_identity_is_rejected(self):
        result = validate_appstate(cookies(c_user="deleted"))
        self.assertFalse(result.ok)

    def test_deleted_xs_is_rejected(self):
        result = validate_appstate(cookies(xs="deleted"))
        self.assertFalse(result.ok)
        self.assertIn("logged out", result.reason)

    def test_parses_json_appstate_and_strips_unrelated_domains(self):
        payload = cookies() + [
            {"key": "tracking", "value": "ignored", "domain": "example.org"}
        ]
        parsed = parse_appstate_payload(json.dumps(payload))
        self.assertEqual(len(parsed), 5)
        self.assertNotIn("tracking", {item["key"] for item in parsed})

    def test_parses_cookie_header(self):
        raw = "; ".join(f'{item["key"]}={item["value"]}' for item in cookies())
        parsed = parse_appstate_payload(raw)
        self.assertEqual(parsed, cookies())

    def test_rejects_invalid_or_logged_out_payload(self):
        with self.assertRaises(ValueError):
            parse_appstate_payload("not a cookie header")
        with self.assertRaisesRegex(ValueError, "xs"):
            parse_appstate_payload(json.dumps(cookies(xs="deleted")))

    def test_rejects_oversized_payload(self):
        with self.assertRaisesRegex(ValueError, "size limit"):
            parse_appstate_payload("x" * (256 * 1024 + 1))


class WriteAppStateTest(unittest.TestCase):
    def test_atomically_writes_normalized_cookies_with_private_permissions(self):
        with temp_dir() as tmp:
            path = tmp / "nested" / "appstate.json"
            write_appstate(path, cookies())
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), cookies())
            self.assertFalse(list(path.parent.glob(".*.tmp")))
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)


class HardenFileTest(unittest.TestCase):
    def test_hardens_existing_file(self):
        from lucifer_engine.security import harden_file

        with temp_dir() as tmp:
            path = tmp / "secret.json"
            path.write_text("{}")
            self.assertTrue(harden_file(path))

    def test_missing_file_returns_false(self):
        from lucifer_engine.security import harden_file

        with temp_dir() as tmp:
            self.assertFalse(harden_file(tmp / "nope.json"))


class EnsureAppStateBackupTest(unittest.TestCase):
    def _write(self, path, items):
        import json

        path.write_text(json.dumps(items), encoding="utf-8")

    def test_creates_backup_when_missing(self):
        from lucifer_engine.security import ensure_appstate_backup

        with temp_dir() as tmp:
            app = tmp / "appstate.json"
            self._write(app, cookies())
            self.assertEqual(ensure_appstate_backup(app), "created")
            self.assertTrue((tmp / "appstate.json.bak").exists())

    def test_keeps_larger_valid_backup(self):
        from lucifer_engine.security import ensure_appstate_backup

        with temp_dir() as tmp:
            app = tmp / "appstate.json"
            bak = tmp / "appstate.json.bak"
            self._write(app, cookies()[:5])
            self._write(
                bak,
                cookies()
                + [{"key": "extra1", "value": "1"}, {"key": "extra2", "value": "2"}],
            )
            self.assertEqual(ensure_appstate_backup(app), "kept")

    def test_refreshes_when_current_is_larger(self):
        from lucifer_engine.security import ensure_appstate_backup

        with temp_dir() as tmp:
            app = tmp / "appstate.json"
            bak = tmp / "appstate.json.bak"
            self._write(app, cookies() + [{"key": "extra", "value": "1"}])
            self._write(bak, cookies()[:5])
            self.assertEqual(ensure_appstate_backup(app), "refreshed")
            import json

            self.assertEqual(
                len(json.loads(bak.read_text(encoding="utf-8"))), 6
            )

    def test_skips_when_current_is_corrupt(self):
        from lucifer_engine.security import ensure_appstate_backup

        with temp_dir() as tmp:
            app = tmp / "appstate.json"
            app.write_text("{not json", encoding="utf-8")
            self.assertEqual(ensure_appstate_backup(app), "skipped")
            self.assertFalse((tmp / "appstate.json.bak").exists())

    def test_refreshes_when_backup_is_corrupt(self):
        from lucifer_engine.security import ensure_appstate_backup

        with temp_dir() as tmp:
            app = tmp / "appstate.json"
            bak = tmp / "appstate.json.bak"
            self._write(app, cookies())
            bak.write_text("garbage", encoding="utf-8")
            self.assertEqual(ensure_appstate_backup(app), "refreshed")


    def test_backup_preserves_exact_bytes(self):
        from lucifer_engine.security import ensure_appstate_backup

        with temp_dir() as tmp:
            app = tmp / "appstate.json"
            app.write_bytes(
                (json.dumps(cookies(), indent=4) + "\n").encode("utf-8")
            )
            ensure_appstate_backup(app)
            self.assertEqual(
                (tmp / "appstate.json.bak").read_bytes(), app.read_bytes()
            )


if __name__ == "__main__":
    unittest.main()
