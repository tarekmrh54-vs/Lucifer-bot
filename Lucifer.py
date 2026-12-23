"""Lucifer - a small Messenger bot built on fbchat-v2.

Commands live in the commands/ folder and are auto-loaded; settings come from
LUCIFER-SETTINGS.json (see LUCIFER-SETTINGS.example.json). Backend safety helpers live
in LUCIFER-ENGINE (instance lock, session hold, appstate validation, watchdog,
auto-lock, health and crash fingerprints).

The Docker build installs the Python package and E2EE bridge from one source
checkout so their revisions remain aligned. Runtime updates are disabled.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import json
import logging
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fbchat_v2 import (
    BotContext,
    BotError,
    BotRouter,
    EnvSessionStorage,
    MessengerBot,
    SessionStorageError,
)
from fbchat_v2._core._session_config import open_session_storage
from fbchat_v2._core._storage import SessionStorage

ENGINE_DIR = Path(__file__).resolve().parent / "LUCIFER-ENGINE"
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from lucifer_engine import (  # noqa: E402
    crash_fingerprints,
    instance_lock,
    resilience,
    runtime,
    security,
    session_hold,
    watchdog,
)
from lucifer_engine.auto_lock import AutoLock  # noqa: E402
from lucifer_engine.humanize import Humanizer  # noqa: E402
from lucifer_engine.protection import Protection  # noqa: E402
from lucifer_engine.addlock import AddLockManager, AddLockStore  # noqa: E402
from lucifer_engine.fast_add import FastAdder  # noqa: E402
from lucifer_engine.auto_engine import EngineManager, calc_typing_delay_ms  # noqa: E402
from lucifer_engine.control_state import ControlState  # noqa: E402
from lucifer_engine.locks import GroupLocks  # noqa: E402
from lucifer_engine.groupimg import GroupImageLockStore  # noqa: E402
from lucifer_engine.replies import ReplyRegistry  # noqa: E402

from commands import CommandRegistrar, is_admin_sender, load_commands  # noqa: E402
from lucifer_dashboard import add_log as _dashboard_log, start_dashboard  # noqa: E402

CONFIG_PATH = Path(os.environ.get("CONFIG_FILE", "LUCIFER-SETTINGS.json"))
DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
STATE_DIR = Path(os.environ.get("STATE_DIR", ".state"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
STATE_DIR.mkdir(parents=True, exist_ok=True)
HOLD_PATH = STATE_DIR / "session-hold.json"
CRASH_STORE = DATA_DIR / "crash-fingerprints.json"
_INSTANCE_LOCK: instance_lock.Lock | None = None

DEFAULT_CONFIG: dict[str, Any] = {
    "botName": "lucifer",
    "prefix": ".",
    "admins": [],
    "adminLevels": {},
    "disabledCommands": [],
    "adminOnly": {"enable": False},
    "log_message_content": False,
    "debug_errors": False,
    "version": "1.0.0",
    "e2ee": True,
    "humanize": {"enabled": False},
    "protection": {
        "presence": {"enabled": False},
        "visitNotification": {"enabled": False},
        "autoPing": {"enabled": False},
    },
    "mqtt": True,
    "adminDeleteReaction": {
        "enabled": True,
        "emojis": ["😠", "😡", "🤬"],
    },
}

_FALSE_VALUES = {"0", "false", "no", "off"}


def _env_flag(name: str, default: str) -> bool:
    return os.environ.get(name, default).lower() not in _FALSE_VALUES


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    """Read LUCIFER-SETTINGS.json (optional) over the defaults and validate it."""
    config: dict[str, Any] = {
        key: dict(value) if isinstance(value, dict) else value
        for key, value in DEFAULT_CONFIG.items()
    }
    if path.is_file():
        try:
            # utf-8-sig: tolerate a BOM (Windows editors often add one).
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            raise SystemExit(f"Cannot read {path}: {error}") from error
        if not isinstance(data, dict):
            raise SystemExit(f"{path} must contain a JSON object.")
        for key, value in data.items():
            if isinstance(value, dict) and isinstance(config.get(key), dict):
                config[key] = {**config[key], **value}
            else:
                config[key] = value
    if not isinstance(config.get("prefix"), str) or not config["prefix"]:
        raise SystemExit("config: 'prefix' must be a non-empty string.")
    if not isinstance(config.get("admins"), list):
        raise SystemExit("config: 'admins' must be a list.")
    if not isinstance(config.get("disabledCommands", []), list) or not all(
        isinstance(name, str) and name.strip()
        for name in config.get("disabledCommands", [])
    ):
        raise SystemExit("config: 'disabledCommands' must be a list of command names.")
    if not isinstance(config.get("superAdmins", []), list):
        raise SystemExit("config: 'superAdmins' must be a list.")
    if not isinstance(config.get("adminLevels", {}), dict):
        raise SystemExit("config: 'adminLevels' must be an object mapping user IDs to levels 1-3.")
    if not isinstance(config.get("adminOnly", {}), dict):
        raise SystemExit("config: 'adminOnly' must be an object.")
    if not isinstance((config.get("adminOnly") or {}).get("enable", False), bool):
        raise SystemExit("config: 'adminOnly.enable' must be true or false.")
    if config.get("ownerGuard") is not None and not isinstance(config.get("ownerGuard"), dict):
        raise SystemExit("config: 'ownerGuard' must be an object.")
    for key in ("e2ee", "mqtt"):
        if not isinstance(config.get(key), bool):
            raise SystemExit(f"config: '{key}' must be true or false.")
    if not config["mqtt"] and not config["e2ee"]:
        raise SystemExit("config: enable at least one of 'mqtt' or 'e2ee'.")
    reaction = config.get("adminDeleteReaction")
    if not isinstance(reaction, dict):
        raise SystemExit("config: 'adminDeleteReaction' must be an object.")
    if not isinstance(reaction.get("enabled"), bool):
        raise SystemExit(
            "config: 'adminDeleteReaction.enabled' must be true or false."
        )
    emojis = reaction.get("emojis")
    if not isinstance(emojis, list) or not all(
        isinstance(emoji, str) and emoji.strip() for emoji in emojis
    ):
        raise SystemExit(
            "config: 'adminDeleteReaction.emojis' must be a list of non-empty strings."
        )
    protection = config.get("protection")
    if protection is not None and not isinstance(protection, dict):
        raise SystemExit("config: 'protection' must be an object.")
    if config.get("humanize") is not None and not isinstance(
        config.get("humanize"), dict
    ):
        raise SystemExit("config: 'humanize' must be an object.")
    if config.get("addLock") is not None and not isinstance(
        config.get("addLock"), dict
    ):
        raise SystemExit("config: 'addLock' must be an object.")
    return config


CONFIG = load_config()
PREFIX: str = CONFIG["prefix"]
ADMINS = frozenset(
    str(item).strip() for item in CONFIG["admins"] if str(item).strip()
)
SUPER_ADMINS = frozenset(
    str(item).strip() for item in CONFIG.get("superAdmins", []) if str(item).strip()
)
MQTT_ENABLED: bool = CONFIG["mqtt"]
E2EE_ENABLED: bool = CONFIG["e2ee"]
LOG_MESSAGE_CONTENT = bool(CONFIG["log_message_content"])
DEBUG_ERRORS = bool(CONFIG["debug_errors"])


def _bot_alias(name: str) -> str:
    """MessengerBot requires an ASCII alias like 'my-bot'."""
    alias = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")
    if not alias or not alias[0].isalpha():
        return "lucifer"
    return alias[:48]


BOT_NAME = _bot_alias(os.environ.get("BOT_NAME") or str(CONFIG.get("botName") or "lucifer"))

PROTECTION = Protection(
    CONFIG.get("protection") or {},
    owner_settings=CONFIG.get("ownerGuard") or {},
)


def _owner_id() -> str:
    env_owner = os.environ.get("OWNER_ID", "").strip()
    if env_owner:
        return env_owner
    configured = str((CONFIG.get("ownerGuard") or {}).get("ownerId") or "").strip()
    if configured:
        return configured
    return ""


OWNER_ID = _owner_id()

_FACEBOOK_DOMAINS = ("facebook.com", "messenger.com")


def _is_facebook_domain(domain: str) -> bool:
    domain = domain.lower().lstrip(".")
    return any(
        domain == known or domain.endswith("." + known)
        for known in _FACEBOOK_DOMAINS
    )


def _cookie_items(data: Any) -> Any:
    """Unwrap {"cookies": ...} exports, otherwise return the data as-is."""
    if isinstance(data, dict) and isinstance(data.get("cookies"), (list, dict)):
        return data["cookies"]
    return data


def cookies_to_header(data: Any) -> str | None:
    """Build a Cookie header from appstate-style cookie exports.

    Supported shapes:
      - [{"key": "c_user", "value": "..."}, ...]
      - [{"name": "c_user", "value": "..."}, ...]
      - {"c_user": "...", "xs": "..."}
      - {"cookies": <any of the above>}
    """
    items = _cookie_items(data)
    pairs: dict[str, str] = {}
    now = time.time()

    if isinstance(items, dict):
        for name, value in items.items():
            if (
                isinstance(name, str)
                and name.strip()
                and isinstance(value, (str, int, float))
            ):
                pairs[name.strip()] = str(value)
    elif isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("key")
            value = item.get("value")
            if not isinstance(name, str) or not name.strip() or value is None:
                continue
            domain = str(item.get("domain") or "")
            if domain and not _is_facebook_domain(domain):
                continue
            expires = item.get("expirationDate") or item.get("expires")
            if isinstance(expires, (int, float)) and 0 < expires < now:
                continue  # expired cookie
            pairs[name.strip()] = str(value)

    return "; ".join(f"{name}={value}" for name, value in pairs.items()) or None


class AppStateSessionStorage(SessionStorage):
    """Session storage backed by an appstate.json cookie export.

    The file is treated as read-only: the bot never writes cookies back to it.
    """

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> str | None:
        try:
            # utf-8-sig: tolerate a BOM from Windows editors/exporters.
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            raise SessionStorageError(
                f"Cannot read appstate file {self.path}."
            ) from error
        items = _cookie_items(data)
        if isinstance(items, dict):
            items = [{"key": str(k), "value": str(v)} for k, v in items.items()]
        check = security.validate_appstate(items)
        if not check.ok:
            raise SessionStorageError(f"{self.path}: {check.reason}")
        runtime.cookie_count = check.count
        header = cookies_to_header(data)
        if not header:
            raise SessionStorageError(f"{self.path} contains no usable cookies.")
        return header

    def save(self, cookies: str) -> None:
        pass  # appstate.json is managed outside the bot

    def clear(self) -> None:
        pass


def _local_bridge() -> str | None:
    """Use a locally built bridge from .state/ if present (takes priority)."""
    name = "fbchat-bridge-e2ee.exe" if os.name == "nt" else "fbchat-bridge-e2ee"
    path = STATE_DIR / name
    return str(path.resolve()) if path.is_file() else None


def open_storage():
    """Pick a session store that works locally and on Railway.

    Priority: appstate.json -> FB_SESSION_KEY -> FB_COOKIES.
    """
    appstate_env = os.environ.get("APPSTATE_FILE")
    appstate = Path(appstate_env or "appstate.json")
    if appstate_env and not appstate.is_file():
        if _env_flag("DASHBOARD_ENABLED", "1"):
            print(
                f"[lucifer] appstate file missing at {appstate}; dashboard-only mode",
                flush=True,
            )
            return None
        raise SystemExit(f"APPSTATE_FILE points to a missing file: {appstate}")
    if appstate.is_file():
        security.harden_file(appstate)
        storage = AppStateSessionStorage(appstate)
        try:
            storage.load()
        except SessionStorageError:
            if _env_flag("DASHBOARD_ENABLED", "1"):
                print(
                    "[lucifer] appstate file is invalid; dashboard-only mode",
                    flush=True,
                )
                return None
            raise
        backup = security.ensure_appstate_backup(appstate)
        if backup in {"created", "refreshed"}:
            print(f"[lucifer] appstate backup {backup}: {appstate}.bak", flush=True)
        return storage
    if os.environ.get("FB_SESSION_KEY"):
        return open_session_storage()
    if os.environ.get("FB_COOKIES"):
        raw = os.environ["FB_COOKIES"]
        runtime.cookie_count = sum(
            1 for part in raw.split(";") if "=" in part and part.split("=", 1)[1]
        )
        return EnvSessionStorage("FB_COOKIES")
    if os.environ.get("LUCIFER_DEMO", "").lower() in {"1", "true", "yes"}:
        print(
            "[lucifer] DEMO MODE: no Messenger session - dashboard only", flush=True
        )
        return None
    if _env_flag("DASHBOARD_ENABLED", "1"):
        print(
            "[lucifer] no Messenger session configured; dashboard-only mode",
            flush=True,
        )
        return None
    raise SystemExit(
        "No session configured. Provide appstate.json (cookie export), "
        "FB_COOKIES (cookie string) or FB_SESSION_KEY (+ FB_SESSION_FILE)."
    )


def _session(bot: MessengerBot) -> dict[str, Any] | None:
    """The Facebook session dict, once the listener is connected."""
    listener = getattr(bot, "_listener", None)
    session = getattr(listener, "dataFB", None)
    return session if isinstance(session, dict) else None


_BACKGROUND_TASKS: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    """Run a background coroutine, tracked so shutdown can cancel it."""
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


async def _visit_notifications(session: dict[str, Any]) -> None:
    """Human-activity simulation: check notifications like a person would."""
    runtime.last_visit_at_ms = int(time.time() * 1000)
    try:
        from fbchat_v2._features._facebook import _notification

        result = await _notification.func(session)
        if isinstance(result, dict) and result.get("error"):
            runtime.visit_failures += 1
            print(f"[lucifer] visitNotification: {result.get('messages')}", flush=True)
        else:
            runtime.visit_count += 1
            print("[lucifer] visitNotification: checked notifications", flush=True)
    except Exception as error:
        runtime.visit_failures += 1
        print(
            f"[lucifer] visitNotification failed: {type(error).__name__}: {error}",
            flush=True,
        )


async def _ping_session(session: dict[str, Any]) -> None:
    """Keepalive: one lightweight authenticated read of our own profile."""
    runtime.last_ping_at_ms = int(time.time() * 1000)
    try:
        from fbchat_v2._features._facebook import _get_user_info

        result = await _get_user_info.func(session, str(session.get("FacebookID") or ""))
        status = result.get("status") if isinstance(result, dict) else None
        if isinstance(result, dict) and result.get("error"):
            runtime.ping_failures += 1
        else:
            runtime.ping_count += 1
        print(f"[lucifer] autoPing: {status or 'done'}", flush=True)
    except Exception as error:
        runtime.ping_failures += 1
        print(
            f"[lucifer] autoPing failed: {type(error).__name__}: {error}", flush=True
        )


async def _ensure_owner_admin(session: dict[str, Any], thread_id: int) -> None:
    """ownerGuard: keep the configured owner a group admin (never removes)."""
    if not OWNER_ID:
        return
    try:
        from fbchat_v2._features._thread import _addAdmin

        result = await _addAdmin.func(session, thread_id, OWNER_ID, True)
        if isinstance(result, dict) and result.get("status") == "error":
            print(
                f"[lucifer] ownerGuard thread {thread_id}: {result.get('message')}",
                flush=True,
            )
    except Exception as error:
        print(
            f"[lucifer] ownerGuard failed: {type(error).__name__}: {error}", flush=True
        )


_HTTP_ADD_PROPERTIES = (
    "is_unread",
    "is_cleared",
    "is_forward",
    "is_filtered_content",
    "is_filtered_content_bh",
    "is_filtered_content_account",
    "is_filtered_content_quasar",
    "is_filtered_content_invalid_app",
    "is_spoof_warning",
)


def _make_bridge_add(bot: MessengerBot):
    """Fast path: Go bridge RPC addUserToGroup (Lightspeed label 23)."""

    async def bridge_add(thread_id: str, uids: list[str]) -> dict:
        listener = getattr(bot, "_listener", None)
        if listener is None:
            raise RuntimeError("listener not ready")
        actions = listener.actions
        await actions._call(
            "addUserToGroup",
            {"threadId": int(thread_id), "contactIds": [str(u) for u in uids]},
        )
        return {"via": "bridge"}

    return bridge_add


def _make_http_add(bot: MessengerBot):
    """Fallback path: vanilla FCA /messaging/send/ log:subscribe add."""

    async def http_add(thread_id: str, uids: list[str]) -> dict:
        session = _session(bot)
        if session is None:
            raise RuntimeError("session not ready")
        import random as _random

        from fbchat_v2._core._utils import (
            formAll,
            gen_threading_id,
            post_form_json_async,
        )

        now_ms = int(time.time() * 1000)
        otid = gen_threading_id()
        form = formAll(session, requireGraphql=False)
        form.update({name: False for name in _HTTP_ADD_PROPERTIES})
        form.update(
            {
                "client": "mercury",
                "action_type": "ma-type:log-message",
                "author": f"fbid:{session['FacebookID']}",
                "thread_id": "",
                "timestamp": now_ms,
                "timestamp_absolute": "Today",
                "timestamp_relative": "Today",
                "timestamp_time_passed": "0",
                "source": "source:chat:web",
                "source_tags[0]": "source:chat",
                "log_message_type": "log:subscribe",
                "status": "0",
                "offline_threading_id": otid,
                "message_id": otid,
                "threading_id": (
                    f"<{now_ms}:{_random.randrange(2**32)}-"
                    f"{_random.randrange(2**31):x}@mail.projektitan.com>"
                ),
                "manual_retry_cnt": "0",
                "thread_fbid": str(thread_id),
            }
        )
        for index, uid in enumerate(uids):
            form[f"log_message_data[added_participants][{index}]"] = f"fbid:{uid}"
        payload = await post_form_json_async(
            "https://www.facebook.com/messaging/send/",
            form,
            session["cookieFacebook"],
            strip_for_loop_prefix=True,
        )
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(str(payload))
        return {"via": "http-fallback"}

    return http_add


def _make_membership(bot: MessengerBot):
    """Membership status via the thread member export (bounded, best-effort)."""

    async def membership(thread_id: str, uid: str) -> str:
        session = _session(bot)
        if session is None:
            return "unknown"
        try:
            from fbchat_v2._features._thread import _all_thread_data

            data = await asyncio.wait_for(_all_thread_data.func(session), timeout=15)
            members = await _all_thread_data.features(
                str(data.get("dataGet") or ""), thread_id, "exportMemberListToJson"
            )
        except Exception:
            return "unknown"
        if not isinstance(members, list):
            return "unknown"
        member_ids: set[str] = set()
        for raw in members:
            try:
                entry = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(entry, dict):
                # Export formats differ between bridge/library versions:
                # accept both a direct member object and nested member records.
                direct_id = entry.get("idFacebook")
                if direct_id:
                    member_ids.add(str(direct_id))
                for value in entry.values():
                    if isinstance(value, dict) and value.get("idFacebook"):
                        member_ids.add(str(value["idFacebook"]))
        return "member" if str(uid) in member_ids else "absent"

    return membership


_ADDLCOK_HOLDER: dict[str, Any] = {}


def _install_addlock_tap() -> None:
    """Feed raw Lightspeed table events (member removals) to AddLock.

    fbchat-v2 normalizes messages/reactions but drops raw sync events in
    ``parse_bridge_event``; the bridge does emit them (type ``raw``), so we
    wrap that one function on the library module and hand removals to the
    manager. The original result is always returned unchanged.
    """
    try:
        import fbchat_v2._messaging._bot as bot_module
    except Exception:
        return
    original = getattr(bot_module, "parse_bridge_event", None)
    if original is None or getattr(original, "_lucifer_addlock_tap", False):
        return

    def wrapper(*args, **kwargs):
        event = args[1] if len(args) > 1 else kwargs.get("event")
        try:
            manager = _ADDLCOK_HOLDER.get("manager")
            loop = getattr(manager, "_loop", None) if manager else None
            if (
                manager is not None
                and loop is not None
                and isinstance(event, dict)
                and event.get("type") == "raw"
            ):
                loop.call_soon_threadsafe(manager.handle_leave_event, event)
        except Exception:
            pass
        return original(*args, **kwargs)

    wrapper._lucifer_addlock_tap = True  # type: ignore[attr-defined]
    bot_module.parse_bridge_event = wrapper


def _attach_addlock_loop(bot: MessengerBot) -> None:
    manager = getattr(bot, "_addlock_manager", None)
    if manager is not None:
        try:
            manager.attach_loop(asyncio.get_running_loop())
        except RuntimeError:
            pass


_GROUP_THREAD_TYPES = {2, 3, 8, 11, 16, 18, 19, 22, 23, 24, 25, 26, 200}


def _typing_params(event) -> tuple[bool, int]:
    """Derive (is_group, thread_type) for a typing indicator.

    The bridge reports thread_type=0 on cache misses, so for unknown types we
    fall back to the DM heuristic: a 1:1 thread key equals the other user's id.
    """
    if event.e2ee:
        return False, 1
    thread_type = int(event.thread_type or 0)
    if thread_type in _GROUP_THREAD_TYPES:
        return True, thread_type
    if thread_type == 1:
        return False, 1
    try:
        is_group = int(event.target) != int(event.sender_id)
    except (TypeError, ValueError):
        is_group = False
    return is_group, (2 if is_group else 1)


async def _thread_info(bot: MessengerBot, tid) -> dict:
    """Best-effort thread snapshot: name, is_group, participants.

    Custom nicknames are not readable through fbchat-v2, so ``nicknames``
    is always empty here (consumers degrade gracefully).
    """
    session = _session(bot)
    if session is None:
        return {"name": "", "is_group": None, "participants": [], "nicknames": {}}
    from fbchat_v2._features._thread import _all_thread_data

    result = await _all_thread_data.func(session)
    data_get = str(result.get("dataGet") or "")
    info = await _all_thread_data.features(data_get, tid, "threadInfomation")
    members_raw = await _all_thread_data.features(
        data_get, tid, "exportMemberListToJson"
    )
    participants: list[str] = []
    if isinstance(members_raw, list):
        for raw in members_raw:
            try:
                entry = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(entry, dict):
                for value in entry.values():
                    if isinstance(value, dict) and value.get("idFacebook"):
                        participants.append(str(value["idFacebook"]))
    name = ""
    is_group = None
    if isinstance(info, dict):
        name = str(info.get("nameThread") or "")
        member_count = info.get("memberCount")
        if isinstance(member_count, int):
            is_group = member_count > 1
        elif participants:
            is_group = len(participants) > 1
    return {
        "name": name,
        "is_group": is_group,
        "participants": participants,
        "nicknames": {},
    }


def _make_change_nickname(bot: MessengerBot):
    async def change(tid, uid, nickname):
        session = _session(bot)
        if session is None:
            raise RuntimeError("session not ready")
        from fbchat_v2._features._thread import _changeNickname

        result = await _changeNickname.func(session, tid, uid, nickname)
        if isinstance(result, dict) and result.get("status") == "error":
            raise RuntimeError(str(result.get("message") or result))
        return result

    return change


def _make_set_title(bot: MessengerBot):
    async def set_title(tid, name):
        session = _session(bot)
        if session is None:
            raise RuntimeError("session not ready")
        from fbchat_v2._features._thread import _changeNameThread

        result = await _changeNameThread.func(session, tid, name)
        if isinstance(result, dict) and result.get("status") == "error":
            raise RuntimeError(str(result.get("message") or result))
        return result

    return set_title


def _make_user_info(bot: MessengerBot):
    async def user_info(uid):
        session = _session(bot)
        if session is None:
            return {}
        from fbchat_v2._features._facebook import _get_user_info

        result = await _get_user_info.func(session, uid)
        if isinstance(result, dict) and not result.get("error"):
            return {
                "name": result.get("nameUser") or "",
                "firstName": result.get("firstName") or "",
            }
        return {}

    return user_info


def _target_value(tid):
    text = str(tid)
    return int(text) if text.isdigit() else text


async def _leave_group(bot: MessengerBot, tid) -> dict:
    """Remove the bot from a group: bridge RPC first, HTTP fallback second."""
    session = _session(bot)
    if session is None:
        raise RuntimeError("session not ready")
    bot_id = str(session.get("FacebookID") or "")
    listener = getattr(bot, "_listener", None)
    if listener is not None:
        try:
            actions = listener.actions
            await actions._call(
                "removeUserFromGroup",
                {"threadId": int(tid), "contactId": int(bot_id)},
            )
            return {"via": "bridge"}
        except Exception:
            pass
    from fbchat_v2._core._utils import formAll, post_form_json_async

    form = formAll(session, requireGraphql=False)
    form.update({"uid": bot_id, "tid": str(tid)})
    payload = await post_form_json_async(
        "https://www.facebook.com/chat/remove_participants",
        form,
        session["cookieFacebook"],
        strip_for_loop_prefix=True,
    )
    if isinstance(payload, dict) and payload.get("error"):
        raise RuntimeError(str(payload))
    return {"via": "http-fallback"}


def _is_self_event(event, bot_id: str) -> bool:
    if not bot_id:
        return False
    if event.sender_id and str(event.sender_id) == bot_id:
        return True
    jid_user = event.sender_jid.partition("@")[0].partition(":")[0]
    return bool(jid_user) and jid_user == bot_id


async def _pre_router(bot: MessengerBot, event) -> bool:
    """JS handleMessage preamble: activity, lock gate, dot, reply sessions.

    Runs for EVERY message event (the router only invokes middleware for
    matched routes, and bare replies match none). Returns True when the
    event was handled/dropped and must not reach the router.
    """
    if event.kind != "message":
        return False
    session = _session(bot)
    bot_id = str(session.get("FacebookID") or "") if session else ""
    is_self = _is_self_event(event, bot_id)

    if not is_self:
        engine_manager = getattr(bot, "_engine_manager", None)
        if engine_manager is not None:
            engine_manager.note_human_activity(event.target)
        lucifer_manager = getattr(bot, "_lucifer_manager", None)
        if lucifer_manager is not None:
            lucifer_manager.note_human_activity(event.target)
        control_state = getattr(bot, "_control_state", None)
        if control_state is not None:
            control_state.note_activity(event.target)

    registrar = getattr(bot, "_lucifer_registrar", None)
    sender_is_admin = bool(registrar and registrar.role_of(event) >= 2)
    if runtime.manual_locked and not sender_is_admin:
        return True

    if runtime.e2ee_dot_enabled and event.e2ee and not is_self:
        _spawn(bot.send_text(event.target, "."))

    if event.reply_to_id:
        registry = getattr(bot, "_replies", None)
        reply_session = (
            registry.dispatch(event.reply_to_id, event.sender_id, str(event.target))
            if registry is not None
            else None
        )
        if reply_session is not None:
            handler = (getattr(bot, "_reply_handlers", {}) or {}).get(
                reply_session["kind"]
            )
            if handler is not None:
                ctx = BotContext(bot=bot, event=event)
                await handler(ctx, reply_session)
                return True
    return False


async def _set_group_image(bot: MessengerBot, tid, data: bytes) -> dict:
    """Upload an image and set it as the group's picture (FCA flow)."""
    session = _session(bot)
    if session is None:
        raise RuntimeError("session not ready")
    import httpx

    from fbchat_v2._core._utils import (
        formAll,
        parse_cookie_string,
        parse_json_response,
        post_form_json_async,
    )

    cookies = parse_cookie_string(session["cookieFacebook"])
    async with httpx.AsyncClient(
        cookies=cookies, timeout=20, follow_redirects=True
    ) as client:
        response = await client.post(
            "https://upload.facebook.com/ajax/mercury/upload.php",
            data={"images_only": "true"},
            files={"attachment[]": ("image.jpg", data, "image/jpeg")},
        )
        response.raise_for_status()
        payload = parse_json_response(
            response.text, strip_for_loop_prefix=True
        )

    metadata = None
    if isinstance(payload, dict):
        inner = payload.get("payload") if isinstance(payload.get("payload"), dict) else payload
        metadata = (inner or {}).get("metadata") or payload.get("metadata")
    image_id = None
    if isinstance(metadata, list) and metadata and isinstance(metadata[0], dict):
        image_id = metadata[0].get("image_id") or metadata[0].get("fbid") or metadata[0].get("id")
    if not image_id:
        raise RuntimeError(f"upload returned no image_id: {str(payload)[:200]}")

    now_ms = int(time.time() * 1000)
    form = formAll(session, requireGraphql=False)
    form.update(
        {
            "client": "mercury",
            "action_type": "ma-type:log-message",
            "author": f"fbid:{session['FacebookID']}",
            "author_email": "",
            "ephemeral_ttl_mode": "0",
            "is_filtered_content": False,
            "is_filtered_content_account": False,
            "is_filtered_content_bh": False,
            "is_filtered_content_quasar": False,
            "is_filtered_content_invalid_app": False,
            "is_forward": False,
            "is_spoof_warning": False,
            "is_unread": False,
            "log_message_type": "log:thread-image",
            "manual_retry_cnt": "0",
            "message_id": now_ms,
            "offline_threading_id": now_ms,
            "source": "source:chat:web",
            "source_tags[0]": "source:chat",
            "status": "0",
            "thread_fbid": str(tid),
            "thread_id": str(tid),
            "thread_image_id": str(image_id),
            "timestamp": now_ms,
            "timestamp_absolute": "Today",
            "timestamp_relative": "Today",
            "timestamp_time_passed": "0",
        }
    )
    result = await post_form_json_async(
        "https://www.facebook.com/messaging/set_thread_image/",
        form,
        session["cookieFacebook"],
        strip_for_loop_prefix=True,
    )
    if isinstance(result, dict) and result.get("error"):
        raise RuntimeError(str(result))
    return {"via": "http"}


