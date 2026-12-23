# AddLock + fast add port Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Port the old ZAO `addlock` command and `fast_add` engine into LUCIFER-ENGINE (Python), including a Go bridge `addUserToGroup` RPC (Lightspeed label 23) with an HTTP fallback.

**Architecture:** `lucifer_engine/fast_add.py` (LS helpers + `FastAdder`: bridge RPC first, HTTP fallback), `lucifer_engine/addlock.py` (`AddLockManager`: config store with `.bak`, UID resolution, per-thread queue/worker with retry + generation guards, leave-event dedup, membership verification via injected callbacks), `commands/addlock.py` (bot command), wiring in `Lucifer.py` (raw Lightspeed table events tapped via a `parse_bridge_event` wrapper installed on the library module, membership via `_all_thread_data`, HTTP add via `_core._utils`). The Go bridge gains an `addUserToGroup` RPC in `add-participant.patch`, applied at Docker build only when upstream lacks it (same pattern as `icdc-fix.patch`).

**Tech Stack:** Python 3.10+, stdlib + httpx (already a fbchat-v2 dependency), Go bridge (messagix `AddParticipantsTask`).

**Spec:** Old implementations: `E:\Zao2\Zao2.3.1\Zao2.3.5\Zao2.3.5\SCRIPTS\ZAO-CMDS\addlock.js` and `LUCIFER-ENGINE\fast_add.js` (+ `tests\fast_add.test.js`).

## Global Constraints

