"""Shared server-command formatting helpers."""

from __future__ import annotations


def format_uptime(seconds: float) -> str:
    """Format a duration like 2d 4h 13m 7s."""
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    chunks: list[str] = []
    if days:
        chunks.append(f"{days}d")
    if days or hours:
        chunks.append(f"{hours}h")
    if days or hours or minutes:
        chunks.append(f"{minutes}m")
    chunks.append(f"{secs}s")
    return " ".join(chunks)
