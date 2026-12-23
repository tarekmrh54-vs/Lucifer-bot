"""Group image lock store.

Ported from the old ZAO ``groupImgLocks.js``: the locked image itself is
kept under ``data/groupimg/`` (not the OS temp dir - a redeploy wipes /tmp
and silently broke every lock), the flags in ``data/groupimg-locks.json``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path


class GroupImageLockStore:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.cache_dir = self.base_dir / "groupimg"
        self.locks_file = self.base_dir / "groupimg-locks.json"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._locks: dict[str, bool] = self._load()

    def _load(self) -> dict[str, bool]:
        try:
            data = json.loads(self.locks_file.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                return {str(k): bool(v) for k, v in data.items()}
        except (OSError, ValueError):
            pass
        return {}

    def _save(self) -> None:
        try:
            self.base_dir.mkdir(parents=True, exist_ok=True)
            temporary = self.locks_file.with_suffix(self.locks_file.suffix + ".tmp")
            temporary.write_text(
                json.dumps(self._locks, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, self.locks_file)
        except OSError:
            pass

    def lock_path(self, tid: str) -> Path:
        digits = "".join(ch for ch in str(tid) if ch.isdigit())
        return self.cache_dir / f"groupimg_lock_{digits}.jpg"

    def is_locked(self, tid: str) -> bool:
        return self._locks.get(str(tid)) is True and self.lock_path(tid).exists()

    def set_lock(self, tid: str, image_bytes: bytes) -> Path:
        path = self.lock_path(tid)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(image_bytes)
        self._locks[str(tid)] = True
        self._save()
        return path

    def clear_lock(self, tid: str) -> None:
        self._locks[str(tid)] = False
        self._save()
        try:
            self.lock_path(tid).unlink(missing_ok=True)
        except OSError:
            pass

    def locked_image_bytes(self, tid: str) -> bytes | None:
        path = self.lock_path(tid)
        if not self.is_locked(tid):
            return None
        try:
            return path.read_bytes()
        except OSError:
            return None
