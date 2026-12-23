# SDD ledger — plan: E:\ZAO-PY\ZAO\docs\superpowers\plans\2026-12-17-all-commands-port.md

Pre-flight: replies/games independent; locks/control consume injected thread_info/change_nickname fns wired in Task 5/7; engine_manager consumed by engine+cp commands (Tasks 8); go patch independent. No signature conflicts beyond those noted.
Ruling: no git worktree/branch (E:\ZAO-PY is not a git repo) — execute in place, verification replaces commits — cost if wrong: no VCS rollback.
Ruling: cpControlState motors (normal/smart periodic) are used only by the webpanel (excluded) — not ported; nicknameLock/nameLock/nicknameProtection are ported.
Task 1: complete (tests: test_games.py + test_replies.py OK; data extracted mechanically via Node, counts 16/63/20/20/30).
Task 2: complete (tests: test_control_state.py → Ran 6 tests, OK).
Task 3: complete (tests: test_locks.py → Ran 8 tests, OK).
Task 4: Ruling: stop() cancelled the running finale task; _cancel now skips the current task and stop_all no longer persists deletions (shutdown vs stop) — cost if wrong: none.
Task 4: complete (tests: test_auto_engine.py → Ran 17 tests, OK).
Task 5: Ruling: router middleware only runs for matched routes, so pre-router duties (activity/lock/dot/replies) moved into a dispatch wrapper that always runs — cost if wrong: bare replies would be dropped again.
Task 5: complete (registrar metadata + runtime lock/silent/e2eedot states + managers wired; dispatch checks OK).
Task 6: complete (eightball/flags/truth/trivia/help/info/uid/restart/lock/silent/e2eedot + upgraded ping/server; dispatch-verified incl. games reply loop).
Task 7: complete (adminadd/cookie/note/out/nm/nicknames/groupimg/akekage; dispatch-verified; test admin removed from settings afterwards).
Task 8: complete (engine command + cp panel main/group/dm/request flows dispatch-verified).
Task 9: complete (tests: test_song.py → Ran 6 tests, OK).
Task 10: complete (Go build OK; remove-participant.patch applies to pristine main; local bridge rebuilt with both patches; Dockerfile detection added).
Task 11: complete (tests: full suite → Ran 230 tests, OK; live smoke test → E2EE connected, bot running on new bridge).

