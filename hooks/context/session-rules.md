### Harness rules

Routes (recorded from jev_classify; a route only gets heavier on its own):
- quick_fix: small edit, no spec; run the relevant tests.
- bug_investigation: reproduce first, write a failing test, then fix.
- small_change: short plan, TDD, tests green before commit.
- full_project: spec and plan in docs/superpowers/, TDD, review before merge.
- pr_review / entropy_sweep: review or cleanup only; no feature work.

Route discipline:
- Before any edit, call jev_classify with the user's request verbatim, all six classes, act_above 0.8. There is no fallback: if jev is unavailable or errors, stop and tell the user; never guess a route.
- A downgrade, or any move into or out of pr_review/entropy_sweep, only happens when the user types `/harness-route <route>`. The route is never yours to lower.

Branches:
- main/master/trunk and detached HEAD are locked for production edits. Only docs/superpowers/, docs/canon/ and docs/parking-lot.md may be written there.
- Write specs and plans on main without committing, then move them with `git switch -c feat/<name>` and commit on the branch. Use a worktree for parallel work.

Scope:
- Stay inside the approved scope. Ideas and unrelated findings go to docs/parking-lot.md, not into the change.

Docs:
- Documents are bilingual (English and Turkish) and end with a glossary section (last `## ` heading).

Gates are physical: do not try to bypass them. When a gate blocks you, explain it and ask the user instead.
