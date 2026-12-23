"""Rate-limited multi-thread broadcast.

Ported from the FCA ``sendBroadcast``: send one text to many threads in
paced batches, collecting per-target results instead of aborting on the
first failure.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

Sleep = Callable[[float], Awaitable[Any]]
OnEach = Callable[[dict], None]


async def _send_one(bot: Any, text: str, target: Any) -> tuple[Any, str | None, str]:
    try:
        response = await bot.send_text(target, text)
    except Exception as error:  # one bad target must not stop the rest
        return target, f"{type(error).__name__}: {error}", ""
    message_id = ""
    if isinstance(response, dict):
        message_id = str(response.get("messageId") or response.get("id") or "")
    return target, None, message_id


async def send_broadcast(
    bot: Any,
    text: str,
    targets: Iterable[Any],
    *,
    delay_ms: int = 2000,
    parallel: int = 1,
    on_each: OnEach | None = None,
    sleep: Sleep = asyncio.sleep,
) -> dict:
    """Send ``text`` to every target, ``parallel`` at a time, paced by delay."""
    unique = list(dict.fromkeys(targets))
    sent: list[dict] = []
    failed: list[dict] = []
    batch_size = max(1, int(parallel))
    delay = max(0, int(delay_ms))

    for index in range(0, len(unique), batch_size):
        batch = unique[index : index + batch_size]
        outcomes = await asyncio.gather(
            *(_send_one(bot, text, target) for target in batch)
        )
        for target, error, message_id in outcomes:
            entry = {
                "target": target,
                "ok": error is None,
                **(
                    {"error": error}
                    if error is not None
                    else {"message_id": message_id}
                ),
            }
            (sent if error is None else failed).append(
                {"target": target, "message_id": message_id}
                if error is None
                else {"target": target, "error": error}
            )
            if on_each is not None:
                try:
                    on_each(entry)
                except Exception:
                    pass
        if delay and index + batch_size < len(unique):
            await sleep(delay / 1000)

    return {"sent": sent, "failed": failed, "total": len(unique)}
