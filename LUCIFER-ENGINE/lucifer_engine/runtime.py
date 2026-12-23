"""Process-wide runtime state shared by Lucifer.py, the watchdog and /server."""

from __future__ import annotations

import time
from typing import Any

started_at_ms: int = int(time.time() * 1000)
last_event_at_ms: int | None = None
cookie_count: int = 0
cookie_backup_count: int = 0
e2ee_expected: bool = True
e2ee_connected: bool = False
restart_times: list[int] = []

# Manual bot lock (lock/قفل commands): non-admins are ignored while locked.
manual_locked: bool = False
manual_locked_by: str | None = None
manual_locked_at_ms: int | None = None

# Silent mode (صامت): commands run but replies are suppressed.
silent_mode: bool = False

# E2EE dot auto-reply (e2eedot command).
e2ee_dot_enabled: bool = False

# Activity simulation counters (visitNotification / autoPing).
ping_count: int = 0
ping_failures: int = 0
visit_count: int = 0
visit_failures: int = 0
last_ping_at_ms: int | None = None
last_visit_at_ms: int | None = None


def lock_bot(user_id: str) -> None:
    global manual_locked, manual_locked_by, manual_locked_at_ms
    manual_locked = True
    manual_locked_by = str(user_id)
    manual_locked_at_ms = int(time.time() * 1000)


def unlock_bot() -> None:
    global manual_locked, manual_locked_by, manual_locked_at_ms
    manual_locked = False
    manual_locked_by = None
    manual_locked_at_ms = None


def lock_info() -> dict:
    return {
        "locked": manual_locked,
        "locked_by": manual_locked_by,
        "locked_at_ms": manual_locked_at_ms,
    }


def rss_mb() -> float:
    """Current RSS in MB (psutil if present, /proc on Linux, else 0)."""
    try:
        import psutil  # type: ignore[import-untyped]

        return psutil.Process().memory_info().rss / (1024 * 1024)
    except Exception:
        pass
    try:
        with open("/proc/self/status", encoding="ascii", errors="replace") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    return 0.0


def _now_ms(now_ms: int | None) -> int:
    return int(now_ms) if now_ms is not None else int(time.time() * 1000)


def touch_event(now_ms: int | None = None) -> None:
    global last_event_at_ms
    last_event_at_ms = _now_ms(now_ms)


def note_restart(now_ms: int | None = None) -> None:
    restart_times.append(_now_ms(now_ms))
    del restart_times[:-50]


def snapshot() -> dict[str, Any]:
    return {
        "started_at_ms": started_at_ms,
        "last_event_at_ms": last_event_at_ms,
        "cookie_count": cookie_count,
        "e2ee_expected": e2ee_expected,
        "e2ee_connected": e2ee_connected,
        "restart_times": list(restart_times),
    }


def health_inputs(
    now_ms: int | None = None,
    *,
    held: bool = False,
    rss_mb: float = 0.0,
    max_rss_mb: float = 512.0,
) -> dict[str, Any]:
    """Build the state dict consumed by ``health.score_session``."""
    now = _now_ms(now_ms)
    recent_restarts = sum(1 for at in restart_times if now - at <= 3_600_000)
    return {
        "now": now,
        "held": held,
        "cookie_count": cookie_count,
        "listener_last_event_at": last_event_at_ms,
        "e2ee_expected": e2ee_expected,
        "e2ee_connected": e2ee_connected,
        # fbchat-v2 keeps its keepalive internal; recent event activity is the
        # best available liveness proxy.
        "last_ping_at": last_event_at_ms,
        # appstate is read at startup and never rewritten by the bot.
        "last_cookie_save_at": started_at_ms,
        "rss_mb": rss_mb,
        "max_rss_mb": max_rss_mb,
        "recent_restarts": recent_restarts,
    }
