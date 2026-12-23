# All old-ZAO commands port Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Port every command from `E:\Zao2\Zao2.3.1\Zao2.3.5\Zao2.3.5\SCRIPTS\ZAO-CMDS` (26 files; addlock already ported) into the Python ZAO, including the engine/controller behind them.

**Architecture:** New engine modules `games.py` (data/logic), `replies.py` (reply-session registry), `control_state.py` (cpControlState nickname/name locks + protection + smart-motor activity), `locks.py` (NM poller, nicknames cycler, DM nick lock), `auto_engine.py` (handler engine: tick loop, pause/finale/leave, persistence), `groupimg.py` (image lock store). `commands/*.py` one file per command. `Lucifer.py` middleware gains (in JS order): human-activity note → manual-lock gate → e2ee-dot → reply dispatch → existing gates; silent mode wraps `bot.send_text` during dispatch. Go bridge gains `removeUserFromGroup` RPC in `remove-participant.patch` (HTTP fallback when absent). Motors from cpControlState are webpanel-only and are not ported.

**Tech Stack:** Python 3.10+, fbchat-v2 (features via session dict), httpx, Go bridge patch.

**Spec:** Source commands in `SCRIPTS\ZAO-CMDS` (8ball, adminadd, akekage, cookie, cp, e2eedot, engine, flags, groupimg, help, info, lock, nicknames, nm, note, out, ping, restart, server, song, truth, uid, صامت, صواب_خطأ, قفل) + engine code in `LUCIFER-ENGINE\handler.js` / `cpControlState.js` / `groupImgLocks.js`.

## Global Constraints

- Stdlib + httpx only in the engine; never log message content or cookie values.
- Tests: `python -m unittest discover -s LUCIFER-ENGINE/tests -t LUCIFER-ENGINE`.
- Not a git repo: no commit steps.
- Every Facebook call wrapped; failures reply in Arabic like the originals and never crash dispatch.
- fbchat-v2 has no nickname read API and no thread-info participants list except member export: nickname reads degrade to {} (documented per feature).

## Review Focus

- Reply sessions must expire and must not hijack unrelated replies (exact message-id match first, single-fresh fallback only).
- Manual lock must block non-admins before reply handlers, but human activity (engine resume) still counts.
- Engine finale must never leave a group when its send was silent-suppressed.
- Cookie update must validate a login session before overwriting appstate.json.

---

### Task 1: `games.py` + `replies.py`

**Files:** Create `LUCIFER-ENGINE/lucifer_engine/games.py`, `LUCIFER-ENGINE/lucifer_engine/replies.py`; Tests `test_games.py`, `test_replies.py`.
**Interfaces:** games: `ANSWERS_8BALL`, `FLAGS`, `TRUTHS`, `DARES`, `QUESTIONS`, `normalize_answer(s)`, `pick(rng)`. replies: `class ReplyRegistry(ttl_ms=..., max_entries=...)` with `register(message_id, *, author, thread_id, kind, data)`, `dispatch(reply_to_id, sender_id, thread_id) -> dict | None` (consumes).

- [ ] RED tests: normalization (Arabic variants), picks, registry exact-match consume, wrong author no-match, single-fresh fallback, expiry, cap eviction.
- [ ] Implement; GREEN.

### Task 2: `control_state.py`

**Files:** Create `LUCIFER-ENGINE/lucifer_engine/control_state.py`; Test `test_control_state.py`.
**Interfaces:** `class ControlState(path, *, thread_info_fn, change_nickname_fn, user_info_fn=None, now_fn=time.time, sleep=asyncio.sleep)`:
`set_name_lock/stop_name_lock/get_name_lock`, `async set_nickname_lock(tid, scope, nickname)`, `stop_nickname_lock(tid)`, `async set_nickname_protection(tid) -> int`, `stop_nickname_protection(tid)`, `note_activity(tid)`, `get_status(tid)`, `async restore()` (start timers for persisted locks). thread_info_fn(tid) -> {"participants": [...], "nicknames": {...}}.

- [ ] RED tests: store roundtrip, template render ({name}/{index}/{id}), bot-scope only writes when changed, protection restores changed nicknames, stop clears.
- [ ] Implement; GREEN.

### Task 3: `locks.py` (NM + nicknames cycler + DM nick lock)

**Files:** Create `LUCIFER-ENGINE/lucifer_engine/locks.py`; Test `test_locks.py`.
**Interfaces:** `class GroupLocks(*, thread_info_fn, set_title_fn, change_nickname_fn, bot_id_fn, now_fn, sleep)`:
`async start_nm(tid, name)`, `stop_nm(tid)`, `nm_state(tid)`; `async start_nicknames(tid, nickname, interval_ms)`, `stop_nicknames(tid)`, `nicknames_state(tid)`; `async start_dm_nick_lock(tid, nickname=None)`, `async stop_dm_nick_lock(tid) -> bool`, `dm_nick_lock(tid)`.

