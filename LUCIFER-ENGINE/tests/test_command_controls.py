from __future__ import annotations

import sys
import unittest
from pathlib import Path

from fbchat_v2 import BotEvent, BotRouter

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from commands import CommandRegistrar  # noqa: E402


class CommandControlsTest(unittest.TestCase):
    def test_command_toggle_applies_without_reregistering_routes(self):
        router = BotRouter()
        registrar = CommandRegistrar(router, prefix=".", admins=frozenset())

        @registrar.command("greet", admin_only=False)
        async def greet(_ctx):
            return None

        event = BotEvent(account="lucifer", kind="message", text=".greet")
        route = router._routes[0]
        self.assertTrue(route.predicate(event))

        registrar.disabled_commands.add("greet")
        self.assertFalse(route.predicate(event))

        registrar.disabled_commands.clear()
        self.assertTrue(route.predicate(event))

    def test_command_toggle_does_not_bypass_role_checks(self):
        router = BotRouter()
        registrar = CommandRegistrar(router, prefix=".")

        @registrar.command("adminop")
        async def adminop(_ctx):
            return None

        event = BotEvent(
            account="lucifer",
            kind="message",
            sender_id="123",
            text=".adminop",
        )
        route = router._routes[0]
        self.assertFalse(route.predicate(event))
        registrar.admins = frozenset({"123"})
        self.assertTrue(route.predicate(event))
        registrar.disabled_commands.add("adminop")
        self.assertFalse(route.predicate(event))


if __name__ == "__main__":
    unittest.main()
