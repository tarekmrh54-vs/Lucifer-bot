# Protection features port (sleep hours, presence, visit/ping, owner guard) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Port `sleepHours`, `presence`, `visitNotification`, `autoPing` and `ownerGuard` from the old ZAO into LUCIFER-ENGINE and wire them into the bot.

**Architecture:** New engine modules `sleep_hours.py`, `presence.py`, `activity.py`, `owner_guard.py` composed by `protection.py`; `Lucifer.py` ticks the protection from the event middleware (so feature HTTP calls inherit the account transport context), suppresses typing during sleep hours, and runs the owner guard for regular group messages. Settings come from the old ZAO's `settings.json` values placed under `protection` plus `ownerGuard`.

**Tech Stack:** Python 3.10+, stdlib (`zoneinfo`, `unittest`, asyncio), optional `tzdata` for Windows IANA zones.

**Spec:** Conversation: sleep hours suppress ping/visit/presence but commands still reply; presence/window settings and intervals copied from old ZAO settings.

## Global Constraints

- Stdlib only in the engine (`tzdata` is a runtime data dependency for zoneinfo on Windows, added to requirements.txt).
- Tests: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE`.
- Never log message content or cookies.
- Facebook calls are wrapped in try/except and never break command handling.
- E:\ZAO-PY is not a git repo - no commit steps.

## Review Focus

- Sleep window must support wrap-around (e.g. 22→6) and never lock forever when start == end.
- A missing timezone database must not crash the bot (fallback to local time).
- Activity must be suspended while sleeping, and commands must still be answered while sleeping.
- Owner guard must never spam add-admin calls for one thread (cooldown) and never remove admins.

---

### Task 1: `sleep_hours.py`

**Files:** Create `LUCIFER-ENGINE/lucifer_engine/sleep_hours.py`; Test `LUCIFER-ENGINE/tests/test_sleep_hours.py`.

**Interfaces:** `class SleepHours(config=None, *, now_fn=time.time)` with `is_sleeping() -> bool`; config keys `enabled`, `start`, `end` (hours 0-23), `timezone` (IANA name).

- [ ] Tests (RED): disabled => never sleeping; 01-07 at 03:00 Cairo => sleeping; 12:00 => awake; wrap-around 22-06 at 23:00 => sleeping and at 05:00 => sleeping, 12:00 => awake; start == end => never sleeping; unknown timezone => falls back without raising.
- [ ] Implement (GREEN): resolve tz via `zoneinfo.ZoneInfo(name)`, on `ZoneInfoNotFoundError` use local time; window check with modulo wrap.
- [ ] Run the module tests.

### Task 2: `presence.py`

**Files:** Create `LUCIFER-ENGINE/lucifer_engine/presence.py`; Test `LUCIFER-ENGINE/tests/test_presence.py`.

**Interfaces:** `DEFAULTS` (`enabled`, `minIntervalMinutes`, `maxIntervalMinutes`, `onlineDurationMinMinutes`, `onlineDurationMaxMinutes`); `class Presence(config=None, *, now_fn=time.time, random_fn=random.uniform)` with `is_online() -> bool` and `reset()`.

- [ ] Tests (RED): disabled => always True; starts offline then online on first check; stays online until the online window elapses; goes offline for the interval window; windows honor min/max bounds (random_fn injection); reset restarts the cycle.
- [ ] Implement (GREEN): state machine alternating online/offline windows with random durations.
- [ ] Run the module tests.

### Task 3: `activity.py`

**Files:** Create `LUCIFER-ENGINE/lucifer_engine/activity.py`; Test `LUCIFER-ENGINE/tests/test_activity.py`.

**Interfaces:** `class Activity(settings, *, now_fn=time.time, random_fn=random.uniform)` with `due(*, awake: bool) -> list[str]` (names `visit`, `ping`), `mark_done(name)`, `next_due(name) -> float | None`.

- [ ] Tests (RED): first check not due (interval is in the future); due after the interval passes; `awake=False` returns nothing even when due; disabled activity never due; `mark_done` reschedules into [min,max]; intervals use the configured minutes.
- [ ] Implement (GREEN): per-activity `next_due` timestamps seeded at now + random(min,max); `due` returns sorted names with `next_due <= now`; `mark_done` reschedules.
- [ ] Run the module tests.

### Task 4: `owner_guard.py`

**Files:** Create `LUCIFER-ENGINE/lucifer_engine/owner_guard.py`; Test `LUCIFER-ENGINE/tests/test_owner_guard.py`.

**Interfaces:** `class OwnerGuard(*, cooldown_ms=60_000, now_fn=time.time)` with `take(thread_id) -> bool` and `reset()`.

- [ ] Tests (RED): first call for a thread passes; immediate second call is throttled; another thread passes; after the cooldown it passes again; reset clears.
- [ ] Implement (GREEN): per-thread last-attempt timestamps.
- [ ] Run the module tests.

### Task 5: `protection.py` coordinator

**Files:** Create `LUCIFER-ENGINE/lucifer_engine/protection.py`; Test `LUCIFER-ENGINE/tests/test_protection.py`.

**Interfaces:** `class Protection(protection_settings, *, owner_settings=None, now_fn=time.time, random_fn=random.uniform)` exposing `sleep_hours`, `presence`, `activity`, `owner_guard`, `is_sleeping()`, `is_online()` (presence and not sleeping), `due_activities()`, `mark_done(name)`, `should_ensure_owner(thread_id)`.

- [ ] Tests (RED): composition returns the sub-objects; `is_online` False while sleeping; `due_activities` suspended while sleeping; owner checks throttled.
- [ ] Implement (GREEN) as a thin composition.
- [ ] Run the module tests.

### Task 6: Wire into Lucifer.py + settings + docs

**Files:** Modify `Lucifer.py` (middleware, helpers, settings), `LUCIFER-SETTINGS.json`, `LUCIFER-SETTINGS.example.json`, `requirements.txt` (tzdata), `README.md`.

- [ ] `Lucifer.py`: build `PROTECTION = Protection(CONFIG.get("protection") or {}, owner_settings=CONFIG.get("ownerGuard") or {})`; `_session(bot)` helper reading `bot._listener.dataFB`; middleware: suppress typing while sleeping, tick due activities as tasks (`_visit_notifications`, `_ping_session`), owner guard for regular group messages; owner id resolution `ownerGuard.ownerId` → first admin → `OWNER_ID` env.
- [ ] Settings copied from old ZAO: `protection.sleepHours` (enabled, 1-7, Africa/Cairo), `protection.presence` (35/240, 36/143), `protection.visitNotification` (15/120), `protection.autoPing` (10/25), `ownerGuard` (enabled, cooldownMs 60000).
- [ ] Verify: full suite, bot build, live smoke test with E2EE.
