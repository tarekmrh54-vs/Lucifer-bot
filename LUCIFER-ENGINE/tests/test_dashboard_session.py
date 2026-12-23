from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import lucifer_dashboard as dashboard  # noqa: E402


FAKE_APPSTATE = [
    {"key": "c_user", "value": "61597560686059"},
    {"key": "xs", "value": "session-test-placeholder"},
    {"key": "datr", "value": "test-datr"},
    {"key": "sb", "value": "test-sb"},
    {"key": "fr", "value": "test-fr"},
]


class DashboardSessionTest(unittest.TestCase):
    def test_upload_requires_auth_and_password_then_saves_without_returning_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "private" / "appstate.json"
            server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            with (
                patch.dict(
                    os.environ,
                    {
                        "APPSTATE_FILE": str(path),
                        "DASHBOARD_PASSWORD": "DashboardTestOnlyPassword123",
                    },
                ),
                patch.object(
                    dashboard,
                    "_SESSION_RESTART_CALLBACK",
                    lambda: True,
                ),
            ):
                token = dashboard._issue_token()
                thread.start()
                try:
                    base = f"http://127.0.0.1:{server.server_port}"
                    request_data = {
                        "appstate": json.dumps(FAKE_APPSTATE),
                        "dashboardPassword": "DashboardTestOnlyPassword123",
                    }

                    unauthenticated = self._post(
                        f"{base}/api/session", request_data, token=None
                    )
                    self.assertEqual(unauthenticated[0], 401)
                    self.assertFalse(path.exists())

                    wrong_password = self._post(
                        f"{base}/api/session",
                        {**request_data, "dashboardPassword": "incorrect"},
                        token,
                    )
                    self.assertEqual(wrong_password[0], 401)
                    self.assertFalse(path.exists())

                    status, result = self._post(
                        f"{base}/api/session", request_data, token
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(result["cookieCount"], 5)
                    self.assertTrue(result["restartScheduled"])
                    self.assertNotIn("session-test-placeholder", json.dumps(result))
                    self.assertEqual(json.loads(path.read_text()), FAKE_APPSTATE)
                    self.assertTrue(result["backupUpdated"])
                    self.assertEqual(
                        json.loads(Path(str(path) + ".bak").read_text()),
                        FAKE_APPSTATE,
                    )
                    if os.name != "nt":
                        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

                    request = urllib.request.Request(
                        f"{base}/api/session/status",
                        headers={"X-Lucifer-Token": token},
                    )
                    with urllib.request.urlopen(request) as response:
                        status_data = json.loads(response.read())["session"]
                    self.assertTrue(status_data["valid"])
                    self.assertEqual(status_data["cookieCount"], 5)
                    self.assertNotIn("session-test-placeholder", json.dumps(status_data))
                finally:
                    with dashboard._TOKEN_LOCK:
                        dashboard._TOKENS.pop(token, None)
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2)

    @staticmethod
    def _post(url: str, data: dict, token: str | None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Lucifer-Token"] = token
        request = urllib.request.Request(
            url,
            data=json.dumps(data).encode(),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            try:
                return error.code, json.loads(error.read())
            finally:
                error.close()


if __name__ == "__main__":
    unittest.main()
