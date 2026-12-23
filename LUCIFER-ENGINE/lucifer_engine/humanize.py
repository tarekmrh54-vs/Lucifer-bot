"""Command humanizer.

Ported from the FCA ``humanize`` option: delays command handling like a
person typing, and drops commands sent faster than a human plausibly could
(spam bursts).

It operates on *incoming* command volume - separate from outgoing send
pacing (see :mod:`lucifer_engine.broadcast`).
"""

from __future__ import annotations

import asyncio
import random
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "reactDelayMs": [2000, 3000],
    "cooldownMs": 5500,
    "resetMs": 10000,
    "maxPerMinute": 20,
    "perThread": True,
    "perCommand": True,
}

Sleep = Callable[[float], Awaitable[Any]]
Typing = Callable[[bool], Awaitable[Any]]


class Humanizer:
    def __init__(
        self,
        config: dict | None = None,
        *,
        prefix: str = "/",
        now_fn: Callable[[], float] | None = None,
        random_fn: Callable[[float, float], float] | None = None,
    ) -> None:
        self.config = {**DEFAULTS, **(config or {})}
        self.prefix = prefix
        self._now = now_fn or time.monotonic
        self._random = random_fn or random.uniform
        self._accepted_window: deque[float] = deque()
        self._cooldowns: dict[tuple, float] = {}
        self.accepted = 0
        self.dropped = 0

    def _command_name(self, text: str) -> str | None:
        if not isinstance(text, str) or not text.startswith(self.prefix):
            return None
        rest = text[len(self.prefix) :].strip()
        if not rest:
            return None
        return rest.split()[0].lower()

    def _cooldown_key(self, thread_id: Any, command: str) -> tuple:
        return (
            thread_id if self.config["perThread"] else None,
            command if self.config["perCommand"] else None,
        )

    def _delay_seconds(self) -> float:
        raw = self.config.get("reactDelayMs") or DEFAULTS["reactDelayMs"]
        low, high = float(raw[0]), float(raw[-1])
        if high < low:
            low, high = high, low
        return max(0.0, self._random(low, high)) / 1000

    async def process(
        self,
        text: str,
        thread_id: Any,
        *,
        typing: Typing | None = None,
        is_group: bool = False,
        sleep: Sleep = asyncio.sleep,
    ) -> bool:
        """Return True when the command may run (after the human-like delay)."""
        if not self.config.get("enabled", True):
            return True
        command = self._command_name(text)
        if command is None:
            return True

        now = self._now()

        # Sliding one-minute window of accepted commands.
        cutoff = now - 60.0
        while self._accepted_window and self._accepted_window[0] <= cutoff:
            self._accepted_window.popleft()
        if len(self._accepted_window) >= int(self.config["maxPerMinute"]):
            self.dropped += 1
            return False

        reset = float(self.config["resetMs"]) / 1000
        cooldown = float(self.config["cooldownMs"]) / 1000
        key = self._cooldown_key(thread_id, command)
        last = self._cooldowns.get(key)
        if last is not None and now - last > reset:
            del self._cooldowns[key]
            last = None
        if last is not None and now - last < cooldown:
            self.dropped += 1
            return False

        delay = self._delay_seconds()
        if typing is not None:
            try:
                await typing(True)
            except Exception:
                pass
        try:
            if delay > 0:
                await sleep(delay)
        finally:
            if typing is not None:
                try:
                    await typing(False)
                except Exception:
                    pass

        accepted_at = self._now()
        self._accepted_window.append(accepted_at)
        self._cooldowns[key] = accepted_at
        self.accepted += 1
        return True

    def stats(self) -> dict:
        return {
            "enabled": bool(self.config.get("enabled", True)),
            "accepted": self.accepted,
            "dropped": self.dropped,
            "threads_tracked": len(
                {key[0] for key in self._cooldowns if key[0] is not None}
            ),
        }

    def reset(self) -> None:
        self._accepted_window.clear()
        self._cooldowns.clear()
