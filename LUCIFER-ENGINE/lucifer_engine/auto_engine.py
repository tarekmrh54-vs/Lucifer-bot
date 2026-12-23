"""Automated-message engine (the old handler's engine).

Ported from ``handler.js`` engine + ``engine.js`` command parsing:

  - start sends the message immediately, then ticks on an interval
  - after ENGINE_MAX_CONSECUTIVE automated sends without a human reply the
    engine pauses and arms the 16-minute silence watchdog
  - a human message resumes it; 10 minutes of pause silence reports to admins
  - at 16 minutes of silence: finale message, admin report, leave (groups)
  - silent-mode suppressed sends neither count nor leave
  - state persists to disk and restores across restarts (downtime does not
    count against the silence window)
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ENGINE_MAX_CONSECUTIVE = 1
ENGINE_SILENCE_MS = 16 * 60 * 1000
ENGINE_MAX_SEND_FAILURES = 5
TEN_MINUTE_REPORT_MS = 10 * 60 * 1000
MAX_CONSECUTIVE_LIMIT = 10

MIN_INTERVAL_MS = 5 * 1000
MAX_INTERVAL_MS = 24 * 60 * 60 * 1000
DEFAULT_RANDOM_MIN_MS = 20 * 1000
DEFAULT_RANDOM_MAX_MS = 9 * 60 * 1000

_ON_WORDS = {"on", "start", "تفعيل", "تشغيل", "enable"}
_OFF_WORDS = {"off", "stop", "تعطيل", "ايقاف", "disable"}

SendFn = Callable[[str, str], Awaitable[Any]]
TypingFn = Callable[[str, str], Awaitable[Any]]
LeaveFn = Callable[[str], Awaitable[Any]]
ThreadInfoFn = Callable[[str], Awaitable[dict]]


def parse_duration_ms(token: object) -> int | None:
    """JS parseTime: an integer followed by s/m/h."""
    match = re.match(r"^(\d+)([smh])$", str(token or "").strip())
    if not match:
        return None
    value = int(match.group(1))
    unit = match.group(2)
    ms = value * (60000 if unit == "m" else 3600000 if unit == "h" else 1000)
    if ms <= 0 or ms > 2_147_483_647:
        return None
    return ms


def _parse_raw_flags(text: str) -> dict[str, str]:
    flags: dict[str, str] = {}
    pattern = re.compile(r"(?:^|\s)-(t|m|f)(?=\s|$)\s*", re.I)
    matches = list(pattern.finditer(text))
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        flags[match.group(1).lower()] = text[start:end]
    return flags


def parse_engine_args(raw: object, prefix: str = ".") -> dict:
    """Parse an engine command body (everything after the command name)."""
    joined = str(raw or "").strip()
    if not joined:
        return {"action": "status"}
    lower = joined.lower()
    if lower in _OFF_WORDS:
        return {"action": "off"}
    if lower in _ON_WORDS:
        return {"action": "on", "config": None, "message": None}

    rest = joined
    first = rest.split()[0].lower()
    if first in _ON_WORDS:
        rest = rest[len(first) :].lstrip()
    elif first in _OFF_WORDS:
        return {"action": "off"}

    rest = re.sub(r"^t(?=\s)", "-t", rest, flags=re.I)
    flags = _parse_raw_flags(rest)

    mode = "fixed"
    fixed_ms = min_ms = max_ms = None
    if flags.get("t"):
        parts = flags["t"].strip().split()
        if parts and parts[0].lower() in ("r", "random"):
            mode = "random"
            if len(parts) == 1:
                min_ms, max_ms = DEFAULT_RANDOM_MIN_MS, DEFAULT_RANDOM_MAX_MS
            else:
                range_text = "".join(parts[1:])
                if "-" in range_text:
                    low_text, high_text = range_text.split("-", 1)
                    low_ms = parse_duration_ms(low_text)
                    high_ms = parse_duration_ms(high_text)
                    if low_ms is None or high_ms is None:
                        return {"action": "on", "error": "Invalid duration in range. Use like 60s-3m."}
                    if low_ms > high_ms:
                        return {"action": "on", "error": "Range min must be <= max."}
                    min_ms, max_ms = low_ms, high_ms
                elif range_text:
                    single = parse_duration_ms(range_text)
                    if single is None:
                        return {"action": "on", "error": "Invalid duration."}
                    min_ms = max_ms = single
                else:
                    min_ms, max_ms = DEFAULT_RANDOM_MIN_MS, DEFAULT_RANDOM_MAX_MS
            if (
                min_ms < MIN_INTERVAL_MS
                or max_ms < min_ms
                or max_ms > MAX_INTERVAL_MS
            ):
                return {
                    "action": "on",
                    "error": "Random range must be between 5s and 24h, with min <= max.",
                }
        else:
            fixed_ms = parse_duration_ms("".join(parts))
            if fixed_ms is None:
                return {"action": "on", "error": "Invalid duration. Use like 60s, 1m, 2h."}
            if fixed_ms < MIN_INTERVAL_MS:
                return {"action": "on", "error": "Duration must be at least 5s."}
            if fixed_ms > MAX_INTERVAL_MS:
                return {"action": "on", "error": "Duration must be at most 24h."}
            mode = "fixed"

    message = flags.get("m")
    message = message.strip(" \t\r\n") if message is not None else None
    finale = flags.get("f")
    finale = finale.strip(" \t\r\n") if finale is not None else None

    if not message:
        return {
            "action": "on",
            "error": f"Missing -m (engine message). Example: {prefix}engine on -t r -m hi!",
        }
    if not flags.get("t"):
        return {
            "action": "on",
            "error": f"Missing -t (time). Example: {prefix}engine on -t 60s -m hi!",
        }

    config = {
        "mode": mode,
        "fixedMs": fixed_ms,
        "minMs": min_ms,
        "maxMs": max_ms,
        "finale": finale or None,
    }
    return {"action": "on", "config": config, "message": message}


def direct_engine_raw_text(text: object, prefix: str = ".") -> str:
    """Recover the raw argument text (multiline-safe) from a full message."""
    body = str(text or "")
    stripped = body[len(prefix) :] if body.startswith(prefix) else body
    parts = stripped.split(None, 1)
    return parts[1] if len(parts) > 1 else ""


def format_delay(ms: float) -> str:
    ms = int(ms)
    if ms < 1000:
        return f"{ms}ms"
    if ms < 60_000:
        return f"{ms // 1000}s"
    if ms < 3_600_000:
        minutes, seconds = divmod(ms // 1000, 60)
        return f"{minutes}m {seconds}s" if seconds else f"{minutes}m"
    hours, rem = divmod(ms // 1000, 3600)
    minutes = rem // 60
    return f"{hours}h {minutes}m" if minutes else f"{hours}h"


def status_delay(state: dict) -> str:
    if state.get("mode") == "random":
        return f"{format_delay(state.get('minMs') or 0)}-{format_delay(state.get('maxMs') or 0)} (random)"
    return format_delay(state.get("intervalMs") or state.get("fixedMs") or 60_000)


def calc_typing_delay_ms(text: str, random_fn: Callable[[], float] | None = None) -> int:
    """Human-like compose delay for an automated message."""
    rand = random_fn or random.random
    clean = re.sub(r"<[^>]*>", "", str(text or "")).strip()
    if not clean:
        return 600
    wpm = 170 + int(rand() * 91)
    chars_per_second = (wpm * 5) / 60
    base = (len(clean) / chars_per_second) * 1000
    punctuation = len(re.findall(r"[,.!?،؛:]", clean)) * 90
    lines = clean.count("\n") * 180
    jitter = (rand() - 0.5) * min(900, 250 + len(clean) * 8)
    return int(min(10_000, max(700, base + punctuation + lines + jitter)))


def _cairo_time(ms: int) -> str:
    moment = datetime.fromtimestamp(ms / 1000, timezone.utc)
    try:
        return moment.astimezone(ZoneInfo("Africa/Cairo")).strftime(
            "%Y-%m-%d %H:%M:%S"
        ) + " (Cairo)"
    except Exception:
        return moment.strftime("%Y-%m-%d %H:%M:%S UTC")


def _consecutive_limit(value: object) -> int:
    try:
        limit = int(value)
    except (TypeError, ValueError):
        return ENGINE_MAX_CONSECUTIVE
    return min(MAX_CONSECUTIVE_LIMIT, max(1, limit))


class EngineManager:
    def __init__(
        self,
        state_path: Path,
        *,
        send_fn: SendFn,
        typing_fn: TypingFn | None = None,
        leave_fn: LeaveFn | None = None,
        thread_info_fn: ThreadInfoFn | None = None,
        admin_targets=(),
        now_fn: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        random_fn: Callable[[], float] | None = None,
        silence_ms: int = ENGINE_SILENCE_MS,
        ten_minute_ms: int = TEN_MINUTE_REPORT_MS,
        finale_retry_ms: int = 60_000,
        finale_leave_delay_ms: int = 1500,
    ) -> None:
        self.path = Path(state_path)
        self._send = send_fn
        self._typing = typing_fn
        self._leave = leave_fn
        self._info = thread_info_fn
        self._admins = [str(target) for target in admin_targets if str(target)]
        self._now = now_fn
        self._sleep = sleep
        self._random = random_fn or random.random
        self.silence_ms = silence_ms
        self.ten_minute_ms = ten_minute_ms
        self.finale_retry_ms = finale_retry_ms
        self.finale_leave_delay_ms = finale_leave_delay_ms

        self._states: dict[str, dict[str, Any]] = {}
        self._tasks: dict[tuple[str, str], asyncio.Task] = {}

    def _now_ms(self) -> int:
        return int(self._now() * 1000)

    # -- persistence ------------------------------------------------------------
    def _persist(self) -> None:
        snapshot = {}
        for tid, state in self._states.items():
            if not state.get("enabled") or state.get("leaving") or not state.get("message"):
                continue
            snapshot[tid] = {
                "enabled": True,
                "message": state["message"],
                "finale": state.get("finale"),
                "mode": state.get("mode") or "fixed",
                "fixedMs": state.get("fixedMs"),
                "minMs": state.get("minMs"),
                "maxMs": state.get("maxMs"),
                "intervalMs": state.get("intervalMs"),
                "lastActivity": state.get("lastActivity"),
                "consecutive": state.get("consecutive") or 0,
                "consecutiveLimit": state.get("consecutiveLimit")
                or ENGINE_MAX_CONSECUTIVE,
                "leaveOnFinaleFailure": bool(state.get("leaveOnFinaleFailure")),
                "paused": bool(state.get("paused")),
                "pausedAt": state.get("pausedAt"),
                "isGroup": state.get("isGroup"),
            }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(self.path.suffix + ".tmp")
            temporary.write_text(
                json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, self.path)
        except OSError:
            pass

    async def restore(self) -> int:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return 0
        if not isinstance(data, dict):
            return 0
        restored = 0
        now = self._now_ms()
        for tid, saved in data.items():
            if not isinstance(saved, dict) or not saved.get("enabled") or not saved.get("message"):
                continue
            state = {
                "enabled": True,
                "message": saved["message"],
                "finale": saved.get("finale"),
                "mode": saved.get("mode") or "fixed",
                "fixedMs": saved.get("fixedMs"),
                "minMs": saved.get("minMs"),
                "maxMs": saved.get("maxMs"),
                "intervalMs": saved.get("intervalMs") or saved.get("fixedMs") or 60_000,
                "threadID": str(tid),
                "lastActivity": saved.get("lastActivity") or now,
                "consecutive": saved.get("consecutive") or 0,
                "consecutiveLimit": _consecutive_limit(
                    saved.get("consecutiveLimit", ENGINE_MAX_CONSECUTIVE)
                ),
                "leaveOnFinaleFailure": bool(
                    saved.get("leaveOnFinaleFailure", False)
                ),
                "activityVersion": 0,
                "paused": bool(saved.get("paused")),
                "pausedAt": saved.get("pausedAt"),
                "isGroup": saved.get("isGroup") if isinstance(saved.get("isGroup"), bool) else None,
                "leaving": False,
                "generation": 0,
                "sendFailures": 0,
            }
            self._states[str(tid)] = state
            if state["paused"]:
                elapsed = now - int(state["pausedAt"] or now)
                if elapsed >= self.silence_ms:
                    # Downtime does not count against the silence window.
                    state["pausedAt"] = now
                    elapsed = 0
                self._schedule_finale(str(tid), max(0, self.silence_ms - elapsed))
                self._schedule_report(str(tid))
            elif state["consecutive"] >= state["consecutiveLimit"]:
                self._pause(str(tid))
            else:
                self._schedule_tick(str(tid))
            restored += 1
        if restored:
            self._persist()
        return restored

    # -- state access -------------------------------------------------------------
    def state(self, tid: str) -> dict | None:
        state = self._states.get(str(tid))
        return dict(state) if state else None

    def _cancel(self, kind: str, tid: str) -> None:
        task = self._tasks.pop((kind, str(tid)), None)
        if task is None:
            return
        try:
            current = asyncio.current_task()
        except RuntimeError:
            current = None
        if task is not current:  # never cancel the running finale itself
            task.cancel()

    def _cancel_all(self, tid: str) -> None:
        for kind in ("tick", "finale", "report"):
            self._cancel(kind, tid)

    # -- sending ---------------------------------------------------------------------
    async def _send_engine_message(self, tid: str, text: str) -> dict:
        if self._typing is not None:
            try:
                state = self._states.get(str(tid)) or {}
                await self._typing(
                    str(tid), text, state.get("isGroup") is True
                )
            except Exception:
                pass
        try:
            result = await self._send(str(tid), text)
        except Exception:
            return {"sent": False, "suppressed": False}
        if isinstance(result, dict) and result.get("suppressed"):
            return {"sent": False, "suppressed": True}
        return {"sent": True, "suppressed": False}

    def _next_delay_ms(self, state: dict) -> int:
        if state.get("mode") == "random":
            low = int(state.get("minMs") or DEFAULT_RANDOM_MIN_MS)
            high = int(state.get("maxMs") or DEFAULT_RANDOM_MAX_MS)
            if high <= low:
                return low
            return low + int(self._random() * (high - low + 1))
        return int(state.get("intervalMs") or state.get("fixedMs") or 60_000)

    # -- lifecycle ---------------------------------------------------------------------
    async def start(self, tid: str, message: str, config: dict) -> dict:
        key = str(tid)
        previous = self._states.get(key)
        self._cancel_all(key)
        generation = int((previous or {}).get("generation") or 0) + 1
        state: dict[str, Any] = {
            "enabled": True,
            "message": message,
            "finale": config.get("finale"),
            "mode": config.get("mode") or "fixed",
            "fixedMs": config.get("fixedMs"),
            "minMs": config.get("minMs"),
            "maxMs": config.get("maxMs"),
            "intervalMs": (config.get("minMs") or 20_000)
            if config.get("mode") == "random"
            else (config.get("fixedMs") or 60_000),
            "threadID": key,
            "lastActivity": self._now_ms(),
            "consecutive": 0,
            "consecutiveLimit": _consecutive_limit(
                config.get("consecutiveLimit", ENGINE_MAX_CONSECUTIVE)
            ),
            "leaveOnFinaleFailure": bool(
                config.get("leaveOnFinaleFailure", False)
            ),
            "activityVersion": 0,
            "paused": False,
            "pausedAt": None,
            "isGroup": config.get("isGroup") if isinstance(config.get("isGroup"), bool) else None,
            "leaving": False,
            "generation": generation,
            "sendFailures": 0,
        }
        self._states[key] = state
        self._persist()

        activity_version = state["activityVersion"]
        outcome = await self._send_engine_message(key, message)
        if self._states.get(key) is not state or not state.get("enabled"):
            return state
        if state["activityVersion"] != activity_version:
            self._persist()
            self._schedule_tick(key)
            return state
        state["lastActivity"] = self._now_ms()
        if outcome["suppressed"]:
            self._schedule_tick(key)
            return state
        if not outcome["sent"]:
            state["sendFailures"] = 1
            self._schedule_tick(key)
            return state
        state["consecutive"] = 1
        self._persist()
        if state["consecutive"] >= state["consecutiveLimit"]:
            self._pause(key)
        else:
            self._schedule_tick(key)
        return state

    def stop(self, tid: str) -> bool:
        key = str(tid)
        state = self._states.get(key)
        if not state:
            return False
        self._cancel_all(key)
        state["generation"] = int(state.get("generation") or 0) + 1
        del self._states[key]
        self._persist()
        return True

    def stop_all(self) -> None:
        """Shutdown: cancel timers only (persisted state survives for restore)."""
        for kind_tid, task in list(self._tasks.items()):
            self._cancel(kind_tid[0], kind_tid[1])
        self._tasks.clear()

    def note_human_activity(self, tid: str) -> None:
        key = str(tid)
        state = self._states.get(key)
        if not state or not state.get("enabled") or state.get("leaving"):
            return
        state["activityVersion"] = int(state.get("activityVersion") or 0) + 1
        state["lastActivity"] = self._now_ms()
        state["consecutive"] = 0
        if not state.get("paused"):
            self._persist()
            return
        state["paused"] = False
        state["pausedAt"] = None
        self._cancel("finale", key)
        self._cancel("report", key)
        self._schedule_tick(key)
        self._persist()

    # -- scheduling -----------------------------------------------------------------------
    def _schedule_tick(self, tid: str) -> None:
        key = str(tid)
        state = self._states.get(key)
        if not state or not state.get("enabled") or state.get("paused") or state.get("leaving"):
            return
        self._cancel("tick", key)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        generation = state["generation"]
        delay = self._next_delay_ms(state) / 1000

        async def _run() -> None:
            await self._sleep(delay)
            await self._tick(key, generation)

        task = loop.create_task(_run())
        self._tasks[("tick", key)] = task
        task.add_done_callback(lambda _t, k=key: self._tasks.pop(("tick", k), None))

    async def _tick(self, tid: str, generation: int) -> None:
        key = str(tid)
        state = self._states.get(key)
        if not state or not state.get("enabled") or state.get("generation") != generation:
            return
        if state.get("paused") or state.get("leaving"):
            return
        activity_version = state.get("activityVersion") or 0
        outcome = await self._send_engine_message(key, state["message"])
        if self._states.get(key) is not state or not state.get("enabled"):
            return
        if state.get("generation") != generation or state.get("paused") or state.get("leaving"):
            return
        if (state.get("activityVersion") or 0) != activity_version:
            self._persist()
            self._schedule_tick(key)
            return
        if outcome["suppressed"]:
            self._schedule_tick(key)
            return
        if outcome["sent"]:
            state["consecutive"] = int(state.get("consecutive") or 0) + 1
            state["sendFailures"] = 0
            self._persist()
            if state["consecutive"] >= state["consecutiveLimit"]:
                self._pause(key)
                return
        else:
            state["sendFailures"] = int(state.get("sendFailures") or 0) + 1
            self._persist()
            if state["sendFailures"] >= ENGINE_MAX_SEND_FAILURES:
                self.stop(key)
                return
        self._schedule_tick(key)

    def _pause(self, tid: str) -> None:
        key = str(tid)
        state = self._states.get(key)
        if not state or not state.get("enabled") or state.get("leaving"):
            return
        self._cancel("tick", key)
        state["paused"] = True
        state["pausedAt"] = self._now_ms()
        self._persist()
        self._schedule_finale(key, self.silence_ms)
        self._schedule_report(key)

    def _schedule_finale(self, tid: str, delay_ms: int) -> None:
        key = str(tid)
        state = self._states.get(key)
        if not state or not state.get("enabled") or not state.get("paused") or state.get("leaving"):
            return
        self._cancel("finale", key)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        generation = state["generation"]

        async def _run() -> None:
            await self._sleep(max(0, delay_ms) / 1000)
            await self._finale(key, generation)

        task = loop.create_task(_run())
        self._tasks[("finale", key)] = task
        task.add_done_callback(lambda _t, k=key: self._tasks.pop(("finale", k), None))

    def _schedule_report(self, tid: str) -> None:
        key = str(tid)
        state = self._states.get(key)
        if not state or not state.get("enabled") or not state.get("paused") or state.get("leaving"):
            return
        self._cancel("report", key)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        generation = state["generation"]
        paused_at = state.get("pausedAt") or self._now_ms()
        delay = max(0, self.ten_minute_ms - (self._now_ms() - int(paused_at)))

        async def _run() -> None:
            await self._sleep(delay / 1000)
            current = self._states.get(key)
            if not current or current is not state or not current.get("enabled"):
                return
            if current.get("generation") != generation or not current.get("paused"):
                return
            if current.get("pausedAt") != paused_at or current.get("leaving"):
                return
            label = "group" if current.get("isGroup") is True else "DM"
            report = f"⚠️ Engine inactive for 10 minutes in {label} {key}"
            for target in self._admins:
                try:
                    await self._send(target, report)
                except Exception:
                    pass

        task = loop.create_task(_run())
        self._tasks[("report", key)] = task
        task.add_done_callback(lambda _t, k=key: self._tasks.pop(("report", k), None))

    async def _finale(self, tid: str, generation: int) -> None:
        key = str(tid)
        state = self._states.get(key)
        if not state or not state.get("enabled"):
            return
        if state.get("generation") != generation or not state.get("paused") or state.get("leaving"):
            return
        state["leaving"] = True
        self._persist()  # leaving states are excluded from the snapshot

        def aborted() -> bool:
            current = self._states.get(key)
            return (
                current is not state
                or not current.get("enabled")
                or current.get("generation") != generation
                or not current.get("paused")
                or not current.get("leaving")
            )

        is_group = state.get("isGroup") is True
        name = ""
        if self._info is not None:
            try:
                info = await asyncio.wait_for(self._info(key), timeout=10)
            except Exception:
                info = None
            if aborted():
                return
            if info and info.get("is_group") is not None:
                is_group = bool(info.get("is_group"))
            name = str((info or {}).get("name") or "")

        if aborted():
            return

        finale_text = state.get("finale") or "😂"
        sent_at: int | None = None
        suppressed = False
        try:
            result = await self._send(key, finale_text)
            if isinstance(result, dict) and result.get("suppressed"):
                suppressed = True
            else:
                sent_at = self._now_ms()
        except Exception:
            pass

        if suppressed:
            if aborted():
                return
            state["leaving"] = False
            self._persist()
            self._schedule_finale(key, self.finale_retry_ms)
            return

        if aborted():
            return
        self.stop(key)
        if sent_at is None:
            if (
                is_group
                and state.get("leaveOnFinaleFailure")
                and self._leave is not None
            ):
                await self._sleep(self.finale_leave_delay_ms / 1000)
                try:
                    await self._leave(key)
                except Exception:
                    pass
            return

        when = _cairo_time(sent_at)
        label = f'"{name}"' if name else "(بدون اسم)"
        report = (
            f"🏁 Engine finale sent in {'group' if is_group else 'DM'} "
            f"{label} (ID: {key}) at {when}"
        )
        for target in self._admins:
            try:
                await self._send(target, report)
            except Exception:
                pass

        if is_group:
            await self._sleep(self.finale_leave_delay_ms / 1000)
            if self._leave is not None:
                try:
                    await self._leave(key)
                except Exception:
                    pass
