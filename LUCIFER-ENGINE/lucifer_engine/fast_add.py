"""Fast addUserToGroup.

Ported from the JS LUCIFER-ENGINE ``fast_add.js``.

The JS original publishes a Lightspeed ``/ls_req`` (label 23,
add-participant) over the already-open MQTT socket and resolves on the
matching ``/ls_resp``, falling back to the vanilla HTTP
``/messaging/send/`` log:subscribe call on any trouble.

In Python the Messenger connection lives inside the Go bridge, so the fast
path here is a bridge RPC (``addUserToGroup`` -> messagix
``AddParticipantsTask``, the same label-23 task) and the HTTP fallback is
the same vanilla call. Optimistic (broker-ack) mode is not ported: the
bridge RPC already waits for the task result, so verdicts are synchronous.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from collections.abc import Awaitable, Callable

LS_VERSION_ID = "24502707779384158"
LS_APP_ID = "772021112871879"
DEFAULT_TIMEOUT_MS = 1500
FALLBACK_TIMEOUT_MS = 2500

BridgeAdd = Callable[[str, list[str]], Awaitable[dict]]
HttpAdd = Callable[[str, list[str]], Awaitable[dict]]


class AddTimeoutError(TimeoutError):
    """An add timed out through every path; the outcome is uncertain."""

    def __init__(self, message: str = "addUserToGroup timeout") -> None:
        super().__init__(message)
        self.code = "ADD_TIMEOUT"
        self.uncertain = True


def generate_offline_threading_id(
    now_ms: int | None = None, random_fn: Callable[[int], int] | None = None
) -> str:
    """Same construction as FCA: (now_ms << 22) | 22-bit random suffix."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    suffix = (random_fn or (lambda n: random.randrange(n)))(1 << 22)
    return str((int(now_ms) << 22) | suffix)


def build_ls_add_request(
    uids,
    thread_id,
    *,
    request_id: int,
    task_id: int,
    otid: str,
) -> dict:
    """Build the Lightspeed label-23 add-participant request form."""
    contacts = [str(uid) for uid in (uids if isinstance(uids, (list, tuple)) else [uids]) if uid]
    payload = {
        "epoch_id": str(otid),
        "tasks": [
            {
                "failure_count": None,
                "label": "23",
                "payload": json.dumps(
                    {
                        "thread_key": str(thread_id),
                        "contact_ids": contacts,
                        "sync_group": 1,
                    }
                ),
                "queue_name": str(thread_id),
                "task_id": task_id,
            }
        ],
        "version_id": LS_VERSION_ID,
    }
    form = json.dumps(
        {
            "app_id": LS_APP_ID,
            "payload": json.dumps(payload),
            "request_id": request_id,
            "type": 3,
        }
    )
    return {"form": form, "request_id": request_id, "contacts": contacts}


def parse_ls_resp(message, request_id):
    """Return the parsed payload when the response matches ``request_id``."""
    try:
        text = message.decode() if isinstance(message, (bytes, bytearray)) else str(message or "")
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict) or parsed.get("request_id") != request_id:
        return None
    payload = parsed.get("payload")
    if isinstance(payload, str):
        try:
            return json.loads(payload)
        except ValueError:
            return payload
    return payload


def has_ls_error(payload) -> bool:
    """Best-effort error detection for a Lightspeed response payload."""
    if not isinstance(payload, dict):
        return False
    if payload.get("error") or payload.get("error_code") or payload.get("failed"):
        return True
    tasks = payload.get("tasks")
    if isinstance(tasks, list) and tasks and isinstance(tasks[0], dict):
        task = tasks[0]
        return bool(task.get("error_code") or task.get("error") or task.get("failed"))
    return False


class FastAdder:
    def __init__(
        self,
        bridge_add: BridgeAdd | None = None,
        http_add: HttpAdd | None = None,
        *,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        fallback_timeout_ms: int = FALLBACK_TIMEOUT_MS,
    ) -> None:
        self._bridge_add = bridge_add
        self._http_add = http_add
        self.timeout_ms = max(50, int(timeout_ms))
        self.fallback_timeout_ms = max(200, int(fallback_timeout_ms))

    async def add(self, uid, thread_id) -> dict:
        return await self.add_many([uid], thread_id)

    async def add_many(self, uids, thread_id) -> dict:
        contacts = [str(uid) for uid in (uids if isinstance(uids, (list, tuple)) else [uids]) if str(uid)]
        if not contacts:
            raise ValueError("fast_add: at least one uid is required")
        started = time.monotonic()

        last_error: Exception | None = None
        if self._bridge_add is not None:
            try:
                result = await asyncio.wait_for(
                    self._bridge_add(str(thread_id), contacts),
                    timeout=self.timeout_ms / 1000,
                )
                out = dict(result or {})
                out.setdefault("via", "bridge")
                out["ms"] = int((time.monotonic() - started) * 1000)
                return out
            except TimeoutError as error:
                last_error = error
            except Exception as error:  # any bridge trouble -> HTTP fallback
                last_error = error

        if self._http_add is not None:
            try:
                result = await asyncio.wait_for(
                    self._http_add(str(thread_id), contacts),
                    timeout=self.fallback_timeout_ms / 1000,
                )
                out = dict(result or {})
                out.setdefault("via", "http-fallback")
                out["ms"] = int((time.monotonic() - started) * 1000)
                return out
            except TimeoutError as error:
                raise AddTimeoutError() from error
            except Exception:
                if last_error is not None and isinstance(
                    last_error, (TimeoutError, asyncio.TimeoutError)
                ):
                    raise AddTimeoutError() from last_error
                raise

        if isinstance(last_error, (TimeoutError, asyncio.TimeoutError)):
            raise AddTimeoutError() from last_error
        if last_error is not None:
            raise last_error
        raise RuntimeError("fast_add: no add path available")
