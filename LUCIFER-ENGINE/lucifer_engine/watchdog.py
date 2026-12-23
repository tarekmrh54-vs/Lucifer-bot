"""Process watchdog decisions.

Ported from the JS LUCIFER-ENGINE ``watchdog.js`` - the pure ``decide`` function
only. The Node ``install`` loop is replaced by an asyncio monitor in Lucifer.py.

Long-running bots fail in predictable ways: memory creep, a listener or E2EE
socket that is "connected" but silently dead, and a stalled event loop. This
module decides the least disruptive recovery: GC first, then a reconnect,
then a clean process restart - rate-limited so a broken dependency cannot
turn recovery into a restart storm.
"""

from __future__ import annotations

from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "interval_ms": 60 * 1000,
    "max_rss_mb": 512,
    "max_heap_mb": 384,
    "memory_breach_limit": 3,
    "max_event_loop_delay_ms": 2000,
    "event_loop_breach_limit": 3,
    "listener_down_restart_ms": 20 * 60 * 1000,
    "e2ee_reconnect_after_ms": 5 * 60 * 1000,
    "e2ee_restart_after_ms": 30 * 60 * 1000,
    "max_e2ee_recoveries": 2,
    "max_restarts_per_hour": 4,
    "unhandled_rejection_limit": 20,
    "unhandled_rejection_window_ms": 5 * 60 * 1000,
}


def _result(
    action: str,
    reason: str | None = None,
    detail: str | None = None,
    hard_restart: bool = False,
) -> dict[str, Any]:
    return {
        "action": action,
        "reason": reason,
        "detail": detail,
        "hard_restart": hard_restart,
    }


def decide(state: dict, config: dict | None = None) -> dict[str, Any]:
    """Decide what the watchdog should do for a given state snapshot."""
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    if state.get("held") or state.get("restarting"):
        return _result("none", "busy")

    now = int(state.get("now") or 0) or 1

    rejections = [
        int(at) for at in (state.get("unhandled_rejections") or []) if at
    ]
    recent_rejections = [
        at for at in rejections if now - at <= cfg["unhandled_rejection_window_ms"]
    ]
    if len(recent_rejections) >= cfg["unhandled_rejection_limit"]:
        return _result(
            "restart",
            "unhandled_rejections",
            f"{len(recent_rejections)} unhandled rejections in "
            f"{round(cfg['unhandled_rejection_window_ms'] / 60000)} min",
            False,
        )

    rss_mb = float(state.get("rss_mb") or 0)
    heap_mb = float(state.get("heap_used_mb") or 0)
    if rss_mb >= cfg["max_rss_mb"] or heap_mb >= cfg["max_heap_mb"]:
        breaches = int(state.get("memory_breaches") or 0)
        detail = f"rss={round(rss_mb)}MB heap={round(heap_mb)}MB"
        if breaches + 1 >= cfg["memory_breach_limit"]:
            # In-process cleanup cannot return memory to the OS: a clean
            # process exit is the only reliable cure for RSS creep.
            return _result("restart", "memory", detail, True)
        return _result(
            "gc",
            "memory",
            f"{detail} (breach {breaches + 1}/{cfg['memory_breach_limit']})",
        )

    p99 = float(state.get("event_loop_p99_ms") or 0)
    if p99 >= cfg["max_event_loop_delay_ms"]:
        breaches = int(state.get("event_loop_breaches") or 0)
        if breaches + 1 >= cfg["event_loop_breach_limit"]:
            return _result("restart", "event_loop_lag", f"p99={round(p99)}ms", True)
        return _result(
            "warn",
            "event_loop_lag",
            f"p99={round(p99)}ms (breach {breaches + 1}/{cfg['event_loop_breach_limit']})",
        )

    restarts = [
        int(at)
        for at in (state.get("restart_timestamps") or [])
        if at and now - int(at) <= 60 * 60 * 1000
    ]
    restart_budget_exhausted = len(restarts) >= cfg["max_restarts_per_hour"]

    listener = state.get("listener") or {}
    if listener.get("expected") and not listener.get("connected"):
        last_alive = int(listener.get("last_alive_at") or listener.get("started_at") or now)
        down_for = now - last_alive
        if down_for >= cfg["listener_down_restart_ms"]:
            if restart_budget_exhausted:
                return _result(
                    "warn",
                    "listener_down_budget",
                    f"{round(down_for / 60000)} min down, restart budget exhausted",
                )
            return _result(
                "restart",
                "listener_down",
                f"{round(down_for / 60000)} min without a usable listener",
            )

    e2ee = state.get("e2ee") or {}
    if e2ee.get("expected") and not e2ee.get("connected"):
        down_for = now - int(e2ee.get("down_since") or now)
        recoveries = int(e2ee.get("recoveries") or 0)
        if down_for >= cfg["e2ee_restart_after_ms"]:
            if restart_budget_exhausted:
                return _result(
                    "warn",
                    "e2ee_down_budget",
                    f"{round(down_for / 60000)} min down, restart budget exhausted",
                )
            return _result(
                "restart",
                "e2ee_down",
                f"{round(down_for / 60000)} min without an E2EE connection",
            )
        if down_for >= cfg["e2ee_reconnect_after_ms"] and recoveries < cfg[
            "max_e2ee_recoveries"
        ]:
            return _result(
                "reconnect_e2ee",
                "e2ee_down",
                f"{round(down_for / 60000)} min down, recovery {recoveries + 1}/"
                f"{cfg['max_e2ee_recoveries']}",
            )

    return _result("none")
