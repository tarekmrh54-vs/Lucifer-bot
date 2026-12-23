"""Owner guard throttling.

Ported from the old ZAO ``owner_guard.js``: make sure the configured owner
stays a group admin. The actual admin call lives in the bot wiring
(``_addAdmin`` feature); this module decides when a check may run so one busy
group cannot spam Facebook with admin updates.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any


class OwnerGuard:
    def __init__(
        self,
        *,
        cooldown_ms: int = 60_000,
        now_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cooldown_ms = max(0, int(cooldown_ms))
        self._now = now_fn
        self._last: dict[Any, float] = {}

    def take(self, thread_id: Any) -> bool:
        """Return True when a check for this thread may run now."""
        now = self._now()
        last = self._last.get(thread_id)
        if last is not None and (now - last) * 1000 < self.cooldown_ms:
            return False
        self._last[thread_id] = now
        return True

    def reset(self) -> None:
        self._last.clear()
