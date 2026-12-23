"""Command flood lock.

Adapted from the JS LUCIFER-ENGINE ``auto_lock_guard.js``: the sliding-window
algorithm is kept, the global-state and persistence plumbing is dropped.

When command volume exceeds the configured limits the bot locks itself for
``unlock_after_minutes`` and ignores further commands, so a spam burst or a
command loop cannot hammer Facebook.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from typing import Any

DEFAULTS: dict[str, Any] = {
    "enable": True,
    "max_commands": 15,
    "window_seconds": 30,
    "unlock_after_minutes": 10,
    "sender_max_cmds": 10,
    "sender_window_seconds": 20,
}


class AutoLock:
    def __init__(
        self,
        config: dict | None = None,
        *,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        supplied = dict(config or {})
        camel_case = {
            "max_commands": "maxCommands",
            "window_seconds": "windowSeconds",
            "unlock_after_minutes": "unlockAfterMinutes",
            "sender_max_cmds": "senderMaxCmds",
            "sender_window_seconds": "senderWindowSeconds",
        }
        for key, alias in camel_case.items():
            if key not in supplied and alias in supplied:
                supplied[key] = supplied[alias]
        self.config = {**DEFAULTS, **supplied}
        self._now = now_fn or time.monotonic
        self._global: deque[float] = deque()
        self._senders: dict[str, deque[float]] = {}
        self._locked_at: float | None = None
        self.lock_count = 0
        self.accepted = 0
        self.blocked = 0

    @property
    def locked(self) -> bool:
        self._maybe_unlock()
        return self._locked_at is not None

    def _maybe_unlock(self) -> None:
        if self._locked_at is None:
            return
        unlock_after = float(self.config["unlock_after_minutes"]) * 60
        if self._now() - self._locked_at >= unlock_after:
            self.reset()

    def _prune(self, window: deque[float], now: float, seconds: float) -> None:
        cutoff = now - seconds
        while window and window[0] <= cutoff:
            window.popleft()

    def check(self, sender_id: str) -> bool:
        """Record one command attempt; True when it may run."""
        if not self.config.get("enable", True):
            return True
        self._maybe_unlock()
        if self._locked_at is not None:
            self.blocked += 1
            return False

        now = self._now()
        sender = str(sender_id or "unknown")
        self._prune(self._global, now, float(self.config["window_seconds"]))
        # Drop sender histories whose window is empty so the map cannot grow
        # without bound over a long run.
        for tracked, attempts in list(self._senders.items()):
            self._prune(
                attempts, now, float(self.config["sender_window_seconds"])
            )
            if not attempts:
                del self._senders[tracked]
        history = self._senders.setdefault(sender, deque())

        # Mirror the JS engine: the attempt is counted first and the lock is
        # triggered once a limit is reached (the triggering command still runs,
        # everything after it is blocked).
        self._global.append(now)
        history.append(now)
        self.accepted += 1
        if (
            len(self._global) >= int(self.config["max_commands"])
            or len(history) >= int(self.config["sender_max_cmds"])
        ):
            self._locked_at = now
            self.lock_count += 1
        return True

    def reset(self) -> None:
        self._locked_at = None
        self._global.clear()
        self._senders.clear()

    def stats(self) -> dict:
        return {
            "locked": self._locked_at is not None,
            "lock_count": self.lock_count,
            "accepted": self.accepted,
            "blocked": self.blocked,
            "attempts_in_window": len(self._global),
            "senders_tracked": len(self._senders),
        }
