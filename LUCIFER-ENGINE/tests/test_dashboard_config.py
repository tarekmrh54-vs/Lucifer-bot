from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lucifer_dashboard import (  # noqa: E402
    _minimum_dashboard_password_length,
    _validate_bot_config,
)


class DashboardConfigTest(unittest.TestCase):
    def test_validates_bot_name_and_prefix(self):
        self.assertEqual(
            _validate_bot_config({"botName": " Lucifer ", "prefix": "!"}),
            ("Lucifer", "!"),
        )
        self.assertEqual(
            _validate_bot_config({"botName": "Lucifer", "prefix": "abcd"}),
            ("Lucifer", "abcd"),
        )

    def test_rejects_empty_names_and_whitespace_prefix(self):
        with self.assertRaises(ValueError):
            _validate_bot_config({"botName": " ", "prefix": "."})
        with self.assertRaises(ValueError):
            _validate_bot_config({"botName": "Lucifer", "prefix": "two chars"})
        with self.assertRaisesRegex(ValueError, "1–4"):
            _validate_bot_config({"botName": "Lucifer", "prefix": "abcde"})

    def test_short_password_is_only_allowed_in_loopback_demo(self):
        with patch.dict(
            os.environ,
            {"LUCIFER_DEMO": "1", "DASHBOARD_HOST": "127.0.0.1"},
            clear=False,
        ):
            self.assertEqual(_minimum_dashboard_password_length(), 11)
        with patch.dict(
            os.environ,
            {"LUCIFER_DEMO": "1", "DASHBOARD_HOST": "0.0.0.0"},
            clear=False,
        ):
            self.assertEqual(_minimum_dashboard_password_length(), 12)


if __name__ == "__main__":
    unittest.main()
