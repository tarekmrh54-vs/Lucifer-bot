"""Command loader and registrar.

Each command file in this folder exposes:

    def register(commands: CommandRegistrar, bot: MessengerBot) -> None: ...

and registers its own handlers. The registrar applies the configured prefix and fails closed for admin-only
commands unless the sender is the configured owner, super-admin or admin. To add a
command, drop a new file in this folder - no change in Lucifer.py is needed.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable
from typing import Any

from fbchat_v2 import BotEvent, BotRouter, MessengerBot


def _sender_ids(event: BotEvent) -> set[str]:
    ids = set()
    if event.sender_id:
        ids.add(str(event.sender_id))
    jid_user = str(event.sender_jid or "").partition("@")[0].partition(":")[0]
    if jid_user:
        ids.add(jid_user)
    return ids


def is_admin_sender(event: BotEvent, admins: frozenset[str]) -> bool:
    """Fail-closed admin check. Empty privilege lists never grant access."""
    return bool(_sender_ids(event) & set(admins))


class CommandRegistrar:
    """Wraps BotRouter with the configured prefix and admin filter."""

    def __init__(
        self,
        router: BotRouter,
        *,
        prefix: str = "/",
        admins: frozenset[str] = frozenset(),
    ) -> None:
        self._router = router
        self.prefix = prefix
        self.admins = admins
        self.super_admins: frozenset[str] = frozenset()
        self.owner_id: str = ""
        self.admin_levels: dict[str, int] = {}
        self.public_locked: bool = False
        self.disabled_commands: set[str] = set()
        self.registry: dict[str, dict[str, Any]] = {}
        self.reply_handlers: dict[str, Callable[..., Any]] = {}

    def role_of(self, event: BotEvent) -> int:
        """Return the DAVID-compatible role level: 0 public, 1 helper, 2 admin, 3 superadmin/owner."""
        sender_ids = _sender_ids(event)
        privileged = set(self.super_admins)
        if self.owner_id:
            privileged.add(self.owner_id)
        if sender_ids & privileged:
            return 3
        for sender_id in sender_ids:
            try:
                level = int(self.admin_levels.get(sender_id, 0))
            except (TypeError, ValueError):
                level = 0
            if 1 <= level <= 3:
                return level
        return 2 if sender_ids & set(self.admins) else 0

    def _is_admin(self, event: BotEvent) -> bool:
        return self.role_of(event) >= 2

    def set_public_locked(self, locked: bool) -> None:
        self.public_locked = bool(locked)

    def reply_handler(self, kind: str):
        """Register a reply-session handler (see lucifer_engine.replies)."""

        def decorator(handler: Callable[..., Any]) -> Callable[..., Any]:
            self.reply_handlers[str(kind)] = handler
            return handler

        return decorator

    def command(
        self,
        name: str,
        *,
        admin_only: bool = True,
        min_role: int | None = None,
        category: str = "",
        description: str = "",
        usage: str = "",
        **options: Any,
    ) -> Callable[..., Any]:
        """Register a command with the configured prefix.

        `admin_only` restricts the command to owner/super-admin/admin IDs.
        Empty privilege lists deny access. `category`,
        `description` and `usage` are help metadata (not passed to the router).
        """
        aliases = tuple(options.get("aliases") or ())
        required_role = (2 if admin_only else 0) if min_role is None else max(0, min(3, int(min_role)))
        self.registry[str(name).lower()] = {
            "name": str(name),
            "aliases": [str(alias) for alias in aliases],
            "category": category or "عام",
            "description": description,
            "usage": usage or str(name),
            "admin_only": required_role >= 2,
            "min_role": required_role,
        }
        options.setdefault("prefix", self.prefix)
        if "when" not in options:
            def allowed(event: BotEvent) -> bool:
                if str(name).lower() in self.disabled_commands:
                    return False
                role = self.role_of(event)
                if role < required_role:
                    return False
                if self.public_locked and role < 2:
                    return False
                return True
            options["when"] = allowed
        return self._router.command(name, **options)


def sent_message_id(result: object) -> str:
    """Extract the message id from a send result dict, if present."""
    if isinstance(result, dict):
        value = result.get("messageId") or result.get("message_id") or result.get("id")
        return str(value) if value else ""
    return ""


def bot_session(bot: MessengerBot) -> dict | None:
    """The live Facebook session dict, once the listener is connected."""
    listener = getattr(bot, "_listener", None)
    session = getattr(listener, "dataFB", None)
    return session if isinstance(session, dict) else None


async def fetch_user_info(bot: MessengerBot, uid: object) -> dict:
    """Best-effort user profile via fbchat-v2 ({} when unavailable)."""
    session = bot_session(bot)
    if session is None:
        return {}
    try:
        from fbchat_v2._features._facebook import _get_user_info

        result = await _get_user_info.func(session, uid)
    except Exception:
        return {}
    return result if isinstance(result, dict) and not result.get("error") else {}


def gender_arabic(label: object) -> str:
    text = str(label or "")
    if "Female" in text:
        return "أنثى"
    if "Male" in text:
        return "ذكر"
    return "غير محدد"


def load_commands(commands: CommandRegistrar, bot: MessengerBot) -> list[str]:
    """Import every command module and let it register itself."""
    loaded: list[str] = []
    for info in pkgutil.iter_modules(__path__):
        name = info.name
        if name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{name}")
        register = getattr(module, "register", None)
        if register is None:
            continue
        register(commands, bot)
        loaded.append(name)
    return loaded
