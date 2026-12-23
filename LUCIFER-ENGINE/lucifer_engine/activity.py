"""Schedules for the human-activity simulations (visit notifications, ping).

Ported from the old ZAO ``protection.visitNotification`` and
``protection.autoPing`` timers: each activity runs on a random interval and is
suspended while the bot is "sleeping".
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import Any

ACTIVITY_SETTINGS = {
    "visit": "visitNotification",
    "ping": "autoPing",
}

DEFAULTS: dict[str, dict[str, Any]] = {
    "visitNotification": {
        "enabled": True,
        "minIntervalMinutes": 15,
        "maxIntervalMinutes": 120,
    },
    "autoPing": {
        "enabled": True,
        "minIntervalMinutes": 10,
        "maxIntervalMinutes": 25,
    },
}


class Activity:
    def __init__(
        self,
        settings: dict | None = None,
        *,
        now_fn: Callable[[], float] = time.time,
        random_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self._now = now_fn
        self._random = random_fn
        self._config: dict[str, dict[str, Any]] = {}
        self._next: dict[str, float] = {}
        now = now_fn()
        for name, key in ACTIVITY_SETTINGS.items():
            self._config[name] = {
                **DEFAULTS[key],
                **((settings or {}).get(key) or {}),
            }
            self._next[name] = now + self._delay(name)

    def _delay(self, name: str) -> float:
        cfg = self._config[name]
        low = float(cfg.get("minIntervalMinutes") or 0)
        high = float(cfg.get("maxIntervalMinutes") or low)
        if high < low:
            low, high = high, low
        return max(0.0, self._random(low, high)) * 60

    def due(self, *, awake: bool = True) -> list[str]:
        if not awake:
            return []
        now = self._now()
        return sorted(
            name
            for name, when in self._next.items()
            if self._config[name].get("enabled", True) and when <= now
        )

    def mark_done(self, name: str) -> None:
        if name in self._next:
            self._next[name] = self._now() + self._delay(name)

    def next_due(self, name: str) -> float | None:
        return self._next.get(name)
