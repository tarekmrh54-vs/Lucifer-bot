"""Quiet hours.

Ported from the old ZAO ``protection.sleepHours``: during the sleep window the
bot suppresses human-activity simulations (visit/ping/presence/typing) but
still answers commands.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "start": 1,
    "end": 7,
    "timezone": "",
}


def _default_now(config: dict[str, Any]) -> datetime:
    moment = datetime.now(timezone.utc)
    name = str(config.get("timezone") or "").strip()
    if name:
        try:
            return moment.astimezone(ZoneInfo(name))
        except Exception:
            # Missing tz database (Windows without tzdata) or a bad name:
            # fall back to the machine's local time instead of crashing.
            pass
    return moment.astimezone()


class SleepHours:
    def __init__(
        self,
        config: dict | None = None,
        *,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = {**DEFAULTS, **(config or {})}
        self._now = now_fn or (lambda: _default_now(self.config))

    @staticmethod
    def _hour(value: Any) -> int:
        try:
            return int(value) % 24
        except (TypeError, ValueError):
            return 0

    def is_sleeping(self) -> bool:
        if not self.config.get("enabled", True):
            return False
        start = self._hour(self.config.get("start"))
        end = self._hour(self.config.get("end"))
        if start == end:
            return False
        hour = self._now().hour
        if start < end:
            return start <= hour < end
        return hour >= start or hour < end