def _install_admin_delete_reaction(bot: MessengerBot) -> bool:
    """Unsend the reacted message when an admin reacts with a configured emoji."""
    settings = CONFIG["adminDeleteReaction"]
    if not settings["enabled"]:
        return False
    if not (ADMINS or SUPER_ADMINS or OWNER_ID or CONFIG.get("adminLevels")):
        print("[lucifer] adminDeleteReaction disabled: no privileged IDs configured", flush=True)
        return False
    emojis = frozenset(settings["emojis"])

    @bot.on_reaction()
    async def on_admin_reaction(ctx: BotContext) -> None:
        event = ctx.event
        if not event.emoji or event.emoji not in emojis:
            return
        registrar = getattr(bot, "_lucifer_registrar", None)
        if not registrar or registrar.role_of(event) < 2:
            return
        try:
            await ctx.unsend()
        except Exception as error:
            print(
                f"[lucifer] could not unsend message {event.message_id}: "
                f"{type(error).__name__}: {error}",
                flush=True,
            )
            return
        print(
            f"[lucifer] unsent message {event.message_id} "
            f"after admin reaction {event.emoji}",
            flush=True,
        )

    return True


def build_bot() -> MessengerBot | None:
    storage = open_storage()
    if storage is None:
        return None
    enable_e2ee = E2EE_ENABLED and _env_flag("ENABLE_E2EE", "1")
    if not MQTT_ENABLED and not enable_e2ee:
        raise SystemExit(
            "config: 'mqtt' is off and E2EE is unavailable - nothing to listen for."
        )
    runtime.e2ee_expected = enable_e2ee
    # Also react to commands sent by the bot's own account (useful when testing
    # from the same account, e.g. the E2EE "message yourself" chat).
    include_self = _env_flag("INCLUDE_SELF_EVENTS", "1")
    bot = MessengerBot(
        BOT_NAME,
        storage=storage,
        proxy=os.environ.get("FB_HTTP_PROXY") or None,
        enable_e2ee=enable_e2ee,
        binary_path=os.environ.get("FBCHAT_E2EE_BIN") or _local_bridge(),
        include_self_events=include_self,
    )

    auto_lock = (
        AutoLock((CONFIG.get("protection") or {}).get("autoLock"))
        if _env_flag("AUTO_LOCK", "1")
        else None
    )
    humanizer = (
        Humanizer(CONFIG.get("humanize") or {}, prefix=PREFIX)
        if _env_flag("HUMANIZE", "1")
        else None
    )
    bot._humanizer = humanizer  # type: ignore[attr-defined]
    bot._protection = PROTECTION  # type: ignore[attr-defined]

    # AddLock: group member-count keeper (fast bridge add + HTTP fallback).
    fast_adder = FastAdder(
        bridge_add=_make_bridge_add(bot), http_add=_make_http_add(bot)
    )
    bot._fast_adder = fast_adder  # type: ignore[attr-defined]
    bot._addlock_manager = None  # type: ignore[attr-defined]
    if (CONFIG.get("addLock") or {}).get("enabled", True):
        manager = AddLockManager(
            AddLockStore(DATA_DIR / "addlock.json"),
            add_fn=lambda uid, tid: fast_adder.add(uid, tid),
            membership_fn=_make_membership(bot),
        )
        bot._addlock_manager = manager  # type: ignore[attr-defined]
        _ADDLCOK_HOLDER["manager"] = manager
        _install_addlock_tap()

    bot._replies = ReplyRegistry()  # type: ignore[attr-defined]

    def _bot_id() -> str:
        return str((_session(bot) or {}).get("FacebookID") or "")

    control_state = ControlState(
        DATA_DIR / "cp-control-state.json",
        thread_info_fn=lambda tid: _thread_info(bot, tid),
        change_nickname_fn=_make_change_nickname(bot),
        user_info_fn=_make_user_info(bot),
        bot_id_fn=_bot_id,
    )
    bot._control_state = control_state  # type: ignore[attr-defined]

    group_locks = GroupLocks(
        thread_info_fn=lambda tid: _thread_info(bot, tid),
        set_title_fn=_make_set_title(bot),
        change_nickname_fn=_make_change_nickname(bot),
        bot_id_fn=_bot_id,
    )
    bot._group_locks = group_locks  # type: ignore[attr-defined]

    async def _engine_send(tid, text):
        if runtime.silent_mode:
            return {"suppressed": True}
        return await bot.send_text(_target_value(tid), text)

    async def _engine_typing(tid, text, is_group):
        if PROTECTION.is_sleeping():
            return
        target = _target_value(tid)
        try:
            await bot.send_typing(
                target,
                is_typing=True,
                is_group=bool(is_group),
                thread_type=2 if is_group else 1,
            )
        except Exception:
            return
        try:
            await asyncio.sleep(calc_typing_delay_ms(text) / 1000)
        finally:
            try:
                await bot.send_typing(
                    target,
                    is_typing=False,
                    is_group=bool(is_group),
                    thread_type=2 if is_group else 1,
                )
            except Exception:
                pass

    async def _engine_info(tid):
        info = await _thread_info(bot, tid)
        return {"is_group": info.get("is_group"), "name": info.get("name") or ""}

    engine_manager = EngineManager(
        DATA_DIR / "engine-state.json",
        send_fn=_engine_send,
        typing_fn=_engine_typing,
        leave_fn=lambda tid: _leave_group(bot, tid),
        thread_info_fn=_engine_info,
        admin_targets=sorted(ADMINS),
    )
    bot._engine_manager = engine_manager  # type: ignore[attr-defined]
    lucifer_manager = EngineManager(
        DATA_DIR / "lucifer-state.json",
        send_fn=_engine_send,
        typing_fn=_engine_typing,
        leave_fn=lambda tid: _leave_group(bot, tid),
        thread_info_fn=_engine_info,
        admin_targets=sorted(ADMINS),
    )
    bot._lucifer_manager = lucifer_manager  # type: ignore[attr-defined]
    bot._thread_info_fn = lambda tid: _thread_info(bot, tid)  # type: ignore[attr-defined]
    bot._set_title_fn = _make_set_title(bot)  # type: ignore[attr-defined]
    bot._change_nickname_fn = _make_change_nickname(bot)  # type: ignore[attr-defined]
    bot._leave_group_fn = lambda tid: _leave_group(bot, tid)  # type: ignore[attr-defined]
    bot._groupimg_store = GroupImageLockStore(DATA_DIR)  # type: ignore[attr-defined]
    bot._set_group_image_fn = lambda tid, data: _set_group_image(bot, tid, data)  # type: ignore[attr-defined]

    @bot.use
    async def gate_and_log(ctx: BotContext, call_next) -> None:
        event = ctx.event
        if not MQTT_ENABLED and not event.e2ee:
            return  # E2EE-only mode: ignore regular messages
        runtime.touch_event()
        sleeping = PROTECTION.is_sleeping()
        session = _session(bot)
        if session is not None:
            manager = getattr(bot, "_addlock_manager", None)
            if manager is not None and not manager.bot_id:
                manager.bot_id = str(session.get("FacebookID") or "")
            # Human-activity simulations (never during quiet hours).
            for activity in PROTECTION.due_activities():
                PROTECTION.mark_done(activity)
                if activity == "visit":
                    _spawn(_visit_notifications(session))
                elif activity == "ping":
                    _spawn(_ping_session(session))
            # ownerGuard on regular group messages, throttled per thread.
            if (
                event.kind == "message"
                and event.thread_type == 2
                and isinstance(event.target, int)
                and PROTECTION.should_ensure_owner(event.target)
            ):
                _spawn(_ensure_owner_admin(session, event.target))
        bot_id = str(session.get("FacebookID") or "") if session else ""
        # (Human activity / manual lock / e2ee-dot / reply sessions run in
        # _pre_router, before the router: middleware only runs for matched
        # routes, and bare replies match none.)
        if (
            auto_lock is not None
            and event.kind == "message"
            and event.text.startswith(PREFIX)
            and not auto_lock.check(event.sender_id or event.sender_jid)
        ):
            print(
                "[lucifer] auto-lock: ignoring command (flood guard)", flush=True
            )
            return
        if _env_flag("LOG_EVENTS", "1"):
            detail = (
                repr(event.text)
                if LOG_MESSAGE_CONTENT
                else f"text_len={len(event.text)}"
            )
            print(
                f"[event] kind={event.kind} e2ee={event.e2ee} "
                f"thread_type={event.thread_type} target={event.target} {detail}",
                flush=True,
            )
        if humanizer is not None and event.kind == "message":
            is_group, typing_thread_type = _typing_params(event)

            async def typing(state: bool) -> None:
                if sleeping:
                    print(
                        "[lucifer] typing suppressed (sleep hours)", flush=True
                    )
                    return
                try:
                    await bot.send_typing(
                        event.target,
                        is_typing=state,
                        is_group=is_group,
                        thread_type=typing_thread_type,
                    )
                except Exception as error:
                    print(
                        f"[lucifer] typing {'on' if state else 'off'} failed for "
                        f"{event.target}: {type(error).__name__}: {error}",
                        flush=True,
                    )

            if not await humanizer.process(event.text, event.target, typing=typing):
                return
        if runtime.silent_mode:
            original_send = bot.send_text

            async def suppressed_send(target, text, **kwargs):
                if runtime.silent_mode:
                    print(
                        f"[lucifer] silent: suppressed -> {target}: {str(text)[:80]!r}",
                        flush=True,
                    )
                    return {"suppressed": True}
                return await original_send(target, text, **kwargs)

            bot.send_text = suppressed_send
            try:
                await call_next()
            finally:
                bot.send_text = original_send
        else:
            await call_next()

    router = BotRouter()
    registrar = CommandRegistrar(router, prefix=PREFIX, admins=ADMINS)
    registrar.super_admins = SUPER_ADMINS
    registrar.owner_id = OWNER_ID
    raw_levels = CONFIG.get("adminLevels", {})
    registrar.admin_levels = {
        str(uid): int(level)
        for uid, level in (raw_levels.items() if isinstance(raw_levels, dict) else [])
        if str(uid).strip() and str(level).isdigit() and 1 <= int(level) <= 3
    }
    registrar.public_locked = bool((CONFIG.get("adminOnly") or {}).get("enable", False))
    registrar.disabled_commands = {
        str(name).strip().lower()
        for name in CONFIG.get("disabledCommands", [])
        if str(name).strip()
    }
    bot._lucifer_registrar = registrar  # type: ignore[attr-defined]
    bot._reply_handlers = registrar.reply_handlers  # type: ignore[attr-defined]

    def _add_bot_admin(uid: str) -> bool:
        uid = str(uid)
        try:
            data = (
                json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
                if CONFIG_PATH.is_file()
                else {}
            )
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        admins = data.get("admins") if isinstance(data.get("admins"), list) else []
        admins = [str(item) for item in admins]
        if uid not in admins:
            admins.append(uid)
        levels = data.get("adminLevels") if isinstance(data.get("adminLevels"), dict) else {}
        levels[uid] = 2
        data["admins"] = admins
        data["adminLevels"] = levels
        try:
            temporary = CONFIG_PATH.with_suffix(CONFIG_PATH.suffix + ".tmp")
            temporary.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, CONFIG_PATH)
        except OSError:
            return False
        CONFIG["admins"] = admins
        globals()["ADMINS"] = frozenset(admins)
        registrar.admins = frozenset(admins)
        registrar.admin_levels[uid] = 2
        CONFIG["adminLevels"] = levels
        return True

    bot._add_bot_admin = _add_bot_admin  # type: ignore[attr-defined]
    loaded = load_commands(registrar, bot)
    bot.include_router(router)

    original_dispatch = bot.router.dispatch

    async def _dispatch_with_pre_router(event, bot_arg, **kwargs):
        if await _pre_router(bot, event):
            return 1
        return await original_dispatch(event, bot_arg, **kwargs)

    bot.router.dispatch = _dispatch_with_pre_router  # type: ignore[attr-defined]

    reaction_delete = _install_admin_delete_reaction(bot)
    print(
        f"[lucifer] v{CONFIG.get('version', '?')} | bot={BOT_NAME} | "
        f"prefix={PREFIX!r} | e2ee={'on' if enable_e2ee else 'off'} | "
        f"mqtt={'on' if MQTT_ENABLED else 'off'} | "
        f"reaction-delete={'on' if reaction_delete else 'off'} | "
        f"commands: {', '.join(loaded) or '(none)'}",
        flush=True,
    )
    return bot


