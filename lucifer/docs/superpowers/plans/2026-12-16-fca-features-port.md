# FCA features port (humanizer, appstate backup, broadcast) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Port the three FCA features agreed on (command humanizer, appstate backup guard, rate-limited broadcast) into LUCIFER-ENGINE and wire the humanizer and backup into ZAO.

**Architecture:** Three new/extended engine modules with stdlib-only tests: `lucifer_engine/humanize.py` (middleware component), `lucifer_engine/broadcast.py` (outgoing helper), and `security.ensure_appstate_backup` (startup guard). Lucifer.py wires the humanizer into the existing middleware and runs the backup at startup.

**Tech Stack:** Python 3.10+, stdlib `unittest`, asyncio.

**Spec:** FCA analysis from conversation: `humanize` (delay + typing + cooldown + cap), `sessionGuard` lite (backup/corruption guard), `sendBroadcast` (paced multi-thread send). `e2ee_accounts` is explicitly out of scope.

## Global Constraints

- Stdlib only; Python 3.10+; `from __future__ import annotations`.
- Tests: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE`.
- E:\ZAO-PY is not a git repo - no commit steps, verification instead.
- Never log message content unless `log_message_content` is true.

## Review Focus

- Humanizer must never delay non-command chat, must not delay the same command beyond cooldown, and a failing typing indicator must not break command handling.
- Backup must never replace a good `.bak` with a smaller/truncated appstate.
- Broadcast must isolate per-target failures and never exceed the configured pacing.

---

### Task 1: `humanize.py` + middleware wiring

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/humanize.py`
- Test: `LUCIFER-ENGINE/tests/test_humanize.py`
- Modify: `Lucifer.py` (middleware), `LUCIFER-SETTINGS.example.json`, `LUCIFER-SETTINGS.json`

**Interfaces:**
- Produces: `DEFAULTS: dict`, `class Humanizer` with
  `__init__(config=None, *, prefix="/", now_fn=time.monotonic, random_fn=random.uniform)`,
  `async process(text, thread_id, *, typing=None, is_group=False, sleep=asyncio.sleep) -> bool`
  (True = may run), `stats() -> dict`, `reset() -> None`.

- [ ] **Step 1: Failing tests** - cover: non-command text returns True immediately; first command returns True after one sleep within [min,max]; same command within cooldown returns False; a different command passes (perCommand); per-thread isolation; global cap drops after maxPerMinute; typing called True then False; typing failure does not raise; stats counts accepted/dropped.
- [ ] **Step 2: Verify RED.**
- [ ] **Step 3: Implement** - port the FCA humanizer semantics: cooldown keyed per thread and per command name, `reset_ms` idle reset of cooldown state, sliding 60s accepted window, delay random in `react_delay_ms`, typing on for the delay then off.
- [ ] **Step 4: Verify GREEN.**
- [ ] **Step 5: Wire into Lucifer.py** - create `Humanizer(CONFIG.get("humanize"), prefix=PREFIX)` when `HUMANIZE` env flag is on; in the middleware after logging, for `event.kind == "message"`: `if not await humanizer.process(event.text, event.target, typing=typing, is_group=event.thread_type == 2): return` with a suppressed typing error. Add the `humanize` block to both settings JSONs.
- [ ] **Step 6: Verify** - suite + `python -c "...import ZAO; ZAO.build_bot()"`.

### Task 2: `security.ensure_appstate_backup` + startup wiring

**Files:**
- Modify: `LUCIFER-ENGINE/lucifer_engine/security.py`
- Test: `LUCIFER-ENGINE/tests/test_security.py`
- Modify: `Lucifer.py` (`open_storage`)

**Interfaces:**
- Produces: `ensure_appstate_backup(path, backup_path=None) -> str` returning `created | refreshed | kept | skipped`; compares cookie counts and never replaces a valid larger backup with a smaller one.

- [ ] **Step 1: Failing tests** - no backup yet => created; valid backup with more cookies => kept; current file larger => refreshed; corrupt current file => skipped; corrupt backup => refreshed.
- [ ] **Step 2: Verify RED.**
- [ ] **Step 3: Implement** - read JSON, count usable cookies (dict entries with key/name+value, both shapes), write `.bak` atomically when appropriate.
- [ ] **Step 4: Verify GREEN.**
- [ ] **Step 5: Wire** - `open_storage()` calls `security.ensure_appstate_backup(appstate)` when the appstate file is used and logs the result once.
- [ ] **Step 6: Verify** - suite + build check.

### Task 3: `broadcast.py`

**Files:**
- Create: `LUCIFER-ENGINE/lucifer_engine/broadcast.py`
- Test: `LUCIFER-ENGINE/tests/test_broadcast.py`

**Interfaces:**
- Produces: `async def send_broadcast(bot, text, targets, *, delay_ms=2000, parallel=1, on_each=None, sleep=asyncio.sleep) -> dict` returning `{"sent": [{"target", "message_id"}], "failed": [{"target", "error"}], "total": int}`.

- [ ] **Step 1: Failing tests** - all succeed => sent list with ids; one target raises => failed entry, others sent; delay applied between batches (injected sleep records); parallel=2 sends two at once; empty targets => total 0; on_each called per target.
- [ ] **Step 2: Verify RED.**
- [ ] **Step 3: Implement** - batch targets by `parallel`, `asyncio.gather` per batch, sleep `delay_ms/1000` between batches (not after the last), never let one failure cancel others.
- [ ] **Step 4: Verify GREEN.**

### Task 4: Documentation and final verification

- [ ] Update README (`LUCIFER-ENGINE` table + humanize settings), run the full suite and a live smoke test.
