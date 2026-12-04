### Harness rules

Routes (recorded from jev_classify; a route only gets heavier on its own):
- quick_fix: open a feature branch, then TDD.
- bug_investigation: superpowers:systematic-debugging, then TDD.
- small_change: short plan (at most 5 tasks), then TDD; production edits are denied without a plan.
- full_project: brainstorming, ADR, spec, writing-plans (on main, uncommitted); then `git switch -c feat/<name>`, commit, and get a harness_review spec-plan PASS. Production edits are denied before spec + plan + PASS.
- pr_review / entropy_sweep: route to their skill; production edits are denied. Each cleanup an entropy sweep finds is reclassified as its own job (usually quick_fix) and passes its own gates.
- Every route ends with the pre-PR chain: tests, walkthrough, auditors, harness_review tdd, harness_attest, harness_push, harness_pr_create.

Route discipline:
- Before any edit, call jev_classify exactly as the "jev_classify call" line above (and the "No route yet" hint) shows: `state` is the user's latest request verbatim, `question` and `options` are copied unchanged, act_above 0.8. A changed question or option description is not recorded. If jev finds no fitting route, the route is full_project. There is no fallback: if jev is unavailable or errors, stop and tell the user; never guess a route.
- A downgrade, or any move into or out of pr_review/entropy_sweep, only happens when the user types `/harness-route <route>`. The route is never yours to lower.

Branches:
- main/master/trunk and detached HEAD are locked for production edits. Only docs/superpowers/, docs/canon/ and docs/parking-lot.md may be written there.
- Write specs and plans on main without committing, then move them with `git switch -c feat/<name>` and commit on the branch. Use a worktree for parallel work.

Scope:
- Stay inside the approved scope. Ideas and unrelated findings go to docs/parking-lot.md, not into the change.

Docs:
- Code, identifiers and in-code docs are in English. Repo Markdown docs (spec, plan, walkthrough, docs/canon/{flows,lessons}.md, README) are in Turkish and their last `## ` section is `## Teknik Terimler Sözlüğü`.

Gates are physical: do not try to bypass them. When a gate blocks you, explain it and ask the user instead.
