# SDD ledger — plan: E:\ZAO-PY\ZAO\docs\superpowers\plans\2026-12-16-fca-features-port.md

Pre-flight: new modules are independent; `security.ensure_appstate_backup` extends an existing module consumed by Lucifer.py::open_storage - no signature conflicts.
Ruling: no git worktree/branch (E:\ZAO-PY is not a git repo) — execute in place, commit steps replaced by test runs — cost if wrong: no VCS rollback.
Task 1: complete (tests: test_humanize.py → Ran 10 tests, OK; wiring: .ping replied, duplicate dropped, .server replied).
Task 2: Ruling: backup wrote text-mode so line endings changed; fixed to byte-exact copy after a RED test — cost if wrong: none.
Task 2: complete (tests: test_security.py → Ran 15 tests, OK; appstate.json.bak is byte-identical to appstate.json).
Task 3: complete (tests: test_broadcast.py → Ran 7 tests, OK).
Task 4: complete (tests: full suite → Ran 109 tests, OK; live smoke test → E2EE connected, bot running).
