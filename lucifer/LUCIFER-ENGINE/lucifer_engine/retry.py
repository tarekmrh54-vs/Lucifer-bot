"""Retry idempotent reads only.

Ported from the JS LUCIFER-ENGINE ``retry_read.js``.

Writes must never be retried blindly (a duplicated send is worse than a
failed one), so this helper is deliberately limited to operations known to
be read-only/idempotent.
"""

from __future__ import annotations

import asyncio
import random
import re
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

T = TypeVar("T")

DEFAULT_RETRIES = 2
MAX_DELAY_MS = 10_000

_TRANSIENT_MESSAGE = re.compile(
    r"timeout|network error|fetch failed|socket hang up", re.I
)
_TRANSIENT_CODES = {
    "ETIMEDOUT",
    "ECONNRESET",
    "ECONNREFUSED",
    "EAI_AGAIN",
    "ENOTFOUND",
    "UND_ERR_CONNECT_TIMEOUT",
}


def is_transient_read_error(error: BaseException) -> bool:
    status = getattr(error, "status_code", None)
    if status is None:
        response = getattr(error, "response", None)
        status = getattr(response, "status_code", None) if response else None
    try:
        status = int(status or 0)
    except (TypeError, ValueError):
        status = 0
    if status in (408, 425, 429) or status >= 500:
        return True
    if 400 <= status < 500:
        return False

    code = str(getattr(error, "code", "") or "").upper()
    if code in _TRANSIENT_CODES:
        return True
    return bool(_TRANSIENT_MESSAGE.search(str(error)))


def _retry_after_seconds(error: BaseException) -> float | None:
    headers = getattr(error, "headers", None)
    if headers is None:
        response = getattr(error, "response", None)
        headers = getattr(response, "headers", None) if response else None
    if not headers:
        return None
    try:
        value = headers.get("retry-after") if hasattr(headers, "get") else None
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if seconds > 0 else None


async def retry_read(
    operation: Callable[[], Awaitable[T]],
    *,
    retries: int = DEFAULT_RETRIES,
    base_delay_ms: int = 300,
    max_delay_ms: int = MAX_DELAY_MS,
    on_retry: Callable[[dict[str, Any]], None] | None = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> T:
    """Run a read-only ``operation``, retrying transient failures."""
    retries = max(0, min(int(retries), 5))
    base = max(0, int(base_delay_ms))
    cap = max(base, int(max_delay_ms))

    attempt = 0
    while True:
        try:
            return await operation()
        except Exception as error:
            if attempt >= retries or not is_transient_read_error(error):
                raise
            retry_after = _retry_after_seconds(error)
            if retry_after is not None:
                delay_ms = min(int(retry_after * 1000), cap)
            else:
                delay_ms = min(base * (2**attempt), cap) + random.randint(
                    0, max(1, base) - 1
                )
            if on_retry is not None:
                try:
                    on_retry(
                        {"attempt": attempt + 1, "delay_ms": delay_ms, "error": error}
                    )
                except Exception:
                    pass
            await sleep(delay_ms / 1000)
            attempt += 1
