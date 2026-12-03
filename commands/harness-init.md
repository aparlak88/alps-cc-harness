---
description: Enable the harness in this project (the user runs the command)
---

Tell the user to run this command in their own terminal, from the project root:

    python3 "${CLAUDE_PLUGIN_ROOT}/bin/harness" init

If `${CLAUDE_PLUGIN_ROOT}` is not expanded in your context, use the absolute
path to `bin/harness` shown by `harness doctor`.

Do not run it yourself and do not edit `.claude/`, `.githooks/` or
`.gitignore` to enable the harness: init writes enforcement settings, and
those must be applied by the user. After they have run it, remind them to
commit `.claude/settings.json`, `.githooks/` and `.gitignore` on a feature
branch.
