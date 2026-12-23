"""Group locks: name lock, nicknames cycler and DM nickname lock.

Ported from the old ZAO handler (``startNMLock``, ``startNicknames``,
``startDNNickLock``). Enforcement runs as asyncio poll loops because
fbchat-v2 has no normalized thread-name/nickname change events:

  - NM polls the group name every ``nm_poll_seconds`` and restores it.
  - Nicknames sets one random member's nickname per interval.
  - DM nick lock applies one nickname to every participant and polls to
    restore it if changed; stopping restores the originals we observed.

All Facebook access is injected (thread_info_fn returns
{"name", "is_group", "participants", "nicknames"}).
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from typing import Any

ThreadInfoFn = Callable[[str], Awaitable[dict]]
SetTitleFn = Callable[[str, str], Awaitable[Any]]
ChangeNicknameFn = Callable[[str, str, str], Awaitable[Any]]

MIN_NICKNAME_INTERVAL_MS = 30_000


class GroupLocks:
    def __init__(
        self,
        *,
        thread_info_fn: ThreadInfoFn,
        set_title_fn: SetTitleFn,
        change_nickname_fn: ChangeNicknameFn,
        bot_id_fn: Callable[[], str] | None = None,
        now_fn: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        random_fn: Callable[[], float] | None = None,
        nm_poll_seconds: float = 30,
        dm_poll_seconds: float = 30,
    ) -> None:
        self._info = thread_info_fn
        self._set_title = set_title_fn
        self._change = change_nickname_fn
        self._bot_id = bot_id_fn or (lambda: "")
        self._now = now_fn
        self._sleep = sleep
        self._random = random_fn or random.random
        self._nm_poll = nm_poll_seconds
        self._dm_poll = dm_poll_seconds

        self._nm: dict[str, dict[str, Any]] = {}
        self._nicknames: dict[str, dict[str, Any]] = {}
        self._dm_locks: dict[str, dict[str, Any]] = {}
        self._tasks: dict[tuple[str, str], asyncio.Task] = {}

    # -- loop plumbing ---------------------------------------------------------
    def _spawn(self, key: tuple[str, str], factory, interval: float) -> None:
        self._cancel(key)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _run() -> None:
            while True:
                await self._sleep(interval)
                try:
                    await factory()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass

        task = loop.create_task(_run())
        self._tasks[key] = task
        task.add_done_callback(lambda _t, k=key: self._tasks.pop(k, None))

    def _cancel(self, key: tuple[str, str]) -> None:
        task = self._tasks.pop(key, None)
        if task is not None:
            task.cancel()

    # -- name lock ---------------------------------------------------------------
    async def start_nm(self, tid: str, name: str) -> dict:
        key = str(tid)
        state = {"enabled": True, "groupName": str(name), "threadID": key}
        self._nm[key] = state
        self._spawn(("nm", key), lambda: self.check_nm(key), self._nm_poll)
        return state

    def stop_nm(self, tid: str) -> bool:
        key = str(tid)
        if key not in self._nm:
            return False
        self._cancel(("nm", key))
        del self._nm[key]
        return True

    def nm_state(self, tid: str) -> dict | None:
        state = self._nm.get(str(tid))
        return dict(state) if state else None

    async def check_nm(self, tid: str) -> None:
        key = str(tid)
        state = self._nm.get(key)
        if not state or not state.get("enabled"):
            return
        info = await self._info(key)
        if self._nm.get(key) is not state:
            return
        if str(info.get("name") or "") != state["groupName"]:
            await self._set_title(key, state["groupName"])

    # -- nicknames cycler ------------------------------------------------------------
    async def start_nicknames(self, tid: str, nickname: str, interval_ms: int) -> dict:
        key = str(tid)
        state = {
            "enabled": True,
            "nickname": str(nickname),
            "threadID": key,
            "changing": False,
            "interval_ms": max(MIN_NICKNAME_INTERVAL_MS, int(interval_ms or 0) or 30_000),
        }
        self._nicknames[key] = state
        await self.change_one_nickname(key)
        if self._nicknames.get(key) is state and state["enabled"]:
            self._spawn(
                ("nicknames", key),
                lambda: self.change_one_nickname(key),
                state["interval_ms"] / 1000,
            )
        return state

    def stop_nicknames(self, tid: str) -> bool:
        key = str(tid)
        if key not in self._nicknames:
            return False
        self._cancel(("nicknames", key))
        del self._nicknames[key]
        return True

    def nicknames_state(self, tid: str) -> dict | None:
        state = self._nicknames.get(str(tid))
        return dict(state) if state else None

    def ensure_nicknames_state(self, tid: str) -> dict:
        """Return the per-thread nicknames state, creating a disabled one."""
        key = str(tid)
        state = self._nicknames.get(key)
        if state is None:
            state = {
                "enabled": False,
                "nickname": None,
                "threadID": key,
                "changing": False,
                "interval_ms": 30_000,
            }
            self._nicknames[key] = state
        return state

    async def change_one_nickname(self, tid: str) -> None:
        key = str(tid)
        state = self._nicknames.get(key)
        if not state or not state.get("enabled") or state.get("changing"):
            return
        state["changing"] = True
        try:
            info = await self._info(key)
            if self._nicknames.get(key) is not state or not state.get("enabled"):
                return
            bot_id = str(self._bot_id() or "")
            live = info.get("nicknames") or {}
            eligible = [
                str(uid)
                for uid in (info.get("participants") or [])
                if str(uid) != bot_id
                and str((live or {}).get(str(uid)) or "") != state["nickname"]
            ]
            if not eligible:
                return
            index = min(len(eligible) - 1, int(self._random() * len(eligible)))
            await self._change(key, eligible[index], state["nickname"])
        except Exception:
            pass
        finally:
            state["changing"] = False

    # -- DM nickname lock --------------------------------------------------------------
    async def start_dm_nick_lock(self, tid: str, nickname: str | None = None) -> dict:
        key = str(tid)
        if key in self._dm_locks:
            await self.stop_dm_nick_lock(key)
        info = await self._info(key)
        if info.get("is_group") is True:
            raise ValueError(
                "DM nickname lock can only be used in private conversations."
            )
        bot_id = str(self._bot_id() or "")
        participants = list(
            dict.fromkeys(str(uid) for uid in (info.get("participants") or []) if str(uid))
        )
        others = [uid for uid in participants if uid != bot_id]
        if not others:
            raise ValueError("DM nickname lock requires at least one participant.")
        live = info.get("nicknames") or {}
        originals = {uid: str((live or {}).get(uid) or "") for uid in participants}
        existing = next(
            (str((live or {}).get(uid) or "").strip() for uid in others if str((live or {}).get(uid) or "").strip()),
            "",
        )
        supplied = str(nickname or "").strip()
        target_nick = supplied or existing
        if not target_nick:
            raise ValueError(
                "No custom nickname is set. Provide a nickname to lock, or set one first."
            )

        failure = False
        for uid in participants:
            try:
                await self._change(key, uid, target_nick)
            except Exception:
                failure = True
        if failure:
            for uid, original in originals.items():
                try:
                    await self._change(key, uid, original)
                except Exception:
                    pass
            raise ValueError(
                "Could not apply the DM nickname to every participant; "
                "original nicknames were restored where possible."
            )

        state = {
            "enabled": True,
            "threadID": key,
            "targetID": others[0],
            "nickname": target_nick,
            "originals": originals,
        }
        self._dm_locks[key] = state
        self._spawn(
            ("dmnick", key), lambda: self.check_dm_nick_lock(key), self._dm_poll
        )
        return {
            "nickname": target_nick,
            "threadID": key,
            "userID": others[0],
        }

    def dm_nick_state(self, tid: str) -> dict | None:
        state = self._dm_locks.get(str(tid))
        return dict(state) if state else None

    async def check_dm_nick_lock(self, tid: str) -> None:
        key = str(tid)
        state = self._dm_locks.get(key)
        if not state or not state.get("enabled"):
            return
        info = await self._info(key)
        if self._dm_locks.get(key) is not state:
            return
        live = info.get("nicknames") or {}
        for uid, original in list(state["originals"].items()):
            if str((live or {}).get(uid) or "") != state["nickname"]:
                try:
                    await self._change(key, uid, state["nickname"])
                except Exception:
                    pass

    async def stop_dm_nick_lock(self, tid: str) -> bool:
        key = str(tid)
        state = self._dm_locks.get(key)
        if not state:
            return False
        self._cancel(("dmnick", key))
        for uid, original in list(state["originals"].items()):
            try:
                await self._change(key, uid, original)
            except Exception:
                pass
        if self._dm_locks.get(key) is state:
            del self._dm_locks[key]
        return True
