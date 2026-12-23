"""Session health scoring for the /server recap.

Ported from the JS LUCIFER-ENGINE ``health.js``.

The score answers one question: "how likely is this session to keep working
without Facebook stepping in?" It is deliberately conservative - a perfect
score means nothing is wrong, not that Facebook is happy. Each check
contributes a penalty with a reason, so the recap can explain the number
instead of just printing it.
"""

from __future__ import annotations

from typing import Any

DEFAULTS: dict[str, int] = {
    # A listener that has not seen a real event for this long is suspect.
    "listener_stale_ms": 15 * 60 * 1000,
    # No successful keepalive for this long means the transport may be dead.
    "ping_stale_ms": 40 * 60 * 1000,
    # Cookies older than this are due for renewal.
    "cookie_save_stale_ms": 120 * 60 * 1000,
}


def minutes_since(at: Any, now: int) -> float | None:
    try:
        value = int(at)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return max(0.0, (now - value) / 60_000)


def score_session(state: dict, options: dict | None = None) -> dict:
    """Return {score, label, checks} for a session state snapshot."""
    cfg = {**DEFAULTS, **(options or {})}
    now = int(state.get("now") or 0) or 1
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, penalty: int, detail: str) -> None:
        checks.append(
            {"name": name, "ok": bool(ok), "penalty": 0 if ok else penalty, "detail": detail}
        )

    if state.get("held"):
        return {
            "score": 0,
            "label": "Held",
            "checks": [
                {
                    "name": "session_hold",
                    "ok": False,
                    "penalty": 100,
                    "detail": "checkpoint hold active - no Facebook traffic is being sent",
                }
            ],
        }

    cookie_count = int(state.get("cookie_count") or 0)
    add(
        "cookies",
        cookie_count >= 5,
        25,
        (
            f"{cookie_count} usable cookies"
            if cookie_count >= 5
            else f"only {cookie_count} usable cookies (need 5 + c_user/xs)"
        ),
    )

    listener_minutes = minutes_since(state.get("listener_last_event_at"), now)
    listener_ok = (
        listener_minutes is not None
        and listener_minutes * 60_000 <= cfg["listener_stale_ms"]
    )
    if listener_minutes is None:
        detail = "listener has never delivered an event"
    elif listener_ok:
        detail = f"last event {round(listener_minutes)} min ago"
    else:
        detail = f"no event for {round(listener_minutes)} min"
    add("listener", listener_ok, 25, detail)

    if state.get("e2ee_expected"):
        connected = bool(state.get("e2ee_connected"))
        add(
            "e2ee",
            connected,
            15,
            "E2EE connected" if connected else "E2EE down - encrypted chats will not be received",
        )

    ping_minutes = minutes_since(state.get("last_ping_at"), now)
    ping_ok = ping_minutes is not None and ping_minutes * 60_000 <= cfg["ping_stale_ms"]
    if ping_minutes is None:
        ping_detail = "no successful keepalive yet"
    elif ping_ok:
        ping_detail = f"last ping {round(ping_minutes)} min ago"
    else:
        ping_detail = f"last ping {round(ping_minutes)} min ago (stale)"
    add("keepalive", ping_ok, 15, ping_detail)

    save_minutes = minutes_since(state.get("last_cookie_save_at"), now)
    save_ok = (
        save_minutes is not None and save_minutes * 60_000 <= cfg["cookie_save_stale_ms"]
    )
    if save_minutes is None:
        save_detail = "cookies have never been saved this run"
    elif save_ok:
        save_detail = f"saved {round(save_minutes)} min ago"
    else:
        save_detail = f"last save {round(save_minutes)} min ago (overdue)"
    add("cookie_save", save_ok, 10, save_detail)

    rss_mb = float(state.get("rss_mb") or 0)
    max_rss = float(state.get("max_rss_mb") or 512)
    mem_ratio = rss_mb / max_rss if max_rss > 0 else 0.0
    add(
        "memory",
        mem_ratio < 0.9,
        10,
        f"{round(rss_mb)}MB of {round(max_rss)}MB",
    )

    restarts = int(state.get("recent_restarts") or 0)
    add(
        "stability",
        restarts < 3,
        10,
        f"{restarts} restart(s) in the last hour",
    )

    penalty = sum(check["penalty"] for check in checks)
    score = max(0, min(100, 100 - penalty))
    if score >= 85:
        label = "Excellent"
    elif score >= 70:
        label = "Good"
    elif score >= 50:
        label = "Degraded"
    elif score >= 25:
        label = "Poor"
    else:
        label = "Critical"
    return {"score": score, "label": label, "checks": checks}