- [ ] RED tests: NM restores changed name on poll tick (fake sleep loop step), cycler changes one differing member, DM lock requires nickname when unreadable, DM stop restores originals when known.
- [ ] Implement with asyncio tasks; GREEN.

### Task 4: `auto_engine.py`

**Files:** Create `LUCIFER-ENGINE/lucifer_engine/auto_engine.py`; Test `test_auto_engine.py`.
**Interfaces:** `parse_engine_args(raw, prefix=".") -> dict`, `direct_engine_raw_text(text, prefix) -> str`, `class EngineManager(state_path, *, send_fn, typing_fn=None, leave_fn=None, thread_info_fn=None, admin_targets=(), now_fn=time.time, sleep=asyncio.sleep)`:
`async start(tid, message, config)`, `stop(tid) -> bool`, `state(tid)`, `note_human_activity(tid)`, `async restore()`, `format_delay(ms)`, `status_delay(state)`.
Constants: `ENGINE_MAX_CONSECUTIVE=1`, `ENGINE_SILENCE_MS=16min`, `ENGINE_MAX_SEND_FAILURES=5`.

- [ ] RED tests: parse flags (fixed/random/range/errors), start sends first message then pauses (cap=1), human activity resumes before finale, finale fires after silence (send finale, report admins, leave group), silent-suppressed finale does not leave, persist/restore paused engine.
- [ ] Implement; GREEN.

### Task 5: Registrar metadata + runtime states + middleware

**Files:** Modify `commands/__init__.py`, `LUCIFER-ENGINE/lucifer_engine/runtime.py`, `Lucifer.py`.
**Interfaces:** `CommandRegistrar.command(..., category="", description="", usage="")` records `registrar.registry[name]`; runtime gains `manual_locked/manual_locked_by/manual_locked_at_ms`, `silent_mode`, `e2ee_dot_enabled`, `lock_bot/unlock_bot/lock_info`, `ping_count/ping_failures/visit_count/visit_failures`, `rss_mb()`.
Middleware order: touch → engine human activity → manual lock gate (messages) → e2ee dot → reply dispatch → mqtt gate → auto-lock → log → humanizer → silent-wrapped call_next.

- [ ] Wiring + dispatch checks for lock/silent/e2eedot/reply routing.

### Task 6: Simple commands batch

**Files:** Create `commands/eightball.py` (كرة8), `flags.py` (اعلام), `truth.py` (صراحة), `trivia.py` (صواب_خطأ), `help.py`, `info.py`, `uid.py`, `restart.py`, `lock.py` (lock/قفل), `silent.py` (صامت), `e2eedot.py`; upgrade `ping.py`, `server.py`.
**Interfaces:** games via replies registry sessions (kind flags/truth/trivia/help).

- [ ] Implement all; dispatch-verify each (fake bot script).

### Task 7: Feature commands batch

**Files:** Create `commands/adminadd.py`, `cookie.py`, `note.py`, `out.py`, `nm.py`, `nicknames.py`, `groupimg.py`, `akekage.py`; engine `lucifer_engine/groupimg.py`.
**Interfaces:** Lucifer.py helpers `_thread_info`, `_set_group_title`, `_change_nickname`, `_set_group_image`, `_leave_group`, `_add_bot_admin`, `_thread_members` (shared with snakes), stored on bot (_fast_adder, managers).

- [ ] Implement all; dispatch-verify; groupimg URL validation port (SSRF guards).

### Task 8: `engine` command + `cp` panel

**Files:** Create `commands/engine.py`, `commands/cp.py`.
**Interfaces:** engine command delegates to EngineManager; cp panel session state machine mirroring JS steps (main/requests/groups/dm/group actions) using replies registry kind=cp and the managers above.

- [ ] Implement; dispatch-verify main flows (panel open, navigate, close).

### Task 9: `song` command

**Files:** Create `commands/song.py`.
**Interfaces:** YouTube search scrape (ytInitialData port), fallback download chain (nixhost -> apis-store config -> nixhost retry), bounded download 25MB, send via ctx.send_file (regular) / ctx.send_audio (E2EE).

- [ ] Implement; unit-test pure parsers (duration, video id, initial-data extraction on fixture), dispatch-verify usage error path.

### Task 10: Go bridge `remove-participant.patch`

**Files:** Create `remove-participant.patch`; Modify `Dockerfile`.
**Interfaces:** RPC `removeUserFromGroup {threadId, contactId}` -> `RemoveParticipantTask` (label 140). Detection grep in build; never fail build.

- [ ] Patch reference clone, build, generate patch, verify pristine apply, rebuild local bridge, smoke test.

### Task 11: Docs + final verification

- [ ] README command table; full suite; live smoke test (.ping/.server/.help dispatch live if session healthy).