def _error_chain_text(exc: BaseException) -> str:
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        text = str(current).strip()
        if text:
            parts.append(text)
        current = current.__context__ or current.__cause__
    return "\n".join(parts)


def _e2ee_startup_failure(exc: BaseException) -> str | None:
    """Return the reason if this failure came from the E2EE bridge connect."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        text = str(current)
        if "connectE2EE" in text or "E2EE connect" in text:
            return text
        current = current.__context__ or current.__cause__
    return None


def _setup_logging() -> None:
    if not DEBUG_ERRORS:
        return
    logging.basicConfig(level=logging.DEBUG)
    logging.getLogger("fbchat").setLevel(logging.DEBUG)


def _install_console_capture() -> None:
    import builtins
    import re
    if getattr(builtins.print, "_lucifer_wrapped", False):
        return
    original = builtins.print
    def captured_print(*args, **kwargs):
        sep = kwargs.get("sep", " ")
        file = kwargs.get("file")
        if file is None:
            try:
                line = sep.join(str(arg) for arg in args)
                line = re.sub(r"(?i)(c_user|xs|datr|fr|sb)=([^;\s]+)", r"\1=[REDACTED]", line)
                level = "ERROR" if any(word in line.lower() for word in ("error", "failed", "exception", "traceback")) else "INFO"
                _dashboard_log(line, level)
            except Exception:
                pass
        return original(*args, **kwargs)
    captured_print._lucifer_wrapped = True
    builtins.print = captured_print


def _now_ms() -> int:
    return int(time.time() * 1000)


def _rss_mb() -> float:
    return runtime.rss_mb()


async def _watchdog_loop(bot: MessengerBot) -> None:
    """Periodically decide whether the process needs recovery."""
    settings = (CONFIG.get("protection") or {}).get("watchdog") or {}
    interval = max(10, int(settings.get("intervalSeconds", 60) or 60))
    config: dict[str, Any] = {}
    if settings.get("maxRssMb"):
        config["max_rss_mb"] = settings["maxRssMb"]
    if settings.get("memoryBreachLimit"):
        config["memory_breach_limit"] = settings["memoryBreachLimit"]
    if settings.get("maxEventLoopDelayMs"):
        config["max_event_loop_delay_ms"] = settings["maxEventLoopDelayMs"]
    if settings.get("eventLoopBreachLimit"):
        config["event_loop_breach_limit"] = settings["eventLoopBreachLimit"]
    if settings.get("listenerDownRestartMinutes"):
        config["listener_down_restart_ms"] = (
            settings["listenerDownRestartMinutes"] * 60_000
        )
    if settings.get("maxRestartsPerHour"):
        config["max_restarts_per_hour"] = settings["maxRestartsPerHour"]
    breaches = {"memory": 0, "loop": 0}
    e2ee_down_since = 0
    e2ee_recoveries = 0
    e2ee_warned = False
    listener_down_since = 0
    while True:
        started = time.monotonic()
        await asyncio.sleep(interval)
        lag_ms = max(
            0.0, (time.monotonic() - started - interval) * 1000
        )
        now = _now_ms()
        snap = bot.metrics.snapshot()
        connected = snap.connection_state == "connected"
        runtime.e2ee_connected = connected
        if connected:
            listener_down_since = 0
        else:
            listener_down_since = listener_down_since or now
        if connected and session_hold.read_hold(HOLD_PATH).record:
            session_hold.clear_hold(HOLD_PATH)
            print("[lucifer] session healthy - hold cleared", flush=True)
        if not connected and runtime.e2ee_expected:
            e2ee_down_since = e2ee_down_since or now
        else:
            e2ee_down_since = 0
            e2ee_recoveries = 0
            e2ee_warned = False
        state = {
            "now": now,
            "held": False,
            "restarting": False,
            "rss_mb": _rss_mb(),
            "memory_breaches": breaches["memory"],
            "event_loop_p99_ms": lag_ms,
            "event_loop_breaches": breaches["loop"],
            "restart_timestamps": runtime.restart_times,
            "unhandled_rejections": [],
            "listener": {
                "expected": True,
                "connected": connected,
                "started_at": runtime.started_at_ms,
                # Start the outage timer when transport actually reports
                # disconnected; idle chats must not count as dead listeners.
                "last_alive_at": listener_down_since
                or runtime.last_event_at_ms
                or runtime.started_at_ms,
            },
            "e2ee": {
                "expected": runtime.e2ee_expected,
                "connected": connected,
                "down_since": e2ee_down_since,
                "recoveries": e2ee_recoveries,
            },
        }
        decision = watchdog.decide(state, config)
        action = decision["action"]
        if action == "gc":
            breaches["memory"] += 1
            print(f"[lucifer] watchdog: {decision['detail']} - collecting garbage", flush=True)
            gc.collect()
        elif action == "warn":
            if decision["reason"] == "event_loop_lag":
                breaches["loop"] += 1
            print(f"[lucifer] watchdog warning: {decision['reason']}: {decision['detail']}", flush=True)
        elif action == "reconnect_e2ee":
            # fbchat-v2 owns the live E2EE transport lifecycle. There is no
            # public reconnect method here, so never pretend a reconnect ran.
            if not e2ee_warned:
                print(f"[lucifer] watchdog: E2EE transport is degraded; waiting for fbchat-v2 recovery ({decision['detail']})", flush=True)
                e2ee_warned = True
        elif action == "restart":
            print(
                f"[lucifer] watchdog: restarting ({decision['reason']}: {decision['detail']})",
                flush=True,
            )
            runtime.note_restart()
            os._exit(1)  # let the hosting platform restart the container
        else:
            breaches["memory"] = 0
            breaches["loop"] = 0


async def _restore_managers(bot: MessengerBot) -> None:
    """Restore persisted engine/control/lock state after login."""
    control_state = getattr(bot, "_control_state", None)
    group_locks = getattr(bot, "_group_locks", None)
    engine_manager = getattr(bot, "_engine_manager", None)
    lucifer_manager = getattr(bot, "_lucifer_manager", None)
    if control_state is not None:
        try:
            await control_state.restore()
        except Exception:
            pass
        if group_locks is not None:
            for tid, name in control_state.name_locks().items():
                try:
                    await group_locks.start_nm(tid, name)
                except Exception:
                    pass
    if engine_manager is not None:
        try:
            restored = await engine_manager.restore()
            if restored:
                print(f"[lucifer] restored {restored} engine(s)", flush=True)
        except Exception:
            pass
    if lucifer_manager is not None:
        try:
            restored = await lucifer_manager.restore()
            if restored:
                print(f"[lucifer] restored {restored} Lucifer automation(s)", flush=True)
        except Exception:
            pass


def _exit_after_session_upload(exit_code: int) -> None:
    if _INSTANCE_LOCK is not None:
        _INSTANCE_LOCK.release()
    os._exit(exit_code)


def _restart_after_session_upload() -> bool:
    if not session_hold.clear_hold(HOLD_PATH):
        _dashboard_log("Could not clear the old session hold after session upload", "ERROR")
        return False
    restart_enabled = os.environ.get("RESTART_ON_SESSION_UPLOAD", "0").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    print(
        "[lucifer] restarting after session replacement"
        if restart_enabled
        else "[lucifer] stopping after session replacement; restart the bot manually",
        flush=True,
    )
    timer = threading.Timer(2.5, _exit_after_session_upload, args=(1 if restart_enabled else 0,))
    timer.daemon = True
    timer.start()
    return restart_enabled


async def _run_bot() -> None:
    bot = build_bot()
    if bot is None:
        start_dashboard(
            None, CONFIG, session_restart_callback=_restart_after_session_upload
        )
        print(
            "[lucifer] dashboard running in demo mode - add appstate.json "
            "to connect a real Messenger account",
            flush=True,
        )
        await asyncio.Event().wait()
        return
    start_dashboard(
        bot, CONFIG, session_restart_callback=_restart_after_session_upload
    )
    _attach_addlock_loop(bot)
    await _restore_managers(bot)
    monitor = asyncio.create_task(_watchdog_loop(bot))
    try:
        try:
            await bot.run()
        except BotError as exc:
            failure = resilience.classify_failure(_error_chain_text(exc))
            if failure.hold:
                record = session_hold.begin_hold(
                    HOLD_PATH,
                    reason=failure.code or failure.kind,
                    detail=failure.message,
                )
                print(
                    f"[lucifer] session hold: {session_hold.describe_hold(record)}",
                    flush=True,
                )
                print(
                    "[lucifer] stopping instead of reconnecting (protects the "
                    "account from a checkpoint loop); delete "
                    f"{HOLD_PATH} once the session is fixed",
                    flush=True,
                )
                raise SystemExit(1) from None
            reason = _e2ee_startup_failure(exc)
            if (
                reason is None
                or not E2EE_ENABLED
                or not _env_flag("ENABLE_E2EE", "1")
                or not _env_flag("E2EE_FALLBACK", "0")
                or not MQTT_ENABLED  # E2EE-only mode has nothing to fall back to
            ):
                raise
            first_line = reason.strip().splitlines()[0][:300]
            print(f"[lucifer] E2EE unavailable: {first_line}", flush=True)
            print(
                "[lucifer] retrying without E2EE - regular Messenger chats still "
                "work (set E2EE_FALLBACK=0 to exit instead)",
                flush=True,
            )
            os.environ["ENABLE_E2EE"] = "0"
            monitor.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await monitor
            bot = build_bot()
            _attach_addlock_loop(bot)
            monitor = asyncio.create_task(_watchdog_loop(bot))
            await bot.run()
    finally:
        monitor.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await monitor
        for task in list(_BACKGROUND_TASKS):
            task.cancel()
        if _BACKGROUND_TASKS:
            await asyncio.gather(*_BACKGROUND_TASKS, return_exceptions=True)


async def main() -> None:
    global _INSTANCE_LOCK
    _install_console_capture()
    _setup_logging()
    try:
        lock = instance_lock.acquire(STATE_DIR / "instance.lock")
    except instance_lock.InstanceLockError as error:
        print(f"[lucifer] {error}", flush=True)
        raise SystemExit(1) from None
    _INSTANCE_LOCK = lock
    try:
        hold = session_hold.read_hold(HOLD_PATH)
        if hold.active:
            print(
                f"[lucifer] session hold active: {session_hold.describe_hold(hold.record)}",
                flush=True,
            )
            print(
                "[lucifer] dashboard-only mode - replace the session from the dashboard "
                "or clear the hold after fixing the session",
                flush=True,
            )
            start_dashboard(
                None, CONFIG, session_restart_callback=_restart_after_session_upload
            )
            await asyncio.Event().wait()
        await _run_bot()
    finally:
        lock.release()
        _INSTANCE_LOCK = None


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except SystemExit:
        raise
    except Exception as error:
        entry = None
        try:
            entry = crash_fingerprints.record_crash(error, store_path=CRASH_STORE)
        except Exception:
            pass
        if entry is not None:
            print(
                f"[lucifer] crash recorded: {entry['errorType']}: "
                f"{entry['errorMsg']} (seen {entry['count']}x, "
                f"store: {CRASH_STORE})",
                flush=True,
            )
        raise
