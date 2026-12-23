"""Failure classification, backoff and log-safety helpers.

Ported from the JS LUCIFER-ENGINE ``resilience.js``. The goal is the same: never
mistake a hard Facebook session block (checkpoint / 2FA / logout) for a
network hiccup. Reconnecting through a checkpoint is exactly the traffic
pattern that turns a verification prompt into a suspension.
"""

from __future__ import annotations

import random
import re
from typing import Any, NamedTuple


class Failure(NamedTuple):
    kind: str
    code: str
    message: str
    hold: bool
    retryable: bool


SESSION_PATTERNS = (
    re.compile(r"checkpoint", re.I),
    re.compile(r"consent_required", re.I),
    re.compile(r"login_blocked", re.I),
    re.compile(r"two[\s_-]?factor", re.I),
    re.compile(r"approvals_code", re.I),
    re.compile(r"user_logged_out", re.I),
    re.compile(r"logged[ _-]?out", re.I),
    re.compile(r"session[ _-]?expired", re.I),
    re.compile(r"not[ _-]?logged[ _-]?in", re.I),
    re.compile(r"log[ _-]?in[ _-]?to[ _-]?continue", re.I),
    re.compile(r"please[ _-]?log[ _-]?in", re.I),
    re.compile(r"\b1357001\b"),
    re.compile(r"invalid[ _-]?appstate", re.I),
    re.compile(r"retrieving userid", re.I),
    re.compile(r"account[ _-]?locked", re.I),
    re.compile(r"account[ _-]?suspended", re.I),
    re.compile(r"suspended", re.I),
    # fbchat-v2 specific signals.
    re.compile(r"auth_required", re.I),
    re.compile(r"cần phiên facebook hợp lệ", re.I),
    re.compile(r"không thiết lập được phiên", re.I),
)

TRANSIENT_PATTERNS = (
    re.compile(r"econnreset", re.I),
    re.compile(r"econnrefused", re.I),
    re.compile(r"etimedout", re.I),
    re.compile(r"enotfound", re.I),
    re.compile(r"eai_again", re.I),
    re.compile(r"epipe", re.I),
    re.compile(r"socket[ _-]?hang[ _-]?up", re.I),
    re.compile(r"socket[ _-]?closed", re.I),
    re.compile(r"network[ _-]?error", re.I),
    re.compile(r"timed?[ _-]?out", re.I),
    re.compile(r"timeout", re.I),
    re.compile(r"rate[ _-]?limit", re.I),
    re.compile(r"too[ _-]?many[ _-]?requests", re.I),
    re.compile(r"\b429\b"),
    re.compile(r"\b5\d\d\b"),
)

_SCRAPING_WARNING = re.compile(r"checkpoint_scraping_warning", re.I)


def error_code(error: object) -> str:
    if not error:
        return ""
    if isinstance(error, str):
        return error
    for name in ("code", "error"):
        value = getattr(error, name, None)
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            return str(value)
    return type(error).__name__


def error_message(error: object) -> str:
    if not error:
        return ""
    if isinstance(error, str):
        return error
    parts: list[str] = [str(error)]
    for name in ("reason", "type", "description", "status_code"):
        value = getattr(error, name, None)
        if value is not None and str(value).strip():
            parts.append(f"{name}={value}")
    return " | ".join(parts)


def classify_failure(error: object) -> Failure:
    """Classify a failure as scraping_warning, session, transient or unknown."""
    code = error_code(error).lower()
    message = error_message(error).lower()
    haystack = f"{code} {message}"

    if re.search(r"missing[ _-]?appstate", haystack):
        return Failure("missing_appstate", code or "missing_appstate", message, False, False)

    forced = getattr(error, "lucifer_kind", None)
    if forced == "session":
        return Failure("session", code, message, True, False)

    # Check the soft warning first: it contains "checkpoint" but is
    # dismissible and must not trigger a permanent hold.
    if _SCRAPING_WARNING.search(haystack):
        return Failure("scraping_warning", code, message, False, True)

    if any(pattern.search(haystack) for pattern in SESSION_PATTERNS):
        return Failure("session", code, message, True, False)

    if any(pattern.search(haystack) for pattern in TRANSIENT_PATTERNS):
        return Failure("transient", code, message, False, True)

    return Failure("unknown", code, message, False, True)


def should_hold_session(error: object) -> bool:
    return classify_failure(error).hold


def next_backoff(
    attempt: int,
    *,
    base_ms: int = 1000,
    max_ms: int = 15 * 60 * 1000,
    factor: float = 2.0,
    jitter: float = 0.2,
    random_fn: Any = None,
) -> int:
    """Exponential backoff with jitter, mirroring the JS implementation."""
    rand = random_fn if callable(random_fn) else random.random
    base = max(1, base_ms)
    cap = max(base, max_ms)
    step = max(1.0, factor)
    spread_ratio = max(0.0, min(1.0, jitter))
    safe_attempt = max(0, int(attempt))
    raw = min(cap, base * (step**safe_attempt))
    spread = raw * spread_ratio
    return max(250, round(raw - spread + rand() * spread * 2))


_COOKIE_PAIR = re.compile(
    r"((?:c_user|xs|datr|fr|sb|dbln|presence|wd|spin|locale)=)[^;\s\"'&]+", re.I
)
_JSON_SECRET = re.compile(
    r"(\"(?:password|twofactor|two_factor|appstate|cookies?|xs|c_user)\"\s*:\s*\")[^\"]*(\")",
    re.I,
)
_EAAAA_TOKEN = re.compile(r"(EAAAA[A-Za-z0-9_-]{20,})")
_GENERIC_SECRET = re.compile(
    r"(\b(?:password|passwd|secret|token|session|appstate|cookies?|twofactor"
    r"|two_factor|access_token|refresh_token|clientsecret|client_secret)"
    r"\s*[=:]\s*)([^;\s\"'&]+)",
    re.I,
)


def _redact_generic(match: re.Match[str]) -> str:
    if "[REDACTED]" in match.group(2):
        return match.group(0)
    return match.group(1) + "[REDACTED]"


def redact(text: object) -> str:
    """Remove cookie values, tokens and credential fields from log text."""
    value = "" if text is None else str(text)
    value = _COOKIE_PAIR.sub(r"\1[REDACTED]", value)
    value = _JSON_SECRET.sub(r"\1[REDACTED]\2", value)
    value = _EAAAA_TOKEN.sub("[REDACTED_TOKEN]", value)
    value = _GENERIC_SECRET.sub(_redact_generic, value)
    return value


_SAFE_SCALAR_FIELDS = ("code", "error", "reason", "type", "status_code", "status")


def safe_error(error: BaseException | None) -> dict[str, Any]:
    """Convert an error to a small, log-safe dict (no request/response data)."""
    if error is None:
        return {"message": "None"}
    if isinstance(error, str):
        return {"message": redact(error)}
    safe: dict[str, Any] = {
        "name": type(error).__name__,
        "message": redact(error),
    }
    for field in _SAFE_SCALAR_FIELDS:
        value = getattr(error, field, None)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            safe[field] = redact(value) if isinstance(value, str) else value
    kind = getattr(error, "lucifer_kind", None)
    if isinstance(kind, str):
        safe["lucifer_kind"] = kind
    return safe
