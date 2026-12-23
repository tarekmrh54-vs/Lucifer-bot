"""CP control state: nickname locks, name locks, nickname protection.

Ported from the old ZAO ``cpControlState.js`` (minus the periodic motors,
which only the webpanel used). All Facebook access is injected:

  - ``thread_info_fn(tid)`` -> {"participants": [...], "nicknames": {uid: nick}}
  - ``change_nickname_fn(tid, uid, nickname)``
  - ``user_info_fn(uid)`` -> {"name": ...} (for {name} templates, optional)
  - ``bot_id_fn()`` -> bot user id

State persists to a JSON file (atomic write + best-effort hardening).
Enforcement loops run as asyncio tasks; each loop is generation-guarded so a
replaced state can never write again.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from .security import harden_file

ThreadInfoFn = Callable[[str], Awaitable[dict]]
ChangeNicknameFn = Callable[[str, str, str], Awaitable[Any]]
UserInfoFn = Callable[[str], Awaitable[dict]]


class ControlState:
    def __init__(
        self,
        path: Path,
        *,
        thread_info_fn: ThreadInfoFn,
        change_nickname_fn: ChangeNicknameFn,
        user_info_fn: UserInfoFn | None = None,
        bot_id_fn: Callable[[], str] | None = None,
        now_fn: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        nick_lock_bot_seconds: float = 60,
        nick_lock_all_seconds: float = 300,
        protection_seconds: float = 30,
    ) -> None:
        self.path = Path(path)
        self._info = thread_info_fn
        self._change = change_nickname_fn
        self._user_info = user_info_fn
        self._bot_id = bot_id_fn or (lambda: "")
        self._now = now_fn
        self._sleep = sleep
        self._bot_interval = nick_lock_bot_seconds
        self._all_interval = nick_lock_all_seconds
        self._protection_interval = protection_seconds

        self._name_locks: dict[str, str] = {}
        self._nickname_locks: dict[str, dict[str, Any]] = {}
        self._protection: dict[str, dict[str, Any]] = {}
        self._activity: dict[str, float] = {}
        self._tasks: dict[tuple[str, str], asyncio.Task] = {}
        self._load()

    # -- persistence ---------------------------------------------------------
    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for tid, name in (data.get("nameLocks") or {}).items():
            if str(name).strip():
                self._name_locks[str(tid)] = str(name).strip()
        for tid, value in (data.get("nicknameLocks") or {}).items():
            if (
                isinstance(value, dict)
                and value.get("scope") in ("bot", "all")
                and str(value.get("nickname") or "").strip()
            ):
                self._nickname_locks[str(tid)] = {
                    "scope": value["scope"],
                    "nickname": str(value["nickname"]).strip(),
                    "generation": 1,
                    "enforcing": False,
                }
        for tid, value in (data.get("nicknameProtection") or {}).items():
            if isinstance(value, dict) and isinstance(value.get("nicknames"), dict):
                self._protection[str(tid)] = {
                    "nicknames": {
                        str(k): str(v) for k, v in value["nicknames"].items()
                    },
                    "generation": 1,
                    "enforcing": False,
                }

    def _persist(self) -> None:
        data = {
            "nameLocks": dict(self._name_locks),
            "nicknameLocks": {
                tid: {"scope": lock["scope"], "nickname": lock["nickname"]}
                for tid, lock in self._nickname_locks.items()
            },
            "nicknameProtection": {
                tid: {"nicknames": dict(state["nicknames"])}
                for tid, state in self._protection.items()
            },
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(self.path.suffix + ".tmp")
            temporary.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, self.path)
            harden_file(self.path)
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    # -- name locks ------------------------------------------------------------
    def set_name_lock(self, tid: str, name: str) -> str:
        value = str(name or "").strip()
        if not value:
            raise ValueError("Group name is required")
        self._name_locks[str(tid)] = value
        self._persist()
        return value

    def stop_name_lock(self, tid: str) -> bool:
        had = self._name_locks.pop(str(tid), None) is not None
        if had:
            self._persist()
        return had

    def get_name_lock(self, tid: str) -> str | None:
        return self._name_locks.get(str(tid))

    def name_locks(self) -> dict[str, str]:
        return dict(self._name_locks)

    # -- activity ---------------------------------------------------------------
    def note_activity(self, tid: str) -> None:
        self._activity[str(tid)] = self._now()

    # -- loops ------------------------------------------------------------------
    def _spawn_loop(self, key: tuple[str, str], coro_factory, interval: float) -> None:
        self._cancel_loop(key)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _run() -> None:
            while True:
                await self._sleep(interval)
                try:
                    await coro_factory()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass

        task = loop.create_task(_run())
        self._tasks[key] = task
        task.add_done_callback(lambda _t, k=key: self._tasks.pop(k, None))

    def _cancel_loop(self, key: tuple[str, str]) -> None:
        task = self._tasks.pop(key, None)
        if task is not None:
            task.cancel()

    # -- nickname locks -----------------------------------------------------------
    async def set_nickname_lock(self, tid: str, scope: str, nickname: str) -> dict:
        key = str(tid)
        if scope not in ("bot", "all"):
            raise ValueError("Invalid nickname lock scope")
        value = str(nickname or "").strip()
        if not value:
            raise ValueError("Nickname is required")
        await self._info(key)  # validate the thread exists (JS parity)
        self.stop_nickname_lock(key)
        state: dict[str, Any] = {
            "scope": scope,
            "nickname": value,
            "generation": 1,
            "enforcing": False,
        }
        self._nickname_locks[key] = state
        try:
            await self.enforce_nickname_lock(key)
        except Exception:
            pass
        interval = self._bot_interval if scope == "bot" else self._all_interval
        self._spawn_loop(
            ("nicklock", key),
            lambda: self.enforce_nickname_lock(key),
            interval,
        )
        self._persist()
        return state

    def stop_nickname_lock(self, tid: str) -> bool:
        key = str(tid)
        if key not in self._nickname_locks:
            return False
        self._cancel_loop(("nicklock", key))
        del self._nickname_locks[key]
        self._persist()
        return True

    def _render(self, template: str, *, name: str, index: int, uid: str) -> str:
        return (
            template.replace("{name}", name)
            .replace("{index}", str(index))
            .replace("{id}", uid)
        )

    async def enforce_nickname_lock(self, tid: str) -> None:
        key = str(tid)
        state = self._nickname_locks.get(key)
        if state is None or state.get("enforcing"):
            return
        state["enforcing"] = True
        try:
            if state["scope"] == "bot":
                bot_id = str(self._bot_id() or "")
                if not bot_id:
                    return
                info = await self._info(key)
                live = info.get("nicknames") or {}
                if str((live or {}).get(bot_id) or "") == state["nickname"]:
                    return
                await self._change(key, bot_id, state["nickname"])
                return

            info = await self._info(key)
            participants = [
                str(uid) for uid in (info.get("participants") or []) if str(uid)
            ]
            participants = list(dict.fromkeys(participants))
            live = info.get("nicknames") or {}
            names: dict[str, str] = {}
            if "{name}" in state["nickname"] and self._user_info is not None:
                for uid in participants:
                    try:
                        profile = await self._user_info(uid)
                    except Exception:
                        profile = {}
                    names[uid] = str(
                        (profile or {}).get("name")
                        or (profile or {}).get("firstName")
                        or uid
                    )
            for index, uid in enumerate(participants):
                if self._nickname_locks.get(key) is not state:
                    return
                nickname = self._render(
                    state["nickname"],
                    name=names.get(uid, uid),
                    index=index + 1,
                    uid=uid,
                )
                if str((live or {}).get(uid) or "") == nickname:
                    continue
                try:
                    await self._change(key, uid, nickname)
                except Exception:
                    pass
                if index + 1 < len(participants):
                    await self._sleep(1)
        finally:
            state["enforcing"] = False

    # -- nickname protection ------------------------------------------------------
    async def set_nickname_protection(self, tid: str) -> int:
        key = str(tid)
        info = await self._info(key)
        snapshot = {
            str(uid): str(nick)
            for uid, nick in (info.get("nicknames") or {}).items()
        }
        previous = self._protection.get(key)
        generation = (previous or {}).get("generation", 0) + 1
        self._cancel_loop(("protection", key))
        self._protection[key] = {
            "nicknames": snapshot,
            "generation": generation,
            "enforcing": False,
        }
        self._spawn_loop(
            ("protection", key),
            lambda: self.enforce_protection(key),
            self._protection_interval,
        )
        self._persist()
        return len(snapshot)

    def stop_nickname_protection(self, tid: str) -> bool:
        key = str(tid)
        if key not in self._protection:
            return False
        self._cancel_loop(("protection", key))
        del self._protection[key]
        self._persist()
        return True

    async def enforce_protection(self, tid: str) -> None:
        key = str(tid)
        state = self._protection.get(key)
        if state is None or state.get("enforcing"):
            return
        state["enforcing"] = True
        try:
            info = await self._info(key)
            live = info.get("nicknames") or {}
            for uid, expected in list(state["nicknames"].items()):
                if self._protection.get(key) is not state:
                    return
                if str((live or {}).get(uid) or "") != expected:
                    try:
                        await self._change(key, uid, expected)
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            state["enforcing"] = False

    # -- status / lifecycle ---------------------------------------------------------
    def get_status(self, tid: str) -> dict:
        key = str(tid)
        lock = self._nickname_locks.get(key)
        return {
            "nicknameLock": (
                {"scope": lock["scope"], "nickname": lock["nickname"]} if lock else None
            ),
            "nicknameProtection": key in self._protection,
            "nameLock": self._name_locks.get(key),
        }

    async def restore(self) -> None:
        """Restart enforcement loops for persisted locks (call after login)."""
        for tid, lock in list(self._nickname_locks.items()):
            interval = self._bot_interval if lock["scope"] == "bot" else self._all_interval
            self._spawn_loop(
                ("nicklock", tid),
                lambda tid=tid: self.enforce_nickname_lock(tid),
                interval,
            )
            try:
                await self.enforce_nickname_lock(tid)
            except Exception:
                pass
        for tid in list(self._protection):
            self._spawn_loop(
                ("protection", tid),
                lambda tid=tid: self.enforce_protection(tid),
                self._protection_interval,
            )

    def stop_all(self) -> None:
        for key in list(self._tasks):
            self._cancel_loop(key)
