"""Constants and root directories."""
import os
from pathlib import Path

PROTECTED_BRANCHES: frozenset = frozenset({"main", "master", "trunk"})
ROUTE_ORDER: tuple = ("quick_fix", "bug_investigation", "small_change", "full_project")
JEV_CLASSES: tuple = ("quick_fix", "bug_investigation", "small_change", "full_project",
                      "pr_review", "entropy_sweep")
JEV_ACT_ABOVE: float = 0.80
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
