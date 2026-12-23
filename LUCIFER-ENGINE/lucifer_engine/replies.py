"""Reply-session registry (the old handler's ``handleReply`` equivalent).

Commands that prompt the user ("reply with your guess") register a pending
session keyed by the bot message id. Incoming messages that reply to that
message are routed to the session owner instead of command parsing.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

DEFAULT_TTL_MS = 5 * 60 * 1000
DEFAULT_MAX_ENTRIES = 200


class ReplyRegistry:
    def __init__(
        self,
        *,
        ttl_ms: int = DEFAULT_TTL_MS,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        now_fn: Callable[[], float] = time.time,
        clock_ms_fn: Callable[[], int] | None = None,
    ) -> None:
        self.ttl_ms = max(1, int(ttl_ms))
        self.max_entries = max(1, int(max_entries))
        self._now = now_fn
        self._clock_ms = clock_ms_fn or (lambda: int(self._now() * 1000))
        self._entries: dict[str, dict[str, Any]] = {}

    def _prune(self) -> None:
        now = self._clock_ms()
        expired = [
            key for key, entry in self._entries.items() if now - entry["created_at"] > self.ttl_ms
        ]
        for key in expired:
            del self._entries[key]
        while len(self._entries) > self.max_entries:
            oldest = min(self._entries, key=lambda k: self._entries[k]["created_at"])
            del self._entries[oldest]

    def register(
        self,
        message_id: object,
        *,
        author: object,
        thread_id: object,
        kind: str,
        data: dict | None = None,
    ) -> None:
        key = str(message_id or "")
        if not key:
            return
        self._entries[key] = {
            "message_id": key,
            "author": str(author or ""),
            "thread_id": str(thread_id or ""),
            "kind": str(kind or ""),
            "data": dict(data or {}),
            "created_at": self._clock_ms(),
        }
        self._prune()

    def dispatch(
        self, reply_to_id: object, sender_id: object, thread_id: object
    ) -> dict | None:
        """Consume and return the matching session, or None."""
        self._prune()
        target = str(reply_to_id or "")
        sender = str(sender_id or "")
        thread = str(thread_id or "")

        if target and target in self._entries:
            entry = self._entries[target]
            if entry["author"] == sender and entry["thread_id"] == thread:
                del self._entries[target]
                return entry
            return None

        # Fallback (mirrors the JS dispatcher): exactly one fresh pending
        # session for this sender+thread may be assumed to be the target, so
        # a reply landing on a neighboring message still reaches the game.
        candidates = [
            entry
            for entry in self._entries.values()
            if entry["author"] == sender and entry["thread_id"] == thread
        ]
        if len(candidates) != 1:
            return None
        entry = candidates[0]
        del self._entries[entry["message_id"]]
        return entry

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)
