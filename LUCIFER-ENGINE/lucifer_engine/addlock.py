"""AddLock: keep a group's member count by compensating leaves/kicks.

Ported from the old ZAO ``addlock.js`` command + queue worker:

  - configure backup accounts per group (directly, or enabled later)
  - when a leave/kick event arrives, queue one compensation for that event
    and add the next backup account (bridge fast path, HTTP fallback)
  - failed accounts rotate to the back; timeouts are membership-verified
    before consuming a compensation; unconfirmed "already member" verdicts
    never silently consume one
  - duplicate leave events are deduplicated; when the bot itself is removed
    the event is ignored
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from .fast_add import AddTimeoutError
from .security import harden_file

ADD_TIMEOUT_MS = 1500
INFO_TIMEOUT_MS = 1200
RETRY_MIN_MS = 3000
RETRY_MAX_MS = 30000
MAX_UNCONFIRMED_VERIFY = 1
VERIFY_TIMEOUT_MS = 700
TIMEOUT_VERIFY_TIMEOUT_MS = 900

_DEDUP_WINDOW_MS = 10 * 60 * 1000
_DEDUP_MAX = 2000

AddFn = Callable[[str, str], Awaitable[dict]]
MembershipFn = Callable[[str, str], Awaitable[str]]

_UID_RE = re.compile(r"^\d{8,20}$")
_PROFILE_ID_RE = re.compile(
    r"(?:https?://)?(?:www\.)?facebook\.com/profile\.php\?[^#]*?(?:^|&)id=(\d{8,20})(?:&|#|$)",
    re.I,
)
_QUERY_ID_RE = re.compile(r"[?&]id=(\d{8,20})(?:[&#]|$)", re.I)
_NUMERIC_PATH_RE = re.compile(
    r"(?:https?://)?(?:www\.)?facebook\.com/(\d{8,20})(?:[/?#]|$)", re.I
)
_USERNAME_RE = re.compile(r"^(?:https?://)?(?:www\.)?facebook\.com/([^/?#]+)", re.I)
_BARE_USERNAME_RE = re.compile(r"^@?[a-zA-Z0-9._-]+$")
_RESERVED_SEGMENTS = {
    "profile.php",
    "groups",
    "pages",
    "events",
    "watch",
    "share",
    "sharer",
    "marketplace",
}
_USER_ID_PATTERNS = (
    re.compile(r'"userID"\s*:\s*"(\d+)"', re.I),
    re.compile(r'"USER_ID"\s*:\s*"(\d+)"', re.I),
    re.compile(r'"profile_id"\s*:\s*"(\d+)"', re.I),
    re.compile(r'"entity_id"\s*:\s*"(\d+)"', re.I),
    re.compile(r'"entity_id"\s*:\s*(\d+)', re.I),
)
_ALREADY_MEMBER_RE = re.compile(
    r"already\s+(?:a\s+)?(?:member|participant)\b"
    r"|already\s+in\s+(?:this|the)\s+(?:group|chat|thread)\b"
    r"|is\s+already\s+(?:a\s+)?(?:member|participant|in)\b"
    r"|user\s+is\s+already\b|participant\s+is\s+already\b|person\s+is\s+already\b"
    r"|added\s+before"
    r"|موجود(?:ة)?\s+بالفعل|مضاف(?:ة)?\s+بالفعل|عضو\s+بالفعل",
    re.I,
)
_GROUP_FULL_RE = re.compile(
    r"group\s+is\s+full|thread\s+is\s+full|conversation\s+is\s+full|chat\s+is\s+full"
    r"|maximum\s+(?:number|amount)\s+of\s+(?:members|participants|people)"
    r"|member(?:ship)?\s+limit\s+reached|participant\s+limit\s+reached"
    r"|reached\s+the\s+(?:maximum|limit)\s+of\s+(?:members|participants)"
    r"|too\s+many\s+(?:members|participants|people)|at\s+capacity"
    r"|ممتلئ|المجموعة\s+ممتلئة|المحادثة\s+ممتلئة|بلغ\s+الحد\s+الأقصى\s+للأعضاء",
    re.I,
)
_LEAVE_TYPES = {"log:unsubscribe", "log:thread-remove-members"}


def _clean(value: object) -> str:
    text = value if isinstance(value, str) else str(value or "")
    return re.sub(r'^["\'<>\[\]()]+|["\'<>\[\](),]+$', "", text.strip())


def normalize_uid(value: object) -> str:
    if isinstance(value, dict):
        value = value.get("id") or value.get("userID") or value.get("fbId") or value.get("uid") or ""
    return _clean(value)


def unique_ids(values) -> list[str]:
    seen: list[str] = []
    for value in values if isinstance(values, (list, tuple)) else []:
        uid = normalize_uid(value)
        if uid and uid not in seen:
            seen.append(uid)
    return seen


def extract_uid(raw: object) -> str | None:
    text = _clean(raw)
    if _UID_RE.match(text):
        return text
    for pattern in (_PROFILE_ID_RE, _QUERY_ID_RE, _NUMERIC_PATH_RE):
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None


async def _fetch_profile_html(url: str) -> str:
    import httpx  # fbchat-v2 dependency

    async with httpx.AsyncClient(timeout=9.0, follow_redirects=True) as client:
        response = await client.get(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 Chrome/120 Safari/537.36"
                )
            },
        )
        return response.text or ""


async def resolve_facebook_uid(raw: object, *, get_html=None) -> str | None:
    """Resolve a UID, profile URL or username to a numeric Facebook ID."""
    direct = extract_uid(raw)
    if direct:
        return direct

    text = _clean(raw)
    if _BARE_USERNAME_RE.match(text):
        text = f"https://www.facebook.com/{text.lstrip('@')}"

    match = _USERNAME_RE.search(text)
    if not match:
        return None
    username = match.group(1).lstrip("@").strip()
    if not username or username.lower() in _RESERVED_SEGMENTS:
        return None

    url = f"https://www.facebook.com/{username}"
    try:
        html = await (get_html or _fetch_profile_html)(url)
    except Exception:
        return None
    for pattern in _USER_ID_PATTERNS:
        found = pattern.search(str(html or ""))
        if found:
            return found.group(1)
    return None


def is_already_member_text(text: object) -> bool:
    return bool(_ALREADY_MEMBER_RE.search(str(text or "")))


def is_group_full_text(text: object) -> bool:
    return bool(_GROUP_FULL_RE.search(str(text or "")))


def _first_key(mapping: dict, *names: str):
    lowered = {str(key).lower(): value for key, value in mapping.items()}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return None


def extract_leave_events(event: dict) -> list[tuple[str, list[str]]]:
    """Extract (thread_id, removed_ids) pairs from a leave/kick event.

    Supports FCA-style log events and bridge raw Lightspeed table events.
    """
    if not isinstance(event, dict):
        return []

    # Bridge raw event: {"type": "raw", "data": {"from": ..., "data": {...}}}
    if event.get("type") == "raw":
        payload = event.get("data") if isinstance(event.get("data"), dict) else {}
        inner = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        rows = inner.get("LSRemoveParticipantFromThread") or []
        grouped: dict[str, list[str]] = {}
        order: list[str] = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            tid = normalize_uid(_first_key(row, "ThreadKey", "threadKey", "thread_key"))
            uid = normalize_uid(_first_key(row, "ParticipantId", "participantId", "participant_id"))
            if tid and uid:
                if tid not in grouped:
                    grouped[tid] = []
                    order.append(tid)
                if uid not in grouped[tid]:
                    grouped[tid].append(uid)
        return [(tid, grouped[tid]) for tid in order]

    event_type = str(event.get("logMessageType") or event.get("type") or "")
    if event_type not in _LEAVE_TYPES:
        return []
    tid = normalize_uid(event.get("threadID") or event.get("threadId") or "")
    if not tid:
        return []
    log_data = event.get("logMessageData") or {}
    removed: list[str] = []
    if isinstance(log_data, dict):
        for key in ("leftParticipantFbId", "removedParticipantFbId"):
            if log_data.get(key):
                removed.append(normalize_uid(log_data[key]))
        extra = log_data.get("removed_participants")
        if isinstance(extra, list):
            removed.extend(unique_ids(extra))
        if not removed and isinstance(log_data.get("participants"), list):
            removed = unique_ids(log_data["participants"])
    return [(tid, unique_ids(removed))]


def normalize_group(data: dict | None) -> dict:
    group = dict(data) if isinstance(data, dict) else {}
    accounts: list[str] = []
    if isinstance(group.get("accounts"), list):
        accounts = unique_ids(group["accounts"])
    if not accounts and isinstance(group.get("links"), list):
        accounts = unique_ids(group["links"])
    group["accounts"] = accounts
    group["links"] = list(accounts)
    group["enabled"] = bool(group.get("enabled"))
    group["pending"] = 0
    group["lastEventAt"] = int(group.get("lastEventAt") or 0)
    group["lastSuccessAt"] = int(group.get("lastSuccessAt") or 0)
    group["retryAt"] = int(group.get("retryAt") or 0)
    return group


class AddLockStore:
    """JSON config store with atomic writes and a .bak fallback."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.bak_path = self.path.with_suffix(self.path.suffix + ".bak")

    def _try_read(self, path: Path) -> tuple[bool, dict]:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return False, {}
        except (OSError, ValueError):
            return False, {}
        return (True, data) if isinstance(data, dict) else (False, {})

    def load(self) -> dict:
        ok, data = self._try_read(self.path)
        if ok:
            return data
        ok, data = self._try_read(self.bak_path)
        return data if ok else {}

    def save(self, config: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
        temporary = self.path.with_suffix(
            self.path.suffix + f".tmp.{os.getpid()}"
        )
        try:
            temporary.write_text(payload, encoding="utf-8")
            if self.path.exists():
                try:
                    self.bak_path.write_bytes(self.path.read_bytes())
                    harden_file(self.bak_path)
                except OSError:
                    pass
            os.replace(temporary, self.path)
            harden_file(self.path)
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise


class _Runtime:
    def __init__(self) -> None:
        self.queue = 0
        self.running = False
        self.retry_ms = RETRY_MIN_MS
        self.generation = 0
        self.unconfirmed: dict[str, int] = {}
        self.task: asyncio.Task | None = None
        self.retry_task: asyncio.Task | None = None


class AddLockManager:
    def __init__(
        self,
        store: AddLockStore,
        *,
        add_fn: AddFn | None = None,
        membership_fn: MembershipFn | None = None,
        bot_id: str = "",
        now_fn: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self.store = store
        self._add_fn = add_fn
        self._membership_fn = membership_fn
        self.bot_id = normalize_uid(bot_id)
        self._now = now_fn
        self._sleep = sleep
        self._config: dict = {
            str(tid): normalize_group(group)
            for tid, group in store.load().items()
        }
        self._runtime: dict[str, _Runtime] = {}
        self._dedup: dict[str, int] = {}

    # -- time / state helpers ---------------------------------------------
    def _now_ms(self) -> int:
        return int(self._now() * 1000)

    def _state(self, tid: str) -> _Runtime:
        return self._runtime.setdefault(str(tid), _Runtime())

    def attach_loop(self, loop) -> None:
        """Remember the event loop (used by the raw-event tap)."""
        self._loop = loop

    def queue_for(self, tid: str) -> int:
        state = self._runtime.get(str(tid))
        return state.queue if state else 0

    def _save(self) -> None:
        self.store.save(self._config)

    # -- configuration ------------------------------------------------------
    def status(self, tid: str) -> dict | None:
        group = self._config.get(str(tid))
        return dict(group) if group else None

    def list_groups(self) -> dict:
        return {tid: dict(group) for tid, group in self._config.items()}

    def configure(self, tid: str, uids) -> dict:
        key = str(tid)
        group = self._config.get(key) or normalize_group({})
        group["accounts"] = unique_ids([*group["accounts"], *unique_ids(uids)])
        group["links"] = list(group["accounts"])
        group["enabled"] = True
        self._config[key] = group
        self._save()
        if self._state(key).queue > 0:
            self._schedule_worker(key)
        return dict(group)

    def set_enabled(self, tid: str, enabled: bool) -> bool:
        key = str(tid)
        group = self._config.get(key)
        if not group:
            return False
        group["enabled"] = enabled
        self._save()
        if enabled and self._state(key).queue > 0:
            self._schedule_worker(key)
        return True

    def clear(self, tid: str) -> None:
        key = str(tid)
        self._config.pop(key, None)
        state = self._state(key)
        state.generation += 1
        state.queue = 0
        state.retry_ms = RETRY_MIN_MS
        state.unconfirmed.clear()
        if state.retry_task is not None:
            state.retry_task.cancel()
            state.retry_task = None
        self._save()

    # -- membership ---------------------------------------------------------
    async def _membership(self, tid: str, uid: str) -> str:
        if self._membership_fn is None:
            return "unknown"
        try:
            status = await self._membership_fn(str(tid), str(uid))
        except Exception:
            return "unknown"
        return status if status in ("member", "absent") else "unknown"

    # -- add attempts ---------------------------------------------------------
    async def attempt_account(self, tid: str, uid: str) -> dict:
        key = str(tid)
        candidate = normalize_uid(uid)
        if self._add_fn is None:
            return {"status": "failed", "uid": candidate, "error": "add not configured"}
        try:
            await self._add_fn(candidate, key)
        except AddTimeoutError:
            status = await self._membership(key, candidate)
            if status == "member":
                self._state(key).unconfirmed.pop(candidate, None)
                self._remove_account(key, candidate)
                return {"status": "success-existing", "uid": candidate}
            if status == "absent":
                self._state(key).unconfirmed.pop(candidate, None)
                return {"status": "failed", "uid": candidate, "timeout": True}
            return {"status": "uncertain", "uid": candidate, "timeout": True}
        except Exception as error:
            text = str(error)
            if is_already_member_text(text):
                status = await self._membership(key, candidate)
                if status == "member":
                    self._state(key).unconfirmed.pop(candidate, None)
                    self._remove_account(key, candidate)
                    return {"status": "success-existing", "uid": candidate}
                if status == "absent":
                    self._state(key).unconfirmed.pop(candidate, None)
                    return {"status": "failed", "uid": candidate}
                state = self._state(key)
                checks = state.unconfirmed.get(candidate, 0) + 1
                state.unconfirmed[candidate] = checks
                if checks >= MAX_UNCONFIRMED_VERIFY:
                    state.unconfirmed.pop(candidate, None)
                    return {
                        "status": "failed",
                        "uid": candidate,
                        "unconfirmed": True,
                    }
                return {"status": "unconfirmed", "uid": candidate, "checks": checks}
            if is_group_full_text(text):
                return {"status": "full", "uid": candidate}
            return {"status": "failed", "uid": candidate, "error": text}

        # Match the original JS command: an API success is not enough.
        # Keep the account in the list until membership is confirmed.
        status = await self._membership(key, candidate)
        if status != "member":
            return {"status": "uncertain", "uid": candidate, "membership": status}

        self._remove_account(key, candidate, mark_success=True)
        self._state(key).unconfirmed.pop(candidate, None)
        return {"status": "success", "uid": candidate}

    def _remove_account(self, tid: str, uid: str, *, mark_success: bool = False) -> None:
        group = self._config.get(str(tid))
        if not group:
            return
        before = unique_ids(group["accounts"])
        after = [item for item in before if item != str(uid)]
        if len(after) == len(before) and not mark_success:
            return
        group["accounts"] = after
        group["links"] = list(after)
        if mark_success:
            group["lastSuccessAt"] = self._now_ms()
            group["retryAt"] = 0
        try:
            self._save()
        except OSError:
            pass

    def _rotate_account(self, tid: str, uid: str) -> None:
        group = self._config.get(str(tid))
        if not group:
            return
        accounts = unique_ids(group["accounts"])
        rest = [item for item in accounts if item != str(uid)]
        if len(rest) != len(accounts):
            rest.append(str(uid))
        group["accounts"] = rest
        group["links"] = list(rest)
        try:
            self._save()
        except OSError:
            pass

    # -- queue / worker -----------------------------------------------------
    def queue_leave(self, tid: str, count: int = 1) -> int:
        state = self._state(str(tid))
        state.queue = max(0, state.queue) + max(0, int(count or 0))
        return state.queue

    def _schedule_worker(self, tid: str) -> None:
        state = self._state(str(tid))
        if state.task is not None and not state.task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        state.task = loop.create_task(self.run_worker(str(tid)))
        state.task.add_done_callback(lambda _t, s=state: setattr(s, "task", None))

    def _schedule_retry(self, tid: str) -> None:
        key = str(tid)
        state = self._state(key)
        if state.retry_task is not None and not state.retry_task.done():
            return
        if state.queue <= 0:
            return
        group = self._config.get(key)
        if not group or not group.get("enabled"):
            return
        wait_ms = max(RETRY_MIN_MS, min(RETRY_MAX_MS, state.retry_ms or RETRY_MIN_MS))
        state.retry_ms = min(RETRY_MAX_MS, wait_ms * 2)
        generation = state.generation

        async def _retry() -> None:
            current = asyncio.current_task()
            try:
                await self._sleep(wait_ms / 1000)
                # Release the slot BEFORE run_worker. Otherwise a failed worker
                # sees its own still-running retry task and cannot schedule the
                # next backoff cycle (the retry chain silently stops).
                if state.retry_task is current:
                    state.retry_task = None
                if state.generation == generation:
                    await self.run_worker(key)
            finally:
                if state.retry_task is current:
                    state.retry_task = None

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        state.retry_task = loop.create_task(_retry())

    async def run_worker(self, tid: str) -> None:
        key = str(tid)
        state = self._state(key)
        if state.running:
            return
        generation = state.generation
        state.running = True
        try:
            while state.queue > 0:
                if state.generation != generation:
                    return
                group = self._config.get(key)
                if not group or not group.get("enabled"):
                    return
                accounts = unique_ids(group["accounts"])
                if not accounts:
                    self._schedule_retry(key)
                    return

                completed = False
                for candidate in accounts:
                    if state.generation != generation:
                        return
                    latest = self._config.get(key)
                    if not latest or not latest.get("enabled"):
                        return
                    if candidate not in unique_ids(latest["accounts"]):
                        continue
                    result = await self.attempt_account(key, candidate)
                    if state.generation != generation:
                        return
                    status = result.get("status")
                    if status in ("success", "success-existing"):
                        state.queue = max(0, state.queue - 1)
                        state.retry_ms = RETRY_MIN_MS
                        completed = True
                        break
                    if status == "unconfirmed":
                        self._schedule_retry(key)
                        return
                    if status == "failed":
                        self._rotate_account(key, candidate)
                        continue
                    if status in ("uncertain", "full"):
                        self._schedule_retry(key)
                        return
                if state.generation != generation:
                    return
                if completed:
                    continue
                self._schedule_retry(key)
                return
        except Exception:
            if state.generation == generation:
                self._schedule_retry(key)
        finally:
            if state.generation == generation:
                state.running = False

    async def reconcile(self, tid: str) -> None:
        if self._config.get(str(tid), {}).get("enabled"):
            await self.run_worker(str(tid))

    # -- leave events ---------------------------------------------------------
    def _dedup_key(self, event: dict, tid: str, removed: list[str]) -> str:
        message_id = normalize_uid(
            event.get("messageID") or event.get("eventID") or event.get("logMessageID") or ""
        )
        removed_key = ",".join(sorted(removed)) if removed else "none"
        event_type = str(event.get("logMessageType") or event.get("type") or "")
        if message_id:
            return f"mid:{tid}:{message_id}:{event_type}:{removed_key}"
        bucket = self._now_ms() // 5000
        return f"fallback:{tid}:{event_type}:{removed_key}:{bucket}"

    def _is_duplicate(self, key: str) -> bool:
        now = self._now_ms()
        previous = self._dedup.get(key)
        if previous is not None and now - previous < _DEDUP_WINDOW_MS:
            return True
        self._dedup[key] = now
        if len(self._dedup) > _DEDUP_MAX:
            self._dedup = {
                item: ts for item, ts in self._dedup.items() if now - ts <= _DEDUP_WINDOW_MS
            }
            if len(self._dedup) > _DEDUP_MAX:
                self._dedup.clear()
                self._dedup[key] = now
        return False

    def handle_leave_event(self, event: dict) -> bool:
        """Queue compensations for a leave/kick event. Returns True if handled."""
        handled = False
        for tid, removed in extract_leave_events(event):
            group = self._config.get(tid)
            if not group or not group.get("enabled"):
                continue
            if self.bot_id and self.bot_id in removed:
                continue  # the bot itself was removed: never compensate
            if self._is_duplicate(self._dedup_key(event, tid, removed)):
                continue
            self.queue_leave(tid, 1)
            self._schedule_worker(tid)
            handled = True
        return handled

    async def on_leave(self, tid: str, removed_ids) -> bool:
        """Async facade used by wiring code paths with normalized ids."""
        event = {
            "type": "log:unsubscribe",
            "threadID": str(tid),
            "logMessageData": {"removed_participants": list(removed_ids or [])},
        }
        return self.handle_leave_event(event)