- Stdlib + httpx in the engine; never log message content or cookie values.
- Tests: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE`.
- E:\ZAO-PY is not a git repo - no commit steps.
- Bridge patch must never fail the Docker build; absence of the RPC falls back to HTTP in Python.
- Leave events only from regular (Lightspeed) threads; bot-removed events never compensated.

## Review Focus

- Timeout-uncertain adds must be membership-verified before consuming a compensation or rotating the account.
- Duplicate leave events (same message id / 5s fallback window) must not double-queue.
- Clearing a group must stop an in-flight worker (generation guard).
- Commands stay admin-only (registrar default) and the typo guard must not fire live lookups for plain words.

---

### Task 1: `fast_add.py`

**Files:** Create `LUCIFER-ENGINE/lucifer_engine/fast_add.py`; Test `LUCIFER-ENGINE/tests/test_fast_add.py`.

**Interfaces:**
- `LS_VERSION_ID = "24502707779384158"`, `LS_APP_ID = "772021112871879"`
- `generate_offline_threading_id(now_ms=None, random_fn=None) -> str`
- `build_ls_add_request(uids, thread_id, *, request_id, task_id, otid) -> {"form": str, "request_id": int, "contacts": [...]}`
- `parse_ls_resp(message, request_id) -> payload | None`
- `has_ls_error(payload) -> bool`
- `class FastAdder(bridge_add=None, http_add=None, *, timeout_ms=1500, fallback_timeout_ms=2500, log=None)` with `async add(uid, thread_id) -> {"via", "ms"}` and `async add_many(uids, thread_id) -> {"via", "ms"}`. `bridge_add(thread_id, uids)` and `http_add(thread_id, uids)` are async callables. Raises `AddTimeoutError` (with `uncertain=True`) when both paths time out.

- [ ] Tests (RED): LS request shape; otid numeric; parse_ls_resp matching/ignoring; has_ls_error variants; bridge success returns via=bridge and cleans up; bridge failure falls back to HTTP; timeout falls back (fake sleep-free clock via small timeouts); disconnected bridge skipped; no bridge -> HTTP direct; both failing raises.
- [ ] Implement (GREEN).
- [ ] Run module tests.

### Task 2: `addlock.py` engine

**Files:** Create `LUCIFER-ENGINE/lucifer_engine/addlock.py`; Test `LUCIFER-ENGINE/tests/test_addlock.py`.

**Interfaces:**
- Constants: `ADD_TIMEOUT_MS=1500`, `INFO_TIMEOUT_MS=1200`, `RETRY_MIN_MS=200`, `RETRY_MAX_MS=1500`, `VERIFY_TIMEOUT_MS=700`, `TIMEOUT_VERIFY_TIMEOUT_MS=900`, `MAX_UNCONFIRMED_VERIFY=1`.
- `normalize_uid(value) -> str`, `unique_ids(values) -> list[str]`, `extract_uid(raw) -> str | None`, `async resolve_facebook_uid(raw, *, get_html=None) -> str | None` (get_html injectable; default httpx GET with Chrome UA).
- `is_already_member_text(text) -> bool`, `is_group_full_text(text) -> bool`.
- `extract_removed_ids(event: dict) -> list[str]` handling FCA logMessageData shapes and bridge raw LSTable (`LSRemoveParticipantFromThread` rows with ThreadKey/ParticipantId).
- `class AddLockStore(path)` with `load() -> dict`, `save(cfg)`, `group(tid)`, `normalize_group(data)`.
- `class AddLockManager(store, *, add_fn, membership_fn=None, bot_id="", now_fn=time.time, sleep=asyncio.sleep)` with:
  - `configure(tid, uids)`, `set_enabled(tid, enabled)`, `clear(tid)`, `status(tid)`, `list_groups()`
  - `async attempt_account(tid, uid) -> dict` (statuses: success, success-existing, failed, uncertain, unconfirmed, full)
  - `async run_worker(tid)`, `queue_leave(tid, count) -> int`, `async on_leave(tid, removed_ids) -> bool`, `handle_raw_event(event: dict) -> bool` (dedup + bot-removed guard + queue)

- [ ] Tests (RED): uid extraction variants (raw id, profile.php?id=, facebook.com/<id>, ?id=, junk); resolve via injected html; store save/load + bak fallback; configure/status/list/clear semantics; attempt success removes account and consumes queue; already-member + membership confirmed = success-existing; already-member unconfirmed twice = failed; timeout + absent = failed; timeout + unknown = uncertain (account kept); group full text; worker rotates failed account to back; worker stops when disabled mid-run (generation); duplicate leave dedup; bot-removed ignored; raw LSTable extraction.
- [ ] Implement (GREEN).
- [ ] Run module tests.

### Task 3: Command + Lucifer.py wiring

**Files:** Create `commands/addlock.py`; Modify `Lucifer.py`, `LUCIFER-SETTINGS.json`, `LUCIFER-SETTINGS.example.json`.

- [ ] `commands/addlock.py`: register `addlock` (aliases: memberlock) with subcommands on/off/status/list/clear, `Group:<id>` targeting, UID/link resolution via manager, typo guard, Arabic replies ported from JS.
- [ ] `Lucifer.py`: build `ADDLCOK` manager with FastAdder (bridge RPC via `bot._listener.actions._call("addUserToGroup", ...)` wrapped with timeout, HTTP fallback using `_core._utils.formAll/post_form_json_async` log:subscribe form), membership_fn via `_all_thread_data` exportMemberListToJson, bot_id from session FacebookID; install raw-event tap by wrapping `fbchat_v2._messaging._bot.parse_bridge_event` to feed `manager.handle_raw_event` through `loop.call_soon_threadsafe`; expose `manager` for the command module via `bot` attribute.
- [ ] Settings: `addLock: {enabled: true}` in both JSONs.
- [ ] Verify: full suite, build_bot, dispatch check with fake bot (configure/status via `.addlock`).

### Task 4: Go bridge `add-participant.patch` + local rebuild

**Files:** Create `add-participant.patch`; Modify `Dockerfile`.

- [ ] In the reference clone, add `AddParticipants` to `bridge/messages.go` and the `addUserToGroup` case to `bridge/main.go`; `go build` must pass; generate the patch (`git diff` for those two files).
- [ ] `Dockerfile`: copy the patch, strip CR, apply only when `addUserToGroup` is absent upstream; never fail the build.
- [ ] Rebuild local `.state/fbchat-bridge-e2ee.exe` from the patched clone (keeps the ICDC-patched meta) and smoke-test the bot connects.

### Task 5: Docs + final verification

- [ ] README section for addlock/fast add; run full suite; live smoke test.
