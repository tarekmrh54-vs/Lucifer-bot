"""Single-instance lock.

Ported from the JS LUCIFER-ENGINE ``instance_lock.js``.

Two bot processes sharing one Facebook session is one of the fastest ways to
trigger a logout/checkpoint: both hold the same E2EE device, both reconnect
the same session, and Facebook sees two live clients. The lock is created
atomically (O_EXCL) and records the PID and hostname so a stale lock from a
crashed process can be reclaimed safely.
"""

from __future__ import annotations

import json
import os
import socket
import time
from pathlib import Path
from typing import Any

from .security import harden_file


class InstanceLockError(RuntimeError):
    def __init__(self, message: str, info: dict | None = None) -> None:
        super().__init__(message)
        self.info = info


class Lock:
    """Handle returned by :func:`acquire`."""

    def __init__(
        self,
        path: Path,
        *,
        acquired: bool,
        info: dict | None = None,
        disabled: bool = False,
    ) -> None:
        self.path = path
        self.acquired = acquired
        self.disabled = disabled
        self.info = info
        self._released = False

    def release(self) -> None:
        if not self.acquired or self._released:
            return
        self._released = True
        current = read_lock(self.path)
        ours = (
            current
            and int(current.get("pid") or 0) == os.getpid()
            and (not current.get("hostname") or current["hostname"] == socket.gethostname())
        )
        if ours or not current:
            try:
                self.path.unlink()
            except OSError:
                pass


def is_process_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True  # exists but owned by another user
    except OSError:
        return False


def read_lock(lock_path: Path) -> dict | None:
    try:
        data = json.loads(Path(lock_path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def acquire(
    lock_path: Path,
    *,
    stale_ms: int = 24 * 60 * 60 * 1000,
    now_ms: int | None = None,
) -> Lock:
    """Take the lock, reclaim stale locks, or raise InstanceLockError."""
    path = Path(lock_path)
    if os.environ.get("LUCIFER_ALLOW_MULTI_INSTANCE") == "1":
        return Lock(path, acquired=False, disabled=True)

    now = int(now_ms) if now_ms is not None else int(time.time() * 1000)
    payload: dict[str, Any] = {
        "version": 1,
        "pid": os.getpid(),
        "hostname": socket.gethostname(),
        "startedAt": now,
    }
    path.parent.mkdir(parents=True, exist_ok=True)

    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            existing = read_lock(path)
            started_at = int(existing.get("startedAt") or 0) if existing else 0
            age = now - started_at if started_at else float("inf")
            # A PID is only meaningful on the same host. On a shared volume a
            # lock written by another container must age out, never be probed.
            same_host = bool(
                existing
                and (
                    not existing.get("hostname")
                    or existing["hostname"] == socket.gethostname()
                )
            )
            alive = (
                is_process_alive(int(existing.get("pid") or 0))
                if existing and same_host
                else False
            )
            stale = (not alive) if existing and same_host else age > stale_ms
            if stale:
                try:
                    path.unlink()
                except OSError:
                    pass
                continue
            pid = existing.get("pid") if existing else "?"
            started = (
                time.strftime(
                    "%Y-%m-%dT%H:%M:%SZ", time.gmtime(started_at / 1000)
                )
                if started_at
                else "unknown"
            )
            raise InstanceLockError(
                f"Another bot instance is already running (pid {pid}, started {started})",
                existing,
            )
        else:
            try:
                os.write(fd, (json.dumps(payload, indent=2) + "\n").encode("utf-8"))
            finally:
                os.close(fd)
            harden_file(path)
            return Lock(path, acquired=True, info=payload)

    raise InstanceLockError("Could not acquire the instance lock", read_lock(path))
