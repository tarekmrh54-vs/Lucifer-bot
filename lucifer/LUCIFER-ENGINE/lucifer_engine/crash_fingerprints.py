"""Grouped crash records.

Ported from the JS LUCIFER-ENGINE ``crash_fingerprinter.js``.

Crashes are grouped by a signature (error type + top stack frame + message)
so repeated failures are visible as one pattern with a count instead of a
wall of duplicate tracebacks.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

MAX_SIGNATURES = 60
SNIPPET_LINES = 20


def _now_ms(now_ms: int | None) -> int:
    return int(now_ms) if now_ms is not None else int(time.time() * 1000)


_FILE_FRAME = re.compile(r'File "([^"]+)", line (\d+)(?:, in (.+))?')


def _normalize_frame(frame: str) -> str:
    text = str(frame or "").strip()
    match = _FILE_FRAME.search(text)
    if match:
        path, line, function = match.groups()
        base = path.replace("\\", "/").rsplit("/", 1)[-1]
        suffix = f" in {function.strip()}" if function else ""
        return f"{base}:{line}{suffix}"[:160]
    if text.startswith("at "):
        text = text[3:]
    # Keep only file:line:col from parenthesized frames.
    if "(" in text and ")" in text:
        inner = text[text.rfind("(") + 1 : text.rfind(")")]
        parts = inner.replace("\\", "/").split("/")
        text = parts[-1] if parts else inner
    return text[:160]


def extract_signature(error: object, source: str = "process") -> dict[str, str]:
    """Return {key, error_type, error_msg, top_frame} for an error."""
    if isinstance(error, BaseException):
        error_type = type(error).__name__
        message = str(error)
        stack_lines = [
            line.strip() for line in _format(error).splitlines() if line.strip()
        ]
    else:
        error_type = "ProcessEvent"
        message = str(error)
        stack_lines = []
    message = " ".join(message.split())[:200]
    top_frame = "unknown"
    for line in stack_lines:
        if line.startswith("at ") or line.startswith('File "'):
            top_frame = _normalize_frame(line)
            break
    if top_frame == "unknown" and source:
        top_frame = source[:120]
    key = f"{error_type[:80]}::{top_frame}::{message[:80]}"
    return {
        "key": key,
        "error_type": error_type[:80],
        "error_msg": message,
        "top_frame": top_frame,
    }


def _format(error: BaseException) -> str:
    import traceback

    return "".join(
        traceback.format_exception(type(error), error, error.__traceback__)
    )


def _load(store_path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(store_path).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("signatures"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "signatures": []}


def _save(store_path: Path, store: dict[str, Any]) -> None:
    path = Path(store_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(store, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(temporary, path)
    except OSError:
        try:
            path.write_text(json.dumps(store), encoding="utf-8")
        except OSError:
            pass


def record_crash(
    error: object,
    *,
    store_path: Path,
    source: str = "process",
    exit_code: int | None = None,
    snippet: list[str] | None = None,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Record one crash and return its (grouped) entry."""
    now = _now_ms(now_ms)
    signature = extract_signature(error, source)
    store = _load(store_path)
    signatures = store["signatures"]

    entry = next((s for s in signatures if s.get("key") == signature["key"]), None)
    lines = (
        [str(x)[:500] for x in snippet[-SNIPPET_LINES:]]
        if snippet
        else [signature["error_msg"] or signature["error_type"]]
    )
    if entry is not None:
        entry["count"] += 1
        entry["lastSeen"] = now
        if exit_code is not None:
            entry["exitCode"] = exit_code
        entry["source"] = source or entry.get("source") or "process"
        entry["errorMsg"] = signature["error_msg"] or entry.get("errorMsg", "")
        entry["topFrame"] = signature["top_frame"] or entry.get("topFrame", "")
        entry["snippet"] = lines
    else:
        if len(signatures) >= MAX_SIGNATURES:
            signatures.sort(
                key=lambda s: (s.get("count", 0), s.get("lastSeen", 0))
            )
            signatures.pop(0)
        entry = {
            "key": signature["key"],
            "errorType": signature["error_type"],
            "errorMsg": signature["error_msg"],
            "topFrame": signature["top_frame"],
            "count": 1,
            "exitCode": exit_code,
            "source": source or "process",
            "firstSeen": now,
            "lastSeen": now,
            "snippet": lines,
        }
        signatures.append(entry)

    signatures.sort(
        key=lambda s: (s.get("count", 0), s.get("lastSeen", 0)), reverse=True
    )
    _save(store_path, store)
    return dict(entry)


def get_report(store_path: Path) -> dict[str, Any]:
    signatures = _load(store_path)["signatures"]
    total = sum(int(s.get("count") or 0) for s in signatures)
    repeated = sum(1 for s in signatures if int(s.get("count") or 0) > 1)
    return {
        "summary": {
            "uniqueSignatures": len(signatures),
            "totalCrashes": total,
            "repeatedPatterns": repeated,
            "storePath": str(store_path),
        },
        "signatures": [dict(s) for s in signatures],
    }


def clear_all(store_path: Path) -> dict[str, Any]:
    _save(store_path, {"version": 1, "signatures": []})
    return get_report(store_path)


def get_status(store_path: Path) -> dict[str, Any]:
    summary = get_report(store_path)["summary"]
    return {"active": True, **summary}
