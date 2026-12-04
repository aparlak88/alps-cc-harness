"""Constants and root directories."""
import os
from pathlib import Path

PROTECTED_BRANCHES: frozenset = frozenset({"main", "master", "trunk"})
ROUTE_ORDER: tuple = ("quick_fix", "bug_investigation", "small_change", "full_project")
JEV_CLASSES: tuple = ("quick_fix", "bug_investigation", "small_change", "full_project",
                      "pr_review", "entropy_sweep")
JEV_ACT_ABOVE: float = 0.80
# The canonical jev_classify call. question and option descriptions are steering
# text, so a recorded call must use them verbatim (route._validate_request).
JEV_QUESTION = ("Which workflow route fits this software change request? Choose the "
                "lightest route whose description fully covers the request.")
JEV_OPTIONS: dict = {
    "quick_fix": "A small, low-risk change with an obvious cause and scope, "
                 "such as a typo, a one-line fix or a config value.",
    "bug_investigation": "A defect whose cause is not yet known: reproduce it and "
                         "find the root cause before fixing.",
    "small_change": "A contained change or feature that a short plan of at most "
                    "5 tasks covers, without new design decisions.",
    "full_project": "A large, cross-cutting or new feature or subsystem that needs "
                    "brainstorming, an ADR, a spec and a multi-task plan.",
    "pr_review": "Review an existing pull request or diff; no production code is "
                 "written.",
    "entropy_sweep": "A codebase-wide cleanup sweep for dead code, drift and "
                     "inconsistencies; each fix it finds becomes its own task.",
}
JEV_CLASSIFY_TOOL = "mcp__plugin_alps-cc-harness_jev__jev_classify"


def state_root() -> Path:
    override = os.environ.get("ALPS_HARNESS_STATE_DIR")
    if override:
        return Path(override)
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "alps-cc-harness"


def config_root() -> Path:
    override = os.environ.get("ALPS_HARNESS_CONFIG_DIR")
    if override:
        return Path(override)
    return Path.home() / ".config" / "alps-cc-harness"
