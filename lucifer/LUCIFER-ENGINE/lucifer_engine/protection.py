"""Protection coordinator.

Composes the ported old-ZAO protection pieces - quiet hours and the owner guard; presence/activity simulation is opt-in
and disabled by default - behind one small facade
so the bot wiring stays readable.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from .activity import Activity
from .owner_guard import OwnerGuard
from .presence import Presence
from .sleep_hours import SleepHours


class Protection:
    def __init__(
        self,
        protection_settings: dict | None = None,
        *,
        owner_settings: dict | None = None,
        now_fn: Callable[[], float] = time.time,
        clock_fn: Callable[[], datetime] | None = None,
        random_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        settings = protection_settings or {}
        owner = owner_settings or {}
        self.sleep_hours = SleepHours(settings.get("sleepHours"), now_fn=clock_fn)
        self.presence = Presence(
            settings.get("presence"), now_fn=now_fn, random_fn=random_fn
        )
        self.activity = Activity(settings, now_fn=now_fn, random_fn=random_fn)
        self.owner_guard = OwnerGuard(
            cooldown_ms=int(owner.get("cooldownMs") or 60_000), now_fn=now_fn
        )
        self.owner_enabled = bool(owner.get("enabled", True))

    def is_sleeping(self) -> bool:
        return self.sleep_hours.is_sleeping()

    def is_online(self) -> bool:
        """Presence intent: never online during quiet hours."""
        if self.is_sleeping():
            return False
        return self.presence.is_online()

    def due_activities(self) -> list[str]:
        return self.activity.due(awake=not self.is_sleeping())

    def mark_done(self, name: str) -> None:
        self.activity.mark_done(name)

    def should_ensure_owner(self, thread_id: Any) -> bool:
        if not self.owner_enabled:
            return False
        return self.owner_guard.take(thread_id)
