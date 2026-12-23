from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import lucifer_dashboard as dashboard  # noqa: E402


class DashboardCommandControlsTest(unittest.TestCase):
    def test_command_toggle_is_authenticated_persisted_and_applied_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "settings.json"
            config_path.write_text(json.dumps({"disabledCommands": []}), encoding="utf-8")
            registrar = SimpleNamespace(
                registry={"greet": {"name": "greet"}},
                disabled_commands=set(),
            )
            server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            with (
                patch.object(dashboard, "CONFIG_PATH", config_path),
                patch.object(dashboard, "_BOT", SimpleNamespace(_lucifer_registrar=registrar)),
                patch.object(dashboard, "_CONFIG", {}),
            ):
                token = dashboard._issue_token()
                thread.start()
                try:
                    request = urllib.request.Request(
                        f"http://127.0.0.1:{server.server_port}/api/commands",
                        data=json.dumps({"name": "GREET", "enabled": False}).encode(),
                        headers={
                            "Content-Type": "application/json",
                            "X-Lucifer-Token": token,
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(request) as response:
                        result = json.loads(response.read())

                    self.assertTrue(result["ok"])
                    self.assertTrue(result["hotLoaded"])
                    self.assertEqual(registrar.disabled_commands, {"greet"})
                    self.assertEqual(
                        json.loads(config_path.read_text(encoding="utf-8"))["disabledCommands"],
                        ["greet"],
                    )

                    request = urllib.request.Request(
                        f"http://127.0.0.1:{server.server_port}/api/commands",
                        data=json.dumps({"name": "greet", "enabled": True}).encode(),
                        headers={
                            "Content-Type": "application/json",
                            "X-Lucifer-Token": token,
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(request) as response:
                        result = json.loads(response.read())
                    self.assertTrue(result["enabled"])
                    self.assertEqual(registrar.disabled_commands, set())
                    self.assertEqual(
                        json.loads(config_path.read_text(encoding="utf-8"))["disabledCommands"],
                        [],
                    )
                finally:
                    with dashboard._TOKEN_LOCK:
                        dashboard._TOKENS.pop(token, None)
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
