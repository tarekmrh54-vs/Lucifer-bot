# LUCIFER-ENGINE (Python) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Port the operationally valuable LUCIFER-ENGINE modules from the JS project into a Python `lucifer_engine` package and wire them into the ZAO Messenger bot.

**Architecture:** A new `LUCIFER-ENGINE/lucifer_engine` package holds small, dependency-free, pure-ish modules (resilience, session hold, appstate validation, instance lock, health scoring, watchdog decisions, auto-lock, retry, crash fingerprints). `Lucifer.py` adds `LUCIFER-ENGINE` to `sys.path`, uses them for startup safety (lock, hold, validation), runtime monitoring (watchdog task, auto-lock middleware, health for `/server`) and crash reporting. Everything is tested with stdlib `unittest`, no new third-party dependencies.

**Tech Stack:** Python 3.10+ (running on 3.15 locally), fbchat-v2 bot framework, stdlib only (`unittest`, `asyncio`, `json`, `os`, `time`).

**Spec:** The module survey agreed in conversation (this plan's Task list), based on `E:\Zao2\Zao2.3.1\Zao2.3.5\Zao2.3.5\LUCIFER-ENGINE`.

## Global Constraints

- No new third-party dependencies; stdlib only.
- Python 3.10+ syntax (`from __future__ import annotations` everywhere).
- Follow the existing ZAO style: `snake_case`, small modules with docstrings, settings read from `LUCIFER-SETTINGS.json` through `Lucifer.py`'s `CONFIG`.
- E:\ZAO-PY is NOT a git repository - commit steps are replaced by verification steps.
- Engine tests run with: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE` from `E:\ZAO-PY\ZAO` using the project's Python.
- Never log cookie values or message content (the engine's `redact` exists for this).
- `Lucifer.py` must keep working when `LUCIFER-SETTINGS.json` is missing (defaults).

## Review Focus

- A truncated/corrupt `appstate.json` must fail with a clear message, not a suspicious login attempt.
- A checkpoint/logout error must NOT immediately reconnect (that is what escalates to suspension); the hold must persist across restarts and escalate on repeats.
- Two bot processes on one session must fail fast with a readable lock error; a stale lock from a crashed process must be reclaimable.
- Health scoring must never crash `/server` (missing data => explicit "unknown" check, not an exception).
- Watchdog must never restart-storm: restart budget per hour, breaches must be consecutive.

---

### Task 1: Scaffold the engine package and test harness

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/__init__.py`
- Create: `LUCIFER-ENGINE/tests/__init__.py`
- Create: `LUCIFER-ENGINE/tests/support.py`
- Modify: `Dockerfile` (copy the engine into the image)

**Interfaces:**
- Produces: import root `lucifer_engine`; `tests/support.py` with `class Clock` (fake monotonic clock: `__call__`, `advance(seconds)`), `temp_dir()` context helper.

- [ ] **Step 1: Create the package**

`LUCIFER-ENGINE/lucifer_engine/__init__.py`:
```python
"""LUCIFER-ENGINE: backend safety modules for the ZAO Messenger bot."""
```
`LUCIFER-ENGINE/tests/__init__.py`: empty file.

- [ ] **Step 2: Create the shared test support**

`LUCIFER-ENGINE/tests/support.py`:
```python
"""Shared helpers for LUCIFER-ENGINE tests."""
from __future__ import annotations

import contextlib
import tempfile
from pathlib import Path


class Clock:
    """Deterministic clock for time-dependent tests."""

    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@contextlib.contextmanager
def temp_dir():
    with tempfile.TemporaryDirectory() as tmp:
        yield Path(tmp)
```

- [ ] **Step 3: Verify the package imports**

Run: `python -c "import sys; sys.path.insert(0, 'LUCIFER-ENGINE'); import lucifer_engine; print(lucifer_engine.__doc__)"`
Expected: `LUCIFER-ENGINE: backend safety modules for the ZAO Messenger bot.`

- [ ] **Step 4: Ship the engine in the Docker image**

In `Dockerfile` stage 2, after `COPY commands ./commands`, add:
```dockerfile
COPY LUCIFER-ENGINE ./LUCIFER-ENGINE
```

---

### Task 2: `resilience.py` - failure classification, backoff, redaction

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/resilience.py`
- Test: `LUCIFER-ENGINE/tests/test_resilience.py`

**Interfaces:**
- Produces:
  - `class Failure(NamedTuple)` with fields `kind: str, code: str, message: str, hold: bool, retryable: bool`
  - `classify_failure(error: object) -> Failure`
  - `next_backoff(attempt: int, *, base_ms: int = 1000, max_ms: int = 900_000, factor: float = 2.0, jitter: float = 0.2, random_fn=None) -> int`
  - `redact(text: object) -> str`
  - `safe_error(error: BaseException | None) -> dict`

- [ ] **Step 1: Write the failing tests**

`LUCIFER-ENGINE/tests/test_resilience.py`:
```python
from __future__ import annotations

import unittest

from lucifer_engine.resilience import (
    classify_failure,
    next_backoff,
    redact,
    safe_error,
)


class ClassifyFailureTest(unittest.TestCase):
    def test_checkpoint_is_a_session_hold(self):
        failure = classify_failure(RuntimeError("checkpoint required"))
        self.assertEqual(failure.kind, "session")
        self.assertTrue(failure.hold)
        self.assertFalse(failure.retryable)

    def test_auth_required_is_a_session_hold(self):
        failure = classify_failure(RuntimeError("auth_required: login required"))
        self.assertTrue(failure.hold)

    def test_logged_out_cookie_message_is_a_session_hold(self):
        failure = classify_failure(RuntimeError("xs is missing or deleted (logged out session)"))
        self.assertTrue(failure.hold)

    def test_scraping_warning_is_not_a_hold(self):
        failure = classify_failure(RuntimeError("checkpoint_scraping_warning"))
        self.assertEqual(failure.kind, "scraping_warning")
        self.assertFalse(failure.hold)
        self.assertTrue(failure.retryable)

    def test_network_error_is_transient(self):
        failure = classify_failure(ConnectionResetError("ECONNRESET"))
        self.assertEqual(failure.kind, "transient")
        self.assertFalse(failure.hold)
        self.assertTrue(failure.retryable)

    def test_timeout_is_transient(self):
        self.assertEqual(classify_failure(TimeoutError("timed out")).kind, "transient")

    def test_rate_limit_is_transient(self):
        self.assertEqual(classify_failure(RuntimeError("too many requests (429)")).kind, "transient")

    def test_unknown_error_retries_with_normal_backoff(self):
        failure = classify_failure(RuntimeError("something odd"))
        self.assertEqual(failure.kind, "unknown")
        self.assertFalse(failure.hold)
        self.assertTrue(failure.retryable)


class NextBackoffTest(unittest.TestCase):
    def test_grows_exponentially_without_jitter(self):
        values = [next_backoff(n, jitter=0, random_fn=lambda: 0.5) for n in range(4)]
        self.assertEqual(values, [1000, 2000, 4000, 8000])

    def test_is_capped_at_max(self):
        self.assertLessEqual(next_backoff(20, max_ms=5000, jitter=0), 5000)

    def test_never_below_250ms(self):
        self.assertGreaterEqual(next_backoff(0, base_ms=1, jitter=1, random_fn=lambda: 0), 250)

    def test_jitter_stays_within_spread(self):
        low = next_backoff(3, jitter=0.2, random_fn=lambda: 0)
        high = next_backoff(3, jitter=0.2, random_fn=lambda: 1)
        self.assertLess(low, high)


class RedactTest(unittest.TestCase):
    def test_cookie_values_are_removed(self):
        text = "Cookie: c_user=12345; xs=abcdef; fr=xyz"
        out = redact(text)
        self.assertNotIn("abcdef", out)
        self.assertNotIn("12345", out)
        self.assertIn("c_user=[REDACTED]", out)

    def test_json_credentials_are_removed(self):
        out = redact('{"password": "hunter2", "appstate": "big"}')
        self.assertNotIn("hunter2", out)
        self.assertIn("[REDACTED]", out)

    def test_generic_assignments_are_removed(self):
        out = redact("token=abc123 session=def456")
        self.assertNotIn("abc123", out)
        self.assertNotIn("def456", out)


class SafeErrorTest(unittest.TestCase):
    def test_never_includes_raw_payload_fields(self):
        class Boom(Exception):
            def __init__(self):
                super().__init__("failed c_user=1 cookie")
                self.response = {"cookies": "secret"}
                self.code = 42

        safe = safe_error(Boom())
        self.assertEqual(safe["name"], "Boom")
        self.assertEqual(safe["code"], 42)
        self.assertNotIn("c_user=1", safe["message"])
        self.assertNotIn("response", safe)

    def test_handles_none(self):
        self.assertEqual(safe_error(None), {"message": "None"})
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_resilience.py"`
Expected: FAIL with `ModuleNotFoundError: No module named 'lucifer_engine.resilience'`

- [ ] **Step 3: Implement `LUCIFER-ENGINE/lucifer_engine/resilience.py`**

Port of the JS `resilience.js` with Python-flavored patterns:
- `SESSION_PATTERNS`: `checkpoint`, `consent_required`, `login_blocked`, `two-factor`, `approvals_code`, `user_logged_out`, `logged out`, `session expired`, `not logged in`, `please log in`, `invalid appstate`, `auth_required`, `cần phiên facebook hợp lệ` (fbchat-v2's message), `account locked`, `account suspended`, `suspended`.
- Check the soft warning `checkpoint_scraping_warning` **before** the session patterns (it contains "checkpoint").
- `TRANSIENT_PATTERNS`: `econnreset`, `econnrefused`, `etimedout`, `enotfound`, `eai_again`, `epipe`, `socket hang up`, `socket closed`, `network error`, `timed out`, `timeout`, `rate limit`, `too many requests`, `429`, `\b5\d\d\b`.
- `error_message(error)` gathers `str(error)`, `error.reason`, `error.code`, `error.status_code` when present.
- `next_backoff` mirrors the JS formula: `raw = min(max_ms, base_ms * factor**attempt)`, `spread = raw * jitter`, return `max(250, round(raw - spread + random() * spread * 2))`; `random_fn` defaults to `random.random`.
- `redact`: same regex families as JS (cookie pairs, JSON credential keys, `EAAAA` tokens, generic `key=value`/`key: value` assignments) applied with `re.sub`.
- `safe_error`: dict with `name`, redacted `message`, plus `code`, `error`, `reason`, `type`, `status_code`, `status` only when they are scalar; never copy `response`, `request`, `config`, `appstate`, `cookies`, `password`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_resilience.py"`
Expected: OK (all tests pass)

---

### Task 3: `session_hold.py` - persisted escalating hold

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/session_hold.py`
- Test: `LUCIFER-ENGINE/tests/test_session_hold.py`

**Interfaces:**
- Produces:
  - `HOLD_LADDER_MS: tuple[int, ...]` = (30m, 2h, 6h, 24h, 48h, 72h) in ms
  - `hold_duration_ms(attempts: int, *, base_ms: int | None = None, max_ms: int | None = None) -> int`
  - `read_hold(path: Path, *, now_ms: int | None = None) -> HoldState` where `HoldState` is a NamedTuple `(active: bool, expired: bool, record: dict | None)`
  - `begin_hold(path: Path, *, reason: str, detail: str = "", now_ms: int | None = None) -> dict`
  - `clear_hold(path: Path) -> bool`
  - `describe_hold(record: dict | None, *, now_ms: int | None = None) -> str`

- [ ] **Step 1: Write the failing tests**

`LUCIFER-ENGINE/tests/test_session_hold.py`:
```python
from __future__ import annotations

import unittest

from lucifer_engine.session_hold import (
    HOLD_LADDER_MS,
    begin_hold,
    clear_hold,
    describe_hold,
    hold_duration_ms,
    read_hold,
)
from tests.support import temp_dir

HOUR_MS = 3_600_000


class HoldDurationTest(unittest.TestCase):
    def test_first_attempt_is_30_minutes(self):
        self.assertEqual(hold_duration_ms(1), 30 * 60 * 1000)

    def test_ladder_escalates_and_caps(self):
        self.assertEqual(hold_duration_ms(2), 2 * HOUR_MS)
        self.assertEqual(hold_duration_ms(6), 72 * HOUR_MS)
        self.assertEqual(hold_duration_ms(99), 72 * HOUR_MS)

    def test_custom_bounds(self):
        self.assertEqual(hold_duration_ms(1, base_ms=5 * 60 * 1000), HOLD_LADDER_MS[0])
        self.assertEqual(hold_duration_ms(99, max_ms=HOUR_MS), HOUR_MS)


class HoldFileTest(unittest.TestCase):
    def test_no_file_means_inactive(self):
        with temp_dir() as tmp:
            state = read_hold(tmp / "hold.json", now_ms=1000)
            self.assertFalse(state.active)
            self.assertIsNone(state.record)

    def test_hold_is_active_until_expiry_then_expired(self):
        with temp_dir() as tmp:
            path = tmp / "hold.json"
            record = begin_hold(path, reason="checkpoint", now_ms=1000)
            self.assertEqual(record["attempts"], 1)
            self.assertTrue(read_hold(path, now_ms=2000).active)
            state = read_hold(path, now_ms=record["until"] + 1)
            self.assertFalse(state.active)
            self.assertTrue(state.expired)

    def test_repeat_offence_escalates_only_when_recent(self):
        with temp_dir() as tmp:
            path = tmp / "hold.json"
            first = begin_hold(path, reason="checkpoint", now_ms=1000)
            second = begin_hold(path, reason="checkpoint", now_ms=first["until"] + 1000)
            self.assertEqual(second["attempts"], 2)
            # A hold from months ago does not escalate.
            old = begin_hold(path, reason="checkpoint", now_ms=second["until"] + 90 * 24 * HOUR_MS)
            self.assertEqual(old["attempts"], 1)

    def test_clear_removes_the_file(self):
        with temp_dir() as tmp:
            path = tmp / "hold.json"
            begin_hold(path, reason="checkpoint", now_ms=1000)
            self.assertTrue(clear_hold(path))
            self.assertFalse(read_hold(path, now_ms=2000).active)

    def test_reason_is_redacted_and_truncated(self):
        with temp_dir() as tmp:
            record = begin_hold(tmp / "hold.json", reason="c_user=123 xs=secret " + "x" * 400)
            self.assertNotIn("secret", record["reason"])
            self.assertLessEqual(len(record["reason"]), 300)

    def test_describe_mentions_reason_and_remaining_time(self):
        record = {"reason": "checkpoint", "attempts": 2, "until": 1000 + 5 * 60 * 1000}
        text = describe_hold(record, now_ms=1000)
        self.assertIn("checkpoint", text)
        self.assertIn("attempt 2", text)
        self.assertIn("5 min remaining", text)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_session_hold.py"`
Expected: FAIL with `ModuleNotFoundError: No module named 'lucifer_engine.session_hold'`

- [ ] **Step 3: Implement `LUCIFER-ENGINE/lucifer_engine/session_hold.py`**

Port of `session_hold.js` file logic (the FCA event listeners are JS-specific and are NOT ported):
- `HOLD_LADDER_MS = (30*60*1000, 2*3600*1000, 6*3600*1000, 24*3600*1000, 48*3600*1000, 72*3600*1000)`
- `hold_duration_ms`: index `min(len-1, max(0, attempts-1))`, clamp between base and max.
- `read_hold`: missing/corrupt file → inactive; active when `until > now`.
- `begin_hold`: escalate only if the previous `until` is within 30 days of now; reason redacted (via `resilience.redact`) and sliced to 300 chars, detail to 500; atomic write via temp file + `os.replace`; sets `persisted: False` in the returned record on write failure (never raises).
- `clear_hold`: unlink, return bool.
- `describe_hold`: `"{reason} (attempt N, M min remaining)"` or `"no hold"`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_session_hold.py"`
Expected: OK

---

### Task 4: `security.py` - appstate validation and file hardening

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/security.py`
- Test: `LUCIFER-ENGINE/tests/test_security.py`

**Interfaces:**
- Produces:
  - `class AppStateCheck(NamedTuple)`: `ok: bool, reason: str | None, cookies: list[dict], count: int`
  - `validate_appstate(items: object, *, min_cookies: int = 5) -> AppStateCheck`
  - `harden_file(path: str | Path) -> bool`
  - `harden_sensitive_files(paths: list[str | Path]) -> int`

- [ ] **Step 1: Write the failing tests**

`LUCIFER-ENGINE/tests/test_security.py`:
```python
from __future__ import annotations

import unittest

from lucifer_engine.security import validate_appstate
from tests.support import temp_dir


def cookies(**overrides):
    base = [
        {"key": "c_user", "value": "61597560686059"},
        {"key": "xs", "value": "4:abc"},
        {"key": "datr", "value": "d"},
        {"key": "sb", "value": "s"},
        {"key": "fr", "value": "f"},
    ]
    for item in base:
        if item["key"] in overrides:
            item["value"] = overrides[item["key"]]
    return base


class ValidateAppStateTest(unittest.TestCase):
    def test_valid_state_passes(self):
        result = validate_appstate(cookies())
        self.assertTrue(result.ok)
        self.assertIsNone(result.reason)
        self.assertEqual(result.count, 5)

    def test_name_value_shape_is_accepted(self):
        items = [{"name": c["key"], "value": c["value"]} for c in cookies()]
        self.assertTrue(validate_appstate(items).ok)

    def test_non_list_is_rejected(self):
        result = validate_appstate({"c_user": "1"})
        self.assertFalse(result.ok)
        self.assertIn("not a list", result.reason)

    def test_too_few_cookies_is_rejected(self):
        result = validate_appstate(cookies()[:3])
        self.assertFalse(result.ok)
        self.assertIn("only 3 usable cookies", result.reason)

    def test_missing_identity_is_rejected(self):
        items = [c for c in cookies() if c["key"] != "c_user"]
        items.append({"key": "x", "value": "1"})
        result = validate_appstate(items)
        self.assertFalse(result.ok)
        self.assertIn("c_user", result.reason)

    def test_non_numeric_identity_is_rejected(self):
        result = validate_appstate(cookies(c_user="deleted"))
        self.assertFalse(result.ok)

    def test_deleted_xs_is_rejected(self):
        result = validate_appstate(cookies(xs="deleted"))
        self.assertFalse(result.ok)
        self.assertIn("logged out", result.reason)


class HardenFileTest(unittest.TestCase):
    def test_hardens_existing_file(self):
        from lucifer_engine.security import harden_file
        with temp_dir() as tmp:
            path = tmp / "secret.json"
            path.write_text("{}")
            self.assertTrue(harden_file(path))

    def test_missing_file_returns_false(self):
        from lucifer_engine.security import harden_file
        with temp_dir() as tmp:
            self.assertFalse(harden_file(tmp / "nope.json"))
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_security.py"`
Expected: FAIL with `ModuleNotFoundError: No module named 'lucifer_engine.security'`

- [ ] **Step 3: Implement `LUCIFER-ENGINE/lucifer_engine/security.py`**

Port of `security.js`:
- `_cookie_key(cookie)`: lowercase `key` or `name`.
- `validate_appstate`: reject non-list; keep entries that are dicts with a non-empty key and non-empty string `value`; require `count >= min_cookies`; require a `c_user`/`i_user` cookie whose value is all digits; require `xs` present and not `deleted` (case-insensitive). Reasons mirror the JS text (`"appstate is not a list"`, `"only N usable cookies (minimum M)"`, `"c_user/i_user is missing or not a numeric user id"`, `"xs is missing or deleted (logged out session)"`).
- `harden_file`: chmod 0o600 on POSIX; on Windows just return True if the file exists (documented no-op); never raise.
- `harden_sensitive_files`: count successes.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_security.py"`
Expected: OK

---

### Task 5: `instance_lock.py` - single process per session

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/instance_lock.py`
- Test: `LUCIFER-ENGINE/tests/test_instance_lock.py`

**Interfaces:**
- Produces:
  - `class InstanceLockError(RuntimeError)` with attribute `info: dict | None`
  - `acquire(lock_path: Path, *, stale_ms: int = 86_400_000, now_fn=None) -> Lock` where `Lock` has `acquired: bool`, `info: dict | None`, `release() -> None`
  - `read_lock(lock_path: Path) -> dict | None`
  - `is_process_alive(pid: int) -> bool`

- [ ] **Step 1: Write the failing tests**

`LUCIFER-ENGINE/tests/test_instance_lock.py`:
```python
from __future__ import annotations

import json
import os
import unittest

from lucifer_engine.instance_lock import (
    InstanceLockError,
    acquire,
    read_lock,
)
from tests.support import temp_dir


class InstanceLockTest(unittest.TestCase):
    def test_acquire_and_release(self):
        with temp_dir() as tmp:
            lock = acquire(tmp / "instance.lock")
            self.assertTrue(lock.acquired)
            self.assertEqual(read_lock(tmp / "instance.lock")["pid"], os.getpid())
            lock.release()
            self.assertIsNone(read_lock(tmp / "instance.lock"))

    def test_second_acquire_fails_while_alive(self):
        with temp_dir() as tmp:
            first = acquire(tmp / "instance.lock")
            try:
                with self.assertRaises(InstanceLockError):
                    acquire(tmp / "instance.lock")
            finally:
                first.release()

    def test_stale_lock_from_dead_pid_is_reclaimed(self):
        with temp_dir() as tmp:
            path = tmp / "instance.lock"
            path.write_text(json.dumps({"pid": 999_999_999, "hostname": os.uname().nodename if hasattr(os, "uname") else __import__("socket").gethostname(), "startedAt": 1}))
            lock = acquire(path)
            self.assertTrue(lock.acquired)
            lock.release()

    def test_foreign_host_lock_is_aged_out_not_pid_probed(self):
        with temp_dir() as tmp:
            path = tmp / "instance.lock"
            path.write_text(json.dumps({"pid": os.getpid(), "hostname": "some-other-host", "startedAt": 1}))
            # pid belongs to this process, but the lock is from another host:
            # it must be considered stale by age, not by probing our own pid.
            lock = acquire(path, stale_ms=0)
            self.assertTrue(lock.acquired)
            lock.release()

    def test_allow_multi_instance_env_disables(self):
        with temp_dir() as tmp:
            os.environ["ZAO_ALLOW_MULTI_INSTANCE"] = "1"
            try:
                lock = acquire(tmp / "instance.lock")
                self.assertFalse(lock.acquired)
                self.assertFalse((tmp / "instance.lock").exists())
            finally:
                del os.environ["ZAO_ALLOW_MULTI_INSTANCE"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_instance_lock.py"`
Expected: FAIL with `ModuleNotFoundError: No module named 'lucifer_engine.instance_lock'`

- [ ] **Step 3: Implement `LUCIFER-ENGINE/lucifer_engine/instance_lock.py`**

Port of `instance_lock.js`:
- `acquire`: `ZAO_ALLOW_MULTI_INSTANCE=1` disables; create with `os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)`; write `{"version":1,"pid":...,"hostname":socket.gethostname(),"startedAt":epoch_ms}`; `harden_file`; return a `Lock`.
- On `FileExistsError`: read existing; same host → probe `os.kill(pid, 0)` (`is_process_alive`: True on success or PermissionError, False on ProcessLookupError/OSError); different host → stale only by age (`stale_ms`); reclaim stale by unlink and retry once, else raise `InstanceLockError` including pid and start time.
- `release`: only unlink if the file still records our pid and hostname.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_instance_lock.py"`
Expected: OK

---

### Task 6: `health.py` - session health score

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/health.py`
- Test: `LUCIFER-ENGINE/tests/test_health.py`

**Interfaces:**
- Produces:
  - `DEFAULTS: dict` = `{"listener_stale_ms": 900_000, "ping_stale_ms": 2_400_000, "cookie_save_stale_ms": 7_200_000}`
  - `score_session(state: dict, options: dict | None = None) -> dict` returning `{"score": int, "label": str, "checks": [{"name", "ok", "penalty", "detail"}]}`

State keys (all optional, epoch ms for timestamps): `now`, `held`, `cookie_count`, `listener_last_event_at`, `e2ee_expected`, `e2ee_connected`, `last_ping_at`, `last_cookie_save_at`, `rss_mb`, `max_rss_mb`, `recent_restarts`.

- [ ] **Step 1: Write the failing tests**

`LUCIFER-ENGINE/tests/test_health.py`:
```python
from __future__ import annotations

import unittest

from lucifer_engine.health import score_session

NOW = 1_700_000_000_000
MIN = 60_000


def healthy(**overrides):
    state = {
        "now": NOW,
        "held": False,
        "cookie_count": 8,
        "listener_last_event_at": NOW - 2 * MIN,
        "e2ee_expected": True,
        "e2ee_connected": True,
        "last_ping_at": NOW - 5 * MIN,
        "last_cookie_save_at": NOW - 10 * MIN,
        "rss_mb": 120,
        "max_rss_mb": 512,
        "recent_restarts": 0,
    }
    state.update(overrides)
    return state


class HealthScoreTest(unittest.TestCase):
    def test_perfect_state_scores_100(self):
        result = score_session(healthy())
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["label"], "Excellent")

    def test_hold_is_an_automatic_zero(self):
        result = score_session(healthy(held=True))
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["label"], "Held")

    def test_few_cookies_penalizes(self):
        result = score_session(healthy(cookie_count=2))
        self.assertEqual(result["score"], 75)
        self.assertFalse(next(c for c in result["checks"] if c["name"] == "cookies")["ok"])

    def test_stale_listener_penalizes(self):
        result = score_session(healthy(listener_last_event_at=NOW - 30 * MIN))
        self.assertLess(result["score"], 100)

    def test_never_had_events_penalizes(self):
        result = score_session(healthy(listener_last_event_at=None))
        self.assertLess(result["score"], 100)

    def test_e2ee_down_penalizes_only_when_expected(self):
        down = score_session(healthy(e2ee_connected=False))
        not_expected = score_session(healthy(e2ee_expected=False, e2ee_connected=False))
        self.assertLess(down["score"], not_expected["score"])

    def test_memory_pressure_penalizes(self):
        self.assertLess(score_session(healthy(rss_mb=500, max_rss_mb=512))["score"], 100)

    def test_many_restarts_penalize(self):
        self.assertLess(score_session(healthy(recent_restarts=4))["score"], 100)

    def test_labels_are_reported(self):
        self.assertEqual(score_session(healthy(cookie_count=2, listener_last_event_at=None, e2ee_connected=False))["label"] in {"Good", "Degraded", "Poor", "Critical"}, True)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_health.py"`
Expected: FAIL with `ModuleNotFoundError: No module named 'lucifer_engine.health'`

- [ ] **Step 3: Implement `LUCIFER-ENGINE/lucifer_engine/health.py`**

Faithful port of `score_session` from `health.js`:
- held → `{score: 0, label: "Held", checks: [session_hold ...]}`
- checks with penalties: cookies 25, listener 25, e2ee 15 (only when expected), keepalive 15, cookie_save 10, memory 10, stability 10; total penalty subtracted from 100, clamped 0..100.
- labels: >=85 Excellent, >=70 Good, >=50 Degraded, >=25 Poor, else Critical.
- `minutes_since(at, now)`: None when `at` is falsy or <= 0.
- `e2eeExpected` check passes when not expected (JS `add` only called when expected - keep that: the check is only appended when expected).
- Memory check ok when `rss/max < 0.9`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_health.py"`
Expected: OK

---

### Task 7: `watchdog.py` - pure restart decisions

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/watchdog.py`
- Test: `LUCIFER-ENGINE/tests/test_watchdog.py`

**Interfaces:**
- Produces:
  - `DEFAULT_CONFIG: dict` with the JS defaults (`interval_ms`, `max_rss_mb`, `memory_breach_limit`, `max_event_loop_delay_ms`, `event_loop_breach_limit`, `listener_down_restart_ms`, `e2ee_reconnect_after_ms`, `e2ee_restart_after_ms`, `max_e2ee_recoveries`, `max_restarts_per_hour`, `unhandled_rejection_limit`, `unhandled_rejection_window_ms`)
  - `decide(state: dict, config: dict | None = None) -> dict` returning `{"action": str, "reason": str | None, "detail": str | None, "hard_restart": bool}`

State keys: `now`, `held`, `restarting`, `rss_mb`, `memory_breaches`, `event_loop_p99_ms`, `event_loop_breaches`, `restart_timestamps`, `unhandled_rejections`, `listener` (`expected/connected/started_at/last_alive_at`), `e2ee` (`expected/connected/down_since/recoveries`).

- [ ] **Step 1: Write the failing tests**

`LUCIFER-ENGINE/tests/test_watchdog.py`:
```python
from __future__ import annotations

import unittest

from lucifer_engine.watchdog import decide

NOW = 1_700_000_000_000
MIN = 60_000


def state(**overrides):
    base = {
        "now": NOW,
        "held": False,
        "restarting": False,
        "rss_mb": 100,
        "memory_breaches": 0,
        "event_loop_p99_ms": 10,
        "event_loop_breaches": 0,
        "restart_timestamps": [],
        "unhandled_rejections": [],
        "listener": {"expected": True, "connected": True, "started_at": NOW - 10 * MIN, "last_alive_at": NOW - 1 * MIN},
        "e2ee": {"expected": True, "connected": True, "down_since": 0, "recoveries": 0},
    }
    base.update(overrides)
    return base


class DecideTest(unittest.TestCase):
    def test_healthy_state_does_nothing(self):
        self.assertEqual(decide(state())["action"], "none")

    def test_busy_states_do_nothing(self):
        self.assertEqual(decide(state(held=True))["action"], "none")
        self.assertEqual(decide(state(restarting=True))["action"], "none")

    def test_rejection_storm_requests_restart(self):
        rejections = [NOW - i for i in range(25)]
        result = decide(state(unhandled_rejections=rejections))
        self.assertEqual(result["action"], "restart")
        self.assertEqual(result["reason"], "unhandled_rejections")
        self.assertFalse(result["hard_restart"])

    def test_old_rejections_are_ignored(self):
        rejections = [NOW - 10 * MIN - i for i in range(25)]
        self.assertEqual(decide(state(unhandled_rejections=rejections))["action"], "none")

    def test_first_memory_breach_requests_gc(self):
        result = decide(state(rss_mb=600))
        self.assertEqual(result["action"], "gc")
        self.assertEqual(result["reason"], "memory")

    def test_repeated_memory_breach_requests_hard_restart(self):
        result = decide(state(rss_mb=600, memory_breaches=2))
        self.assertEqual(result["action"], "restart")
        self.assertTrue(result["hard_restart"])

    def test_event_loop_lag_warns_then_restarts(self):
        self.assertEqual(decide(state(event_loop_p99_ms=5000))["action"], "warn")
        self.assertEqual(decide(state(event_loop_p99_ms=5000, event_loop_breaches=2))["action"], "restart")

    def test_listener_down_restarts_after_threshold(self):
        down = state(listener={"expected": True, "connected": False, "started_at": NOW - 30 * MIN, "last_alive_at": NOW - 25 * MIN})
        self.assertEqual(decide(down)["action"], "restart")
        self.assertEqual(decide(down)["reason"], "listener_down")

    def test_listener_down_respects_restart_budget(self):
        down = state(
            listener={"expected": True, "connected": False, "started_at": NOW - 30 * MIN, "last_alive_at": NOW - 25 * MIN},
            restart_timestamps=[NOW - i * MIN for i in range(5)],
        )
        self.assertEqual(decide(down)["action"], "warn")

    def test_e2ee_down_reconnects_then_restarts(self):
        e2ee = {"expected": True, "connected": False, "down_since": NOW - 6 * MIN, "recoveries": 0}
        self.assertEqual(decide(state(e2ee=e2ee))["action"], "reconnect_e2ee")
        e2ee = {"expected": True, "connected": False, "down_since": NOW - 31 * MIN, "recoveries": 2}
        self.assertEqual(decide(state(e2ee=e2ee))["action"], "restart")

    def test_e2ee_recoveries_are_capped(self):
        e2ee = {"expected": True, "connected": False, "down_since": NOW - 6 * MIN, "recoveries": 2}
        self.assertEqual(decide(state(e2ee=e2ee))["action"], "none")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_watchdog.py"`
Expected: FAIL with `ModuleNotFoundError: No module named 'lucifer_engine.watchdog'`

- [ ] **Step 3: Implement `LUCIFER-ENGINE/lucifer_engine/watchdog.py`**

Faithful port of `decide()` from `watchdog.js` (the Node `install()` loop is NOT ported; Lucifer.py has its own asyncio monitor):
- order: busy → unhandled rejections → memory → event loop → restart budget → listener → e2ee.
- memory: breach when `rss_mb >= max_rss_mb`; `breaches + 1 >= limit` → restart (hard), else gc.
- event loop: `p99 >= max` → breach+1 >= limit ? restart (hard) : warn.
- restart budget: timestamps within the last hour >= max_restarts_per_hour.
- listener: expected and not connected for `listener_down_restart_ms` since `last_alive_at` (or started_at/now).
- e2ee: expected and not connected: down >= restart_after → restart (respect budget) ; down >= reconnect_after and recoveries < max → reconnect_e2ee.
- Return dicts with `action`, `reason`, `detail`, `hard_restart` (always present, default False).

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_watchdog.py"`
Expected: OK

---

### Task 8: `auto_lock.py` - command flood lock

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/auto_lock.py`
- Test: `LUCIFER-ENGINE/tests/test_auto_lock.py`

**Interfaces:**
- Produces:
  - `DEFAULTS: dict` = `{"max_commands": 15, "window_seconds": 30, "unlock_after_minutes": 10, "sender_max_cmds": 10, "sender_window_seconds": 20}`
  - `class AutoLock` with `__init__(self, config: dict | None = None, now_fn=None)`, `check(self, sender_id: str) -> bool` (True = allowed), `locked: bool` property, `stats(self) -> dict`, `reset(self) -> None`.

- [ ] **Step 1: Write the failing tests**

`LUCIFER-ENGINE/tests/test_auto_lock.py`:
```python
from __future__ import annotations

import unittest

from lucifer_engine.auto_lock import AutoLock
from tests.support import Clock


class AutoLockTest(unittest.TestCase):
    def make(self, **config):
        clock = Clock()
        return AutoLock(config or None, now_fn=clock), clock

    def test_normal_traffic_is_allowed(self):
        guard, _ = self.make()
        self.assertTrue(all(guard.check("u1") for _ in range(5)))

    def test_global_flood_locks_the_bot(self):
        guard, _ = self.make()
        for _ in range(15):
            guard.check("u1")
        self.assertTrue(guard.locked)
        self.assertFalse(guard.check("u2"))

    def test_unlocks_after_configured_minutes(self):
        guard, clock = self.make(unlock_after_minutes=1)
        for _ in range(15):
            guard.check("u1")
        self.assertTrue(guard.locked)
        clock.advance(61)
        self.assertTrue(guard.check("u2"))
        self.assertFalse(guard.locked)

    def test_single_sender_flood_locks(self):
        guard, _ = self.make()
        for _ in range(10):
            guard.check("spammer")
        self.assertTrue(guard.locked)

    def test_window_slides(self):
        guard, clock = self.make(max_commands=3, window_seconds=10)
        guard.check("u1"); guard.check("u1"); guard.check("u1")
        clock.advance(11)
        self.assertTrue(guard.check("u1"))

    def test_stats_report_counts(self):
        guard, _ = self.make(max_commands=2)
        guard.check("u1"); guard.check("u1"); guard.check("u1")
        stats = guard.stats()
        self.assertEqual(stats["lock_count"], 1)
        self.assertEqual(stats["accepted"], 2)
        self.assertEqual(stats["blocked"], 1)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_auto_lock.py"`
Expected: FAIL with `ModuleNotFoundError: No module named 'lucifer_engine.auto_lock'`

- [ ] **Step 3: Implement `LUCIFER-ENGINE/lucifer_engine/auto_lock.py`**

Adapted from `auto_lock_guard.js` (drop the global-state/persistence plumbing, keep the algorithm):
- Sliding-window deques for global attempts and per-sender history; a command is accepted when both windows are under their limits.
- When a limit is hit: `locked = True`, `locked_at = now`, `lock_count += 1`; all checks return False until `unlock_after_minutes` elapses, then state resets automatically.
- `stats()` returns `{locked, lock_count, accepted, blocked, attempts_in_window, senders_tracked}`.
- Sender history garbage-collected when its window is empty.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_auto_lock.py"`
Expected: OK

---

### Task 9: `retry.py` - idempotent read retries

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/retry.py`
- Test: `LUCIFER-ENGINE/tests/test_retry.py`

**Interfaces:**
- Produces:
  - `is_transient_read_error(error: BaseException) -> bool`
  - `async def retry_read(operation: Callable[[], Awaitable[T]], *, retries: int = 2, base_delay_ms: int = 300, max_delay_ms: int = 10_000, on_retry: Callable[[dict], None] | None = None, sleep=asyncio.sleep) -> T`

- [ ] **Step 1: Write the failing tests**

`LUCIFER-ENGINE/tests/test_retry.py`:
```python
from __future__ import annotations

import asyncio
import unittest

from lucifer_engine.retry import is_transient_read_error, retry_read


class Error:
    def __init__(self, status_code=None, code="", message=""):
        self.status_code = status_code
        self.code = code
        self.args = (message,)

    def __str__(self):
        return self.args[0] if self.args else self.code


class Error:
    def __init__(self, status_code=None, code="", message=""):
        self.status_code = status_code
        self.code = code
        self.message = message

    def __str__(self):
        return self.message or self.code


class TransientClassificationTest(unittest.TestCase):
    def test_5xx_429_408_are_transient(self):
        for status in (500, 502, 503, 429, 408, 425):
            self.assertTrue(is_transient_read_error(Error(status_code=status)), status)

    def test_4xx_client_errors_are_not_transient(self):
        for status in (400, 401, 403, 404):
            self.assertFalse(is_transient_read_error(Error(status_code=status)), status)

    def test_network_codes_are_transient(self):
        for code in ("ETIMEDOUT", "ECONNRESET", "ECONNREFUSED", "EAI_AGAIN", "ENOTFOUND"):
            self.assertTrue(is_transient_read_error(Error(code=code)), code)

    def test_timeout_message_is_transient(self):
        self.assertTrue(is_transient_read_error(Error(message="read timeout")))

    def test_unknown_error_is_not_transient(self):
        self.assertFalse(is_transient_read_error(Error(message="permission denied")))


class RetryReadTest(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_returns_first_success(self):
        calls = []

        async def op():
            calls.append(1)
            return "ok"

        self.assertEqual(self.run_async(retry_read(op, sleep=_no_sleep)), "ok")
        self.assertEqual(len(calls), 1)

    def test_retries_transient_then_succeeds(self):
        attempts = []

        async def op():
            attempts.append(1)
            if len(attempts) < 3:
                raise Error(status_code=503)
            return "done"

        self.assertEqual(self.run_async(retry_read(op, sleep=_no_sleep)), "done")
        self.assertEqual(len(attempts), 3)

    def test_gives_up_after_retries(self):
        async def op():
            raise Error(status_code=500)

        with self.assertRaises(Error):
            self.run_async(retry_read(op, retries=2, sleep=_no_sleep))

    def test_does_not_retry_non_transient(self):
        attempts = []

        async def op():
            attempts.append(1)
            raise Error(status_code=403)

        with self.assertRaises(Error):
            self.run_async(retry_read(op, sleep=_no_sleep))
        self.assertEqual(len(attempts), 1)

    def test_on_retry_receives_attempt_and_delay(self):
        events = []

        async def op():
            raise Error(status_code=500)

        async def run():
            with self.assertRaises(Error):
                await retry_read(op, retries=1, base_delay_ms=100, on_retry=events.append, sleep=_no_sleep)

        self.run_async(run())
        self.assertEqual(events[0]["attempt"], 1)
        self.assertGreaterEqual(events[0]["delay_ms"], 100)


async def _no_sleep(_seconds):
    return None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_retry.py"`
Expected: FAIL with `ModuleNotFoundError: No module named 'lucifer_engine.retry'`

- [ ] **Step 3: Implement `LUCIFER-ENGINE/lucifer_engine/retry.py`**

Port of `retry_read.js`:
- transient when status in {408, 425, 429} or >= 500; non-transient when 400-499 otherwise; fall back to network codes / message regexes.
- delays: honor a numeric `Retry-After` header when available (`error.response.headers["retry-after"]` or `error.headers`), capped at `max_delay_ms`; else exponential `base_delay_ms * 2**attempt` plus up to one base of random jitter, capped.
- `on_retry({attempt, delay_ms, error})` is best-effort (exceptions ignored).
- `sleep` is injectable for tests.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_retry.py"`
Expected: OK

---

### Task 10: `crash_fingerprints.py` - grouped crash records

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/crash_fingerprints.py`
- Test: `LUCIFER-ENGINE/tests/test_crash_fingerprints.py`

**Interfaces:**
- Produces:
  - `MAX_SIGNATURES = 60`, `SNIPPET_LINES = 20`
  - `record_crash(error: BaseException | str, *, source: str = "process", store_path: Path, exit_code: int | None = None, snippet: list[str] | None = None, now_ms: int | None = None) -> dict`
  - `get_report(store_path: Path) -> dict` → `{"summary": {"unique_signatures", "total_crashes", "repeated_patterns", "store_path"}, "signatures": [...]}`
  - `clear_all(store_path: Path) -> dict`
  - `extract_signature(error, source="process") -> dict` (pure: `key`, `error_type`, `error_msg`, `top_frame`)

- [ ] **Step 1: Write the failing tests**

`LUCIFER-ENGINE/tests/test_crash_fingerprints.py`:
```python
from __future__ import annotations

import unittest

from lucifer_engine.crash_fingerprints import clear_all, get_report, record_crash
from tests.support import temp_dir


def crash(message):
    try:
        raise RuntimeError(message)
    except RuntimeError as error:
        return error


class CrashFingerprintsTest(unittest.TestCase):
    def test_first_crash_is_recorded(self):
        with temp_dir() as tmp:
            store = tmp / "crashes.json"
            entry = record_crash(crash("boom"), store_path=store)
            self.assertEqual(entry["count"], 1)
            self.assertEqual(entry["errorType"], "RuntimeError")
            self.assertTrue(store.exists())

    def test_same_signature_increments_count(self):
        with temp_dir() as tmp:
            store = tmp / "crashes.json"
            record_crash(crash("boom"), store_path=store)
            entry = record_crash(crash("boom"), store_path=store)
            self.assertEqual(entry["count"], 2)

    def test_different_messages_are_different_signatures(self):
        with temp_dir() as tmp:
            store = tmp / "crashes.json"
            record_crash(crash("boom"), store_path=store)
            record_crash(crash("bang"), store_path=store)
            self.assertEqual(get_report(store)["summary"]["uniqueSignatures"], 2)

    def test_report_totals(self):
        with temp_dir() as tmp:
            store = tmp / "crashes.json"
            record_crash(crash("boom"), store_path=store)
            record_crash(crash("boom"), store_path=store)
            record_crash(crash("bang"), store_path=store)
            summary = get_report(store)["summary"]
            self.assertEqual(summary["totalCrashes"], 3)
            self.assertEqual(summary["repeatedPatterns"], 1)

    def test_store_caps_signatures(self):
        with temp_dir() as tmp:
            store = tmp / "crashes.json"
            for i in range(70):
                record_crash(crash(f"unique-{i}"), store_path=store)
            self.assertEqual(len(get_report(store)["signatures"]), 60)

    def test_clear_all_empties_store(self):
        with temp_dir() as tmp:
            store = tmp / "crashes.json"
            record_crash(crash("boom"), store_path=store)
            clear_all(store)
            self.assertEqual(get_report(store)["summary"]["totalCrashes"], 0)

    def test_string_errors_are_accepted(self):
        with temp_dir() as tmp:
            entry = record_crash("something broke", store_path=tmp / "c.json")
            self.assertEqual(entry["errorType"], "ProcessEvent")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_crash_fingerprints.py"`
Expected: FAIL with `ModuleNotFoundError: No module named 'lucifer_engine.crash_fingerprints'`

- [ ] **Step 3: Implement `LUCIFER-ENGINE/lucifer_engine/crash_fingerprints.py`**

Port of `crash_fingerprinter.js`:
- signature key: `"{error_type}::{top_frame}::{error_msg[:80]}"`; top frame = first `at ...` stack line, normalized (keep only `file:line:col`), else the source, else `"unknown"`.
- store JSON `{"version": 1, "signatures": [...]}`; atomic write (temp + replace); trim to `MAX_SIGNATURES` by lowest count then oldest `lastSeen`.
- `errorType` for string errors: `"ProcessEvent"`.
- Report summary keys in camelCase to match the JS tooling (`uniqueSignatures`, `totalCrashes`, `repeatedPatterns`, `storePath`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_crash_fingerprints.py"`
Expected: OK

---

### Task 11: Integrate the engine into `Lucifer.py`

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/runtime.py`
- Modify: `Lucifer.py` (imports, `open_storage`, `build_bot`, `main`, `__main__`)
- Modify: `commands/server.py` (health score in the reply)
- Test: `LUCIFER-ENGINE/tests/test_integration.py`

**Interfaces:**
- Consumes: everything from Tasks 2-10.
- Produces: `lucifer_engine.runtime` module-level state used by `commands/server.py`:
  - `started_at_ms: int`, `last_event_at_ms: int | None`, `cookie_count: int`, `e2ee_expected: bool`, `e2ee_connected: bool`, `restart_times: list[int]`
  - `touch_event() -> None`, `snapshot() -> dict`

- [ ] **Step 1: Write the failing test** (`LUCIFER-ENGINE/tests/test_integration.py`)

Test `runtime.snapshot()` keys exist and `touch_event` updates `last_event_at_ms`; test that the `/server` health wiring function `lucifer_engine.runtime.health_inputs(now_ms=...)` returns a dict accepted by `score_session`. (The bot-framework wiring itself is verified by the manual run in Step 5.)

- [ ] **Step 2: Run it and see it fail**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE -p "test_integration.py"`
Expected: FAIL (`lucifer_engine.runtime` missing).

- [ ] **Step 3: Implement `runtime.py` and wire `Lucifer.py`**

`runtime.py`: process-wide state above; `health_inputs(now_ms=None)` builds the `score_session` state from runtime + `bot` metrics values pushed by Lucifer.py (`e2ee_connected` updated from `bot.metrics.snapshot().connection_state == "connected"`).

In `Lucifer.py`:
1. After `CONFIG` is loaded, insert the engine path:
   ```python
   ENGINE_DIR = Path(__file__).resolve().parent / "LUCIFER-ENGINE"
   if str(ENGINE_DIR) not in sys.path:
       sys.path.insert(0, str(ENGINE_DIR))
   from lucifer_engine import instance_lock, resilience, runtime, session_hold, watchdog
   ```
   (import at top after other third-party imports; `sys` already imported).
2. `AppStateSessionStorage.load`: parse JSON, then `check = security.validate_appstate(items)`; when not ok raise `SessionStorageError(f"{self.path}: {check.reason}")`; use `check.cookies` for the header; set `runtime.cookie_count = check.count`. `cookies_to_header` keeps accepting the dict shapes (plain dict path bypasses cookie validation of identity, but validation applies to the list form).
3. `build_bot`: keep as-is except pass nothing new; auto-lock guard and middleware:
   - create `auto_lock = AutoLock(CONFIG.get("protection", {}).get("autoLock"))` when `_env_flag("AUTO_LOCK", "1")`
   - in `gate_and_log`, after the mqtt gate: if `event.kind == "message"` and `event.text.startswith(PREFIX)` and not `auto_lock.check(event.sender_id or event.sender_jid)`: log once and return.
4. `main`:
   - acquire the instance lock first (`Path(".state/instance.lock")`, released in `finally`); on `InstanceLockError` print and `raise SystemExit(1)`.
   - read the hold; if active: print `describe_hold` and `raise SystemExit(1)` (Railway restarts are cheap and send no Facebook traffic until it expires).
   - start the watchdog task around `bot.run()`:
     ```python
     async def _watchdog_loop(bot):
         breaches = {"memory": 0, "loop": 0}
         while True:
             await asyncio.sleep(60)
             state = {...gather from runtime + bot.metrics + psutil-if-available...}
             decision = watchdog.decide(state)
             if action == "gc": gc.collect() + breaches
             elif action == "warn": print
             elif action == "reconnect_e2ee": print("watchdog: E2EE down; restart requested")
             elif action == "restart": print; os._exit(1)   # Railway restarts the container
     ```
     RSS via `psutil` when installed, else `0` (check passes); loop lag measured by comparing sleep drift (`expected = 60s`, `lag = elapsed - expected` in ms as p99 proxy).
   - on `BotError`: `failure = resilience.classify_failure(exc)`; if `failure.hold`: `record = session_hold.begin_hold(HOLD_PATH, reason=failure.code or failure.kind, detail=failure.message)`; print `describe_hold`; `raise SystemExit(1)`.
   - keep the existing E2EE fallback for non-hold failures.
   - `finally`: release the lock when acquired.
5. `__main__` exception hook: on unexpected exception, `crash_fingerprints.record_crash(exc, store_path=Path("data/crash-fingerprints.json"))` and print the report summary, then re-raise.

In `commands/server.py`: after the existing lines, append:
```python
from lucifer_engine.health import score_session
from lucifer_engine import runtime
health = score_session(runtime.health_inputs())
...
f"health: {health['score']}/100 ({health['label']})"
```

- [ ] **Step 4: Run engine tests and the bot build check**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE`
Expected: OK (all test modules)

Run: `python -c "import sys; sys.path.insert(0, r'E:\ZAO-PY\ZAO'); import os; os.environ.setdefault('FB_COOKIES','c_user=0'); import ZAO; ZAO.build_bot()"`
Expected: startup line prints, no exception.

- [ ] **Step 5: Live smoke test**

Run: `python Lucifer.py` for a few seconds with the real `appstate.json` + `.state` bridge; expect `Bridge login succeeded` / `E2EE connected` and no traceback, then stop it.
Expected: same output as before the change plus an `[engine]` line.

---

### Task 12: Documentation and final verification

**Files:**
- Modify: `README.md`
- Modify: `LUCIFER-SETTINGS.example.json`

- [ ] **Step 1: Document the engine in `README.md`**

Add a `## LUCIFER-ENGINE` section: module list with one line each, how to run tests, the optional settings (`protection.autoLock`, `AUTO_LOCK`), and the hold file location (`.state/session-hold.json`) with how to clear it (`delete the file`) after fixing a session.

- [ ] **Step 2: Add the optional settings to the example**

`LUCIFER-SETTINGS.example.json` gains:
```json
"protection": {
  "autoLock": {
    "enable": true,
    "maxCommands": 15,
    "windowSeconds": 30,
    "unlockAfterMinutes": 10,
    "senderMaxCmds": 10,
    "senderWindowSeconds": 20
  }
}
```

- [ ] **Step 3: Full verification**

Run: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE`
Expected: OK

Run: `python -c "import sys; sys.path.insert(0, r'E:\ZAO-PY\ZAO'); import os; os.environ.setdefault('FB_COOKIES','c_user=0'); import ZAO; ZAO.build_bot()"`
Expected: startup line prints, no exception.
