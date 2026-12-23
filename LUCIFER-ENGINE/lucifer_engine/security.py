"""Session-state validation and best-effort secret-file hardening.

Ported from the JS LUCIFER-ENGINE ``security.js``.

``validate_appstate`` is deliberately stricter than a shape check: a
logged-out export still carries plenty of cookies, but has
``c_user=deleted`` / ``xs=deleted``. Logging in with that state is a strong
suspicious-login signal, so it is rejected before any request is made.
"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path
from typing import NamedTuple


class AppStateCheck(NamedTuple):
    ok: bool
    reason: str | None
    cookies: list[dict]
    count: int


MAX_APPSTATE_BYTES = 256 * 1024
_COOKIE_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+\Z")
_FACEBOOK_DOMAINS = ("facebook.com", "messenger.com")


def _cookie_key(cookie: object) -> str:
    if not isinstance(cookie, dict):
        return ""
    key = cookie.get("key") or cookie.get("name")
    return key.lower() if isinstance(key, str) else ""


def validate_appstate(items: object, *, min_cookies: int = 5) -> AppStateCheck:
    """Validate a browser-export style cookie list before logging in."""
    minimum = max(1, min_cookies)
    if not isinstance(items, list):
        return AppStateCheck(False, "appstate is not a list", [], 0)

    cookies = [
        cookie
        for cookie in items
        if isinstance(cookie, dict)
        and _cookie_key(cookie)
        and isinstance(cookie.get("value"), str)
        and cookie["value"]
    ]

    count = len(cookies)
    if count < minimum:
        return AppStateCheck(
            False, f"only {count} usable cookies (minimum {minimum})", cookies, count
        )

    identity = next(
        (c for c in cookies if _cookie_key(c) in ("c_user", "i_user")), None
    )
    xs = next((c for c in cookies if _cookie_key(c) == "xs"), None)

    if identity is None or not str(identity["value"]).isdigit():
        return AppStateCheck(
            False,
            "c_user/i_user is missing or not a numeric user id",
            cookies,
            count,
        )
    if xs is None or str(xs["value"]).lower() == "deleted":
        return AppStateCheck(
            False, "xs is missing or deleted (logged out session)", cookies, count
        )
    return AppStateCheck(True, None, cookies, count)


def _parse_cookie_header(raw: str) -> list[dict[str, str]]:
    cookies = []
    for part in raw.split(";"):
        part = part.strip()
        if not part:
            continue
        name, separator, value = part.partition("=")
        if not separator:
            raise ValueError("Use a JSON appstate export or a Cookie header")
        cookies.append({"key": name.strip(), "value": value.strip()})
    if not cookies:
        raise ValueError("Use a JSON appstate export or a Cookie header")
    return cookies


def parse_appstate_payload(raw: str) -> list[dict[str, str]]:
    """Parse and validate JSON appstate exports or a Cookie header string."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Cookie data is required")
    raw = raw.lstrip("\ufeff")
    if len(raw.encode("utf-8")) > MAX_APPSTATE_BYTES:
        raise ValueError("Cookie data exceeds the size limit")

    try:
        data = json.loads(raw)
    except ValueError:
        data = _parse_cookie_header(raw)

    if isinstance(data, dict) and isinstance(data.get("cookies"), (list, dict)):
        data = data["cookies"]
    if isinstance(data, dict):
        data = [{"key": key, "value": value} for key, value in data.items()]
    if not isinstance(data, list) or len(data) > 1000:
        raise ValueError("Appstate must contain a supported cookie list")

    now = time.time()
    normalized: list[dict[str, str]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        name = item.get("key") or item.get("name")
        value = item.get("value")
        if not isinstance(name, str) or not isinstance(value, (str, int, float)):
            continue
        if isinstance(value, bool):
            continue
        name = name.strip()
        value = str(value)
        if not _COOKIE_NAME.fullmatch(name) or not value or any(
            char in value for char in ";\r\n"
        ) or any(ord(char) < 32 or ord(char) == 127 for char in value):
            continue
        domain = str(item.get("domain") or "").lower().lstrip(".")
        if domain and not any(
            domain == known or domain.endswith("." + known)
            for known in _FACEBOOK_DOMAINS
        ):
            continue
        expires = item.get("expirationDate") or item.get("expires")
        if isinstance(expires, (int, float)):
            expiry_seconds = expires / 1000 if expires > 1_000_000_000_000 else expires
            if 0 < expiry_seconds < now:
                continue
        normalized.append({"key": name, "value": value})

    check = validate_appstate(normalized)
    if not check.ok:
        raise ValueError(check.reason or "Appstate validation failed")
    return [{"key": item["key"], "value": item["value"]} for item in check.cookies]


def write_appstate(path: str | Path, cookies: list[dict[str, str]]) -> None:
    """Atomically write appstate with owner-only permissions on POSIX."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            if os.name != "nt":
                os.fchmod(handle.fileno(), stat.S_IRUSR | stat.S_IWUSR)
            json.dump(cookies, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def harden_file(path: str | Path) -> bool:
    """Best-effort chmod 600 on POSIX. On Windows this is a documented no-op."""
    try:
        target = Path(path)
        if not target.exists():
            return False
        if os.name != "nt":
            os.chmod(target, stat.S_IRUSR | stat.S_IWUSR)
        return True
    except OSError:
        return False


def harden_sensitive_files(paths: list[str | Path]) -> int:
    return sum(1 for path in paths if harden_file(path))


def _usable_cookie_count(data: object) -> int:
    """Count cookie entries in any supported appstate shape."""
    if isinstance(data, dict) and isinstance(data.get("cookies"), (list, dict)):
        data = data["cookies"]
    if isinstance(data, dict):
        return sum(
            1
            for name, value in data.items()
            if str(name).strip() and value not in (None, "")
        )
    if isinstance(data, list):
        return sum(
            1
            for cookie in data
            if isinstance(cookie, dict)
            and _cookie_key(cookie)
            and isinstance(cookie.get("value"), str)
            and cookie["value"]
        )
    return 0


def ensure_appstate_backup(
    path: str | Path, backup_path: str | Path | None = None
) -> str:
    """Back up a cookie export, never replacing a larger good backup.

    Returns one of: ``created``, ``refreshed``, ``kept``, ``skipped``.
    """
    source = Path(path)
    backup = (
        Path(backup_path)
        if backup_path is not None
        else source.with_suffix(source.suffix + ".bak")
    )
    try:
        raw = source.read_bytes()
        current = _usable_cookie_count(json.loads(raw.decode("utf-8")))
    except (OSError, ValueError):
        return "skipped"
    if current == 0:
        return "skipped"

    backup_count = -1
    had_backup = backup.exists()
    if had_backup:
        try:
            backup_count = _usable_cookie_count(
                json.loads(backup.read_text(encoding="utf-8"))
            )
        except (OSError, ValueError):
            backup_count = -1
    if backup_count >= current:
        return "kept"

    try:
        backup.parent.mkdir(parents=True, exist_ok=True)
        temporary = backup.with_suffix(backup.suffix + ".tmp")
        temporary.write_bytes(raw)
        os.replace(temporary, backup)
        harden_file(backup)
    except OSError:
        return "skipped"
    return "refreshed" if had_backup else "created"
