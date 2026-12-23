"""Persisted escalating session hold.

Ported from the JS LUCIFER-ENGINE ``session_hold.js`` (file logic only - the FCA
event listeners are JS-specific and stay unported).

A checkpoint / login block / logout is not a network error. Reconnecting
through it is exactly the traffic pattern Facebook treats as evasion, and it
is how a temporary verification prompt becomes a suspension. This module
turns those signals into a quiet, persisted hold:

  - the hold survives process restarts (the file is checked at startup)
  - the wait escalates if the account is blocked again
  - the hold file never contains cookies, tokens or message content
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import NamedTuple

from .resilience import redact

HOLD_LADDER_MS: tuple[int, ...] = (
    30 * 60 * 1000,
    2 * 60 * 60 * 1000,
    6 * 60 * 60 * 1000,
    24 * 60 * 60 * 1000,
    48 * 60 * 60 * 1000,
    72 * 60 * 60 * 1000,
)

_ESCALATION_WINDOW_MS = 30 * 24 * 60 * 60 * 1000
_REASON_MAX = 300
_DETAIL_MAX = 500


class HoldState(NamedTuple):
    active: bool
    expired: bool
    record: dict | None


def _now_ms(now_ms: int | None) -> int:
    return int(now_ms) if now_ms is not None else int(time.time() * 1000)


def hold_duration_ms(
    attempts: int, *, base_ms: int | None = None, max_ms: int | None = None
) -> int:
    base = max(60_000, base_ms) if base_ms else HOLD_LADDER_MS[0]
    cap = max(base, max_ms) if max_ms else HOLD_LADDER_MS[-1]
    index = max(0, min(len(HOLD_LADDER_MS) - 1, int(attempts) - 1 if attempts else 0))
    return min(cap, max(base, HOLD_LADDER_MS[index]))


def read_hold(path: Path, *, now_ms: int | None = None) -> HoldState:
    """Read the persisted hold; a missing or corrupt file means inactive."""
    now = _now_ms(now_ms)
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return HoldState(False, False, None)
    if not isinstance(record, dict):
        return HoldState(False, False, None)
    until = int(record.get("until") or 0)
    return HoldState(until > now, 0 < until <= now, record)


def begin_hold(
    path: Path,
    *,
    reason: str,
    detail: str = "",
    now_ms: int | None = None,
    base_ms: int | None = None,
    max_ms: int | None = None,
) -> dict:
    """Start (or escalate) a hold and persist it. Never raises on write errors."""
    path = Path(path)
    now = _now_ms(now_ms)
    previous = read_hold(path, now_ms=now).record or {}
    previous_until = int(previous.get("until") or 0)
    recent = previous_until > 0 and now - previous_until < _ESCALATION_WINDOW_MS
    attempts = (int(previous.get("attempts") or 0) if recent else 0) + 1
    record = {
        "version": 1,
        "reason": redact(reason)[: _REASON_MAX],
        "detail": redact(detail)[: _DETAIL_MAX],
        "attempts": attempts,
        "since": now,
        "until": now + hold_duration_ms(attempts, base_ms=base_ms, max_ms=max_ms),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(temporary, path)
    except OSError:
        record["persisted"] = False
    return record


def clear_hold(path: Path) -> bool:
    try:
        Path(path).unlink(missing_ok=True)
        return True
    except OSError:
        return False


def describe_hold(record: dict | None, *, now_ms: int | None = None) -> str:
    if not record:
        return "no hold"
    remaining = max(0, int(record.get("until") or 0) - _now_ms(now_ms))
    minutes = -(-remaining // 60_000)  # ceil
    return (
        f"{record.get('reason') or 'session_invalid'} "
        f"(attempt {record.get('attempts') or 1}, {minutes} min remaining)"
    )
