"""Online-presence windows.

Ported from the old ZAO ``protection.presence`` pulse. Note: the Messenger
session is kept online by the bridge while connected - this module only
models "sometimes online" windows so the bot can gate its activity
simulations and show an honest status. It never changes the global presence.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import Any

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "minIntervalMinutes": 35,
    "maxIntervalMinutes": 240,
    "onlineDurationMinMinutes": 36,
    "onlineDurationMaxMinutes": 143,
}


class Presence:
    def __init__(
        self,
        config: dict | None = None,
        *,
        now_fn: Callable[[], float] = time.time,
        random_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.config = {**DEFAULTS, **(config or {})}
        self._now = now_fn
        self._random = random_fn
        self._online = False
        self._next_change = 0.0

    def _window_seconds(self, low_key: str, high_key: str) -> float:
        low = float(self.config.get(low_key) or 0)
        high = float(self.config.get(high_key) or low)
        if high < low:
            low, high = high, low
        return max(0.0, self._random(low, high)) * 60

    def is_online(self) -> bool:
        if not self.config.get("enabled", True):
            return True
        now = self._now()
        if now >= self._next_change:
            if self._online:
                self._online = False
                self._next_change = now + self._window_seconds(
                    "minIntervalMinutes", "maxIntervalMinutes"
                )
            else:
                self._online = True
                self._next_change = now + self._window_seconds(
                    "onlineDurationMinMinutes", "onlineDurationMaxMinutes"
                )
        return self._online

    def reset(self) -> None:
        self._online = False
        self._next_change = 0.0
