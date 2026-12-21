"""Command security guard, protected-branch ref locks, verdict-shopping locks, and 2nd-pass autoQuiet engine.
Security boundary: hard OS/git enforcement is anchored by the git reference-transaction hook,
isolated process-only reading of .harness/secrets.env, and server-side branch protection / gh credentials;
this guard provides deterministic pre-execution defense-in-depth and workflow stamp enforcement."""
from __future__ import annotations
import contextlib
from dataclasses import dataclass
import fnmatch, os, re, shlex, tarfile, urllib.parse, zipfile  # noqa: E401
from pathlib import Path
from typing import Any, Mapping, Optional
from harness_lib import (
    HarnessContext, PROTECTED_BRANCHES, VERIFY_STATUS_BUDGET_EXCEEDED, VERIFY_STATUS_STAMP_MISSING,
    config as config_mod, normalize_rel_path, shell_parser as sp, stamps as stamps_mod, state as state_mod,
); FORBIDDEN_STAGE_PREFIXES: tuple[str, ...] = ("docs/superpowers/", "docs/walkthroughs/", "docs/canon/", ".harness/", ".worktrees/"); FORBIDDEN_STAGE_EXACT: frozenset[str] = frozenset(("docs/parking-lot.md", ".harness", ".worktrees", "docs/superpowers", "docs/walkthroughs", "docs/canon")); AUDITOR_MUTATING_BINS: frozenset[str] = frozenset(("rm", "mv", "cp", "tee", "chmod", "chown", "chgrp", "touch", "truncate", "dd", "mkdir", "rmdir", "unlink", "ln", "install", "patch", "tar", "zip", "unzip", "rsync", "scp")); GIT_MUTATING_SUBS: frozenset[str] = frozenset(("commit", "push", "merge", "pull", "fetch", "clone", "reset", "rebase", "checkout", "switch", "add", "rm", "mv", "clean", "stash", "tag", "notes", "replace", "filter-branch", "fast-import", "cherry-pick", "revert", "am", "apply", "update-ref", "symbolic-ref", "remote", "worktree")); NOISY_NPM_BINS: frozenset[str] = frozenset(("npm", "pnpm", "yarn", "bun")); GLOBAL_CFG_NAMES: frozenset[str] = frozenset((".gitconfig", ".git-credentials", ".bashrc", ".bash_profile", ".zshrc", ".zshenv", ".zprofile", ".profile", ".curlrc", ".wgetrc")); _SUB_RAW: dict[str, tuple[str, str]] = {
    "hook": ("", ""), "track": ("class confidence", ""), "quick-fix": ("confidence", ""), "context7": ("package version source", ""),
    "validate-plan": ("plan", "check-assets"), "init-worktrees": ("plan phase", "refresh"), "pre-pr-run": ("plan target", "resume"),
    "ui": ("verdict p0 p1 target", ""), "security-scope": ("", ""), "quiet": ("", ""), "lessons-suggest": ("", ""),
    "review": ("kind provider model effort max-rounds plan allow-file target record-file", "auto-stamp reset-rounds prepare record-stdin"),
    "pr-review": ("verdict critical important provider model max-rounds reason", "circuit-breaker-override"),
    "mutation": ("threshold llm-report", "auto-stamp dry-run reset-rounds full incremental"), "security": ("verdict critical important audited-head", ""),
    "verify-pr-stamps": ("branch", ""), "clear-pr-audit": ("verdict critical important dimensions branch", ""),
    "mobile-logs": ("platform bundle-id package last screenshot", ""), "doctor": ("only", "fix dry-run yes"),
    "retro": ("last out", ""), "evolve": ("apply rollback close-branch", "check propose"),
}
for _alias, _src in (("track-register", "track"), ("external-review", "review"), ("pr-review-stamp", "pr-review"), ("harness-doctor.sh", "doctor")): _SUB_RAW[_alias] = _SUB_RAW[_src]  # v1 stamp-gate.sh names
HARNESS_SUB_OPTS: dict[str, tuple[tuple[str, bool], ...]] = {k: (("--json", False), *((f"--{w}", True) for w in vs.split()), *((f"--{w}", False) for w in bs.split())) for k, (vs, bs) in _SUB_RAW.items()}
@dataclass
class CommandDecision:
    """Normalized PreToolUse evaluation result for a Claude Code Bash invocation."""
    decision: str; reason: str = ""; overwrite_command: Optional[str] = None; rule_id: str = ""  # noqa: E702
    pr_intent_mode: str = ""; pr_intent_branch: str = ""; pr_intent_workspace: Optional[Path] = None; pr_intent_head_oid: str = ""  # noqa: E702
def protected_branches(ctx: Optional[HarnessContext]) -> tuple[str, ...]:
    """main|master|trunk plus the configured integration base branch (K5: release/v2) as lower-case names."""
    base = str(((ctx.config if ctx is not None else None) or {}).get("baseBranch") or "").strip().lower()
    return PROTECTED_BRANCHES + ((base,) if base and base not in PROTECTED_BRANCHES else ())
def _emit_hit(ctx: HarnessContext, rule_id: str, emit: bool) -> None:
    if emit and rule_id and ctx.is_valid_scope:
        with contextlib.suppress(Exception): state_mod.append_metric(ctx.main_project_root, "rule_hit", {"ruleId": rule_id, "source": "hook"})
def _deny(ctx: HarnessContext, reason: str, run_cmd: str, rule_id: str, emit: bool = True) -> CommandDecision:
    _emit_hit(ctx, rule_id, emit); msg = reason.strip(); return CommandDecision(decision="deny", reason=(msg if "Run: " in msg else f"{msg} Run: {run_cmd}"), rule_id=rule_id)
def _ask(ctx: HarnessContext, reason: str, rule_id: str, emit: bool = True, pr_mode: str = "", pr_branch: str = "", pr_ws: Optional[Path] = None, pr_oid: str = "") -> CommandDecision:
    _emit_hit(ctx, rule_id, emit); return CommandDecision(decision="force_ask", reason=reason.strip(), rule_id=rule_id, pr_intent_mode=pr_mode, pr_intent_branch=pr_branch, pr_intent_workspace=pr_ws, pr_intent_head_oid=pr_oid)
def resolve_allowed_project_roots(ctx: HarnessContext) -> tuple[Path, ...]:
    """Return resolved main project root, current workspace, and all linked git worktree roots."""
    roots: list[Path] = []
    for base in (ctx.main_project_root, ctx.workspace):
        with contextlib.suppress(OSError):
            rp = base.resolve()
            if rp not in roots: roots.append(rp)
    if ctx.git_common_dir is not None:
        wt_res = state_mod.run_git(ctx.main_project_root, ["worktree", "list", "--porcelain"])
        if wt_res.returncode == 0:
            for ln in wt_res.stdout.splitlines():
                if ln.startswith("worktree "):
                    with contextlib.suppress(OSError):
                        wp = Path(ln[9:].strip()).resolve()
                        if wp not in roots: roots.append(wp)
    return tuple(roots)
def _safe_exists(p: Path) -> bool:
    with contextlib.suppress(OSError): return p.exists()
    return False
def resolve_git_hooks_dirs(ctx: HarnessContext) -> tuple[Path, ...]:
    """Return resolved .git/hooks and active core.hooksPath directories across main and linked worktrees."""
    dirs: list[Path] = []
    if ctx.git_common_dir is not None:
        with contextlib.suppress(OSError): dirs.append((ctx.git_common_dir / "hooks").resolve())
        for base_ws in dict.fromkeys((ctx.workspace, ctx.main_project_root)):
            hp = state_mod.run_git(base_ws, ["rev-parse", "--git-path", "hooks"])
            if hp.returncode == 0 and hp.stdout.strip():
                raw_h = hp.stdout.strip()
                for root_b in ((Path(raw_h),) if os.path.isabs(raw_h) else (base_ws / raw_h, ctx.main_project_root / raw_h)):
                    with contextlib.suppress(OSError):
                        rc = root_b.resolve() if _safe_exists(root_b) else Path(os.path.normpath(str(root_b)))
                        if rc not in dirs: dirs.append(rc)
    return tuple(dirs)
def is_global_git_or_shell_config(path: Path, raw_str: str = "") -> bool:
    """Return True if path targets user/system git or shell startup config outside the repository."""
    low_raw = re.sub(r"\$\{([a-z0-9_]+)\}", r"$\1", raw_str.replace("\\", "/").strip().lower())
    if low_raw in ("/etc/gitconfig", "~/.gitconfig", "~/.git-credentials") or low_raw.startswith(("~/.config/git/", "$home/.gitconfig", "$home/.git-credentials", "$home/.config/git/", "$xdg_config_home/git/")): return True
    if any(low_raw == f"~/{n}" or low_raw == f"$home/{n}" or low_raw.endswith(f"/{n}") and low_raw.startswith(("$", "~")) for n in GLOBAL_CFG_NAMES): return True
    s_norm = os.path.normpath(str(path)).replace("\\", "/").lower()
    if s_norm.endswith(("/.gitconfig", "/.git-credentials", "/git/config", "/git/attributes", "/git/ignore", "/gh/config.yml", "/gh/hosts.yml")) and "/.git/config" not in s_norm: return True
    if s_norm.endswith(("/config.yml", "/hosts.yml")) and ("/tmp/" in s_norm or "/var/tmp/" in s_norm): return True
    if s_norm == "/etc/gitconfig": return True
    with contextlib.suppress(Exception):
        home_s = os.path.normpath(str(Path.home())).replace("\\", "/").lower()
        if s_norm in (*(f"{home_s}/{n}" for n in GLOBAL_CFG_NAMES),) or s_norm.startswith(f"{home_s}/.config/git/"): return True
    return False
def _target_ctx_for(ctx: HarnessContext, target_dir: Path) -> HarnessContext:
    with contextlib.suppress(Exception):
        probe = target_dir
        while not probe.exists() and probe.parent != probe: probe = probe.parent
        if probe.exists() and probe.resolve() != ctx.workspace.resolve():
            cand = state_mod.build_context(plugin_root=ctx.plugin_root, cwd=probe)
            if cand.is_valid_scope or cand.git_common_dir is not None: return cand
    return ctx
def _run_git_target(target_dir: Path, git_dir: Optional[str], args: list[str]) -> Any:
    if git_dir: gp = Path(git_dir) if os.path.isabs(git_dir) else (target_dir / git_dir); return state_mod.run_git(target_dir, [f"--git-dir={gp}", *args])
    return state_mod.run_git(target_dir, args)
def _clean_ref_short(ref: str) -> str:
    r = ref.lstrip("+").strip(); rl = r.lower()
    for pfx in ("refs/heads/", "heads/"):
        if rl.startswith(pfx): return r[len(pfx) :]
    return r
def _is_protected_ref(ref: str, remote_names: frozenset[str] = frozenset(("origin", "upstream")), prot: tuple[str, ...] = PROTECTED_BRANCHES) -> bool:
    rl = ref.lstrip("+").strip().lower()
    if not rl: return False
    if rl in (*prot, "head"): return True
    for pfx in ("refs/heads/", "heads/"):
        if rl.startswith(pfx): tail = rl[len(pfx) :]; return tail in prot or "*" in tail or any(tail == f"{rn}/{pb}" for rn in remote_names for pb in prot)
    for rpfx in ("refs/remotes/", "remotes/"):
        if rl.startswith(rpfx): tail = rl[len(rpfx) :]; return tail.rsplit("/", 1)[-1] in (*prot, "*") or tail.partition("/")[2] in prot or "*" in tail
    if "/" in rl and not rl.startswith("refs/"):
        r0, _, r1 = rl.partition("/")
        if r0 in remote_names and (r1 in prot or "*" in r1): return True
    return False
def _is_bad_local_branch_name(name: str, remote_names: frozenset[str], prot: tuple[str, ...] = PROTECTED_BRANCHES) -> bool:
    s = _clean_ref_short(name).strip(); sl = s.lower(); return _is_protected_ref(name, remote_names, prot) or sl.startswith(("refs/", "remotes/")) or ("/" in sl and sl.partition("/")[2] in prot)
def _is_local_host(host: str) -> bool:
    h = host.strip("[]").rstrip(".").lower()
    if not h or h in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or h.startswith("127.") or h.endswith((".local", ".localhost")): return True
    with contextlib.suppress(Exception):
        nn = os.uname().nodename.rstrip(".").lower()
        if nn and h in (nn, nn.split(".", 1)[0]): return True
    return False
def _same_common_dir(raw_path: str, target_dir: Path, common_dir: Optional[Path]) -> bool:
    if common_dir is None or not raw_path: return False
    with contextlib.suppress(Exception):
        cand = Path(urllib.parse.unquote(raw_path))
        if not cand.is_absolute(): cand = target_dir / cand
        if not cand.exists(): return False
        _, _, cd = state_mod.resolve_git_roots(cand); return cd is not None and cd.resolve() == common_dir.resolve()
    return False
def _is_local_or_same_repo_url(raw_url: str, target_dir: Path, common_dir: Optional[Path], is_remote_url: bool = False) -> bool:
    u = (raw_url or "").strip()
    if not u or u in (".", "..") or u.startswith(("./", "../", "/", "~", "file://")): return True
    if "://" in u:
        try: sp_u = urllib.parse.urlsplit(u)
        except ValueError: return True
        return sp_u.scheme.lower() in ("", "file") or _is_local_host(sp_u.hostname or "")
    if ":" in u: hp, _ = u.split(":", 1); return (len(hp) == 1 and hp.isalpha()) or _is_local_host(hp.rsplit("@", 1)[-1])
    if is_remote_url or "/" in u or "\\" in u: return True
    cand = (target_dir / u) if not os.path.isabs(u) else Path(u); return _safe_exists(cand) or _same_common_dir(u, target_dir, common_dir)
def _rel_to_any(path: Path, roots: tuple[Optional[Path], ...]) -> list[str]:
    out: list[str] = []
    for root in roots:
        if root is None: continue
        for cand_p, cand_r in ((path, root), (Path(os.path.normpath(str(path))), Path(os.path.normpath(str(root))))):
            with contextlib.suppress(Exception):
                rel = cand_p.resolve().relative_to(cand_r.resolve()).as_posix() if _safe_exists(cand_p) else os.path.relpath(str(cand_p), str(cand_r)).replace("\\", "/")
                if not rel.startswith("..") and rel not in out: out.append(rel)
    return out
def _seg_hit(p_seg: str, t_seg: str, dot_ok: bool) -> bool:
    if "**" in p_seg: return dot_ok or not t_seg.startswith(".") or p_seg.startswith(".")
    if t_seg.startswith(".") and not dot_ok and not (p_seg.startswith(".") or (p_seg.startswith("[") and "." in p_seg.split("]", 1)[0])): return False
    return fnmatch.fnmatchcase(t_seg, p_seg)
def _glob_hits(pat: str, target: str, prefix_ok: bool = False, dot_ok: bool = False) -> bool:
    pl = normalize_rel_path(pat).lower().rstrip("/"); tl = normalize_rel_path(target).lower().rstrip("/")
    if not pl: return False
    pp, tp = [x for x in pl.split("/") if x and x != "."], [x for x in tl.split("/") if x and x != "."]
    if not pp: return False
    if any("**" in s for s in pp):
        if not dot_ok and any(t_s.startswith(".") for t_s in tp) and not any(p_s.startswith(".") or (p_s.startswith("[") and "." in p_s.split("]", 1)[0]) for p_s in pp): return False
        return fnmatch.fnmatchcase(tl, pl) or (prefix_ok and fnmatch.fnmatchcase(tl, pl + "/*"))
    if not prefix_ok and len(pp) != len(tp): return False
    k = min(len(pp), len(tp)) if prefix_ok else len(tp); return all(_seg_hit(p_s, t_s, dot_ok) for p_s, t_s in zip(pp[:k], tp[:k]))
def _is_in_shell_write_scope(path: Path, allowed_roots: tuple[Path, ...]) -> bool:
    pn = os.path.normpath(str(path))
    if pn in ("/dev/null", "/dev/tty", "/dev/stdout", "/dev/stderr", "/dev/zero", "/tmp", "/private/tmp") or pn.startswith(("/tmp/", "/private/tmp/")): return True
    td = os.environ.get("TMPDIR", "").strip()
    if td:
        tn = os.path.normpath(td)
        if pn == tn or pn.startswith(tn.rstrip(os.sep) + os.sep): return True
    return any(pn == str(r) or pn.startswith(str(r).rstrip(os.sep) + os.sep) for r in allowed_roots)
def _check_file_touches(seg: sp.ParsedSegment, ctx: HarnessContext, emit: bool) -> Optional[CommandDecision]:
    cli, roots = f"python3 {ctx.cli_path}", (ctx.main_project_root, ctx.workspace); cb = os.path.basename(seg.argv[0]) if seg.argv else ""; hook_dirs, allowed_roots = resolve_git_hooks_dirs(ctx), resolve_allowed_project_roots(ctx); is_copy_or_arch = cb in ("cp", "tar", "zip", "rsync", "scp", "mv", "ln")
    for t in seg.file_touches:
        raw_clean = normalize_rel_path(re.sub(r"\[([^\]])\]", r"\1", t.raw_target)).lower(); dok = t.has_dynamic; rels = [normalize_rel_path(r).lower() for p in t.resolved_paths for r in _rel_to_any(p, roots)]; cands = list(dict.fromkeys([*rels, raw_clean])); git_rels = [normalize_rel_path(r).lower() for p in t.resolved_paths for r in _rel_to_any(p, (ctx.git_common_dir,))]
        if t.op in ("write", "delete") and t.has_dynamic:
            if any(is_global_git_or_shell_config(p, t.raw_target) for p in t.resolved_paths): return _deny(ctx, "Direct modification of git refs, active hooks directory, or git config is forbidden.", "git status", "direct_write_dot_git_refs_or_packed_refs", emit)
            return _deny(ctx, f"Dynamic shell expansion in write/delete target '{t.raw_target}' is forbidden.", "git status", "GUARD-DYNAMIC-WRITE", emit)
        is_anc_of_harness = any(
            c == ".harness" or (t.has_glob and _glob_hits(c, ".harness", dot_ok=dok) and t.op in ("delete", "write"))
            or (t.has_glob and is_copy_or_arch and _glob_hits(c, ".harness", dot_ok=dok))
            or (c in ("", ".") and (t.op == "delete" or (t.op == "read" and cb in ("cp", "tar", "zip", "rsync", "scp"))))
            for c in cands
        ) or any(
            (t.op == "delete" or (t.op == "read" and cb in ("cp", "tar", "zip", "rsync", "scp"))) and state_mod.is_path_within(p, ctx.harness_dir)
            for p in t.resolved_paths if _safe_exists(p)
        )
        if is_anc_of_harness and (t.op in ("delete", "write") or is_copy_or_arch): return _deny(ctx, f"Deleting, moving, or archiving protected '.harness' directory ('{t.raw_target}') is forbidden.", f"{cli} doctor", "GUARD-HARNESS-DELETE", emit)
        has_rec_excl = any(a.rstrip("/") in ("--exclude-dir=.harness", "--exclude=.harness") or a.startswith("--glob=!.harness") or (a in ("--exclude-dir", "--exclude") and ig + 1 < len(seg.argv) and seg.argv[ig + 1].rstrip("/") == ".harness") for ig, a in enumerate(seg.argv)); is_git_ug = cb == "git" and "grep" in seg.argv[1:] and (any(a.startswith("--") and len(a) >= 5 and "--no-index".startswith(a) for a in seg.argv[1:]) or (any(a == "-u" or (a.startswith("--") and len(a) >= 4 and "--untracked".startswith(a)) for a in seg.argv[1:]) and any(a.startswith("--") and len(a) >= 6 and "--no-exclude-standard".startswith(a) for a in seg.argv[1:]))); is_git_ni = cb == "git" and "diff" in seg.argv[1:] and (any(a.startswith("--") and len(a) >= 5 and "--no-index".startswith(a) for a in seg.argv[1:]) or any(not any(str(rp) == str(ar) or str(rp).startswith(str(ar).rstrip(os.sep) + os.sep) for ar in allowed_roots) for ft_i in seg.file_touches for rp in ft_i.resolved_paths)); hits_direct_hdir = t.op == "read" and (cb in ("grep", "egrep", "fgrep", "rg", "diff") or is_git_ug or is_git_ni) and (any(_safe_exists(p) and state_mod.is_path_within(ctx.harness_dir, p) for p in t.resolved_paths) or any(c == ".harness" or c.startswith(".harness/") or (t.has_glob and _glob_hits(c, ".harness", prefix_ok=False, dot_ok=dok)) for c in cands))
        is_rec_cmd = not has_rec_excl and (cb in ("grep", "egrep", "fgrep", "diff") or is_git_ug or is_git_ni); hits_rec_anc = hits_direct_hdir or (t.op == "read" and is_rec_cmd and (any(_safe_exists(p) and state_mod.is_path_within(p, ctx.harness_dir) for p in t.resolved_paths) or any(c == ".harness" or (t.has_glob and (_glob_hits(c, ".harness", prefix_ok=True, dot_ok=dok) or _glob_hits(".harness", c, prefix_ok=True, dot_ok=dok))) for c in cands)))
        if hits_rec_anc or any(c == ".harness/secrets.env" or c.endswith("/.harness/secrets.env") or (t.has_glob and _glob_hits(c, ".harness/secrets.env", dot_ok=dok)) for c in cands): hint = "rg -- <pattern> (or pass --exclude-dir=.harness)" if cb in ("grep", "egrep", "fgrep", "diff") else f"{cli} doctor"; return _deny(ctx, "Direct shell access to .harness/secrets.env is forbidden.", hint, "GUARD-SECRETS-ENV", emit)
        if t.op in ("write", "delete"):
            hits_hook_dir = any(
                (_safe_exists(p) and state_mod.is_path_within(hd, p)) or (not _safe_exists(p) and (Path(os.path.normpath(str(p))) == hd or str(os.path.normpath(str(p))).startswith(str(hd).rstrip(os.sep) + os.sep)))
                for p in t.resolved_paths for hd in hook_dirs
            ); hits_global_cfg = any(is_global_git_or_shell_config(p, t.raw_target) for p in t.resolved_paths); hits_dot_git = any(c in (".git", ".git/packed-refs", ".git/head", ".git/config") or c.startswith((".git/refs/", ".git/hooks/", ".git/worktrees/")) or (t.has_glob and any(_glob_hits(c, gt, prefix_ok=True, dot_ok=dok) for gt in (".git/refs/heads/main", ".git/hooks/reference-transaction", ".git/packed-refs", ".git/config"))) for c in cands) or any(g in ("", ".", "packed-refs", "head", "config") or g.startswith(("refs/", "hooks/", "worktrees/")) for g in git_rels)
            if hits_hook_dir or hits_global_cfg or hits_dot_git: return _deny(ctx, "Direct modification of git refs, active hooks directory, or git config is forbidden.", "git status", "direct_write_dot_git_refs_or_packed_refs", emit)
            if t.resolved_paths and not all(_is_in_shell_write_scope(p, allowed_roots) for p in t.resolved_paths): return _deny(ctx, f"Shell write/delete target '{t.raw_target}' outside project/worktree roots is forbidden.", "git status", "GUARD-WRITE-OUTSIDE-PROJECT", emit)
        if not t.has_glob and rels and all(r in (".harness/logs", ".harness/cache") or r.startswith((".harness/logs/", ".harness/cache/")) for r in rels): continue
        prot_exact = (".harness/config.json", ".harness/evolution.jsonl", ".harness/mutation.json", ".harness/metrics.jsonl"); hits_prot = any(c in prot_exact or (t.has_glob and any(_glob_hits(c, pe, dot_ok=dok) for pe in prot_exact)) for c in cands); hits_state = any(c == ".harness/state" or c.startswith(".harness/state/") or (t.has_glob and (_glob_hits(c, ".harness/state", prefix_ok=True, dot_ok=dok) or _glob_hits(c, ".harness/state/x/y", prefix_ok=True, dot_ok=dok))) for c in cands)
        if t.op == "write" and (hits_prot or hits_state): return _deny(ctx, f"Direct shell write to protected harness file '{t.raw_target}' is forbidden.", f"{cli} doctor", "GUARD-HARNESS-WRITE", emit)
        if t.op == "delete":
            if hits_prot: return _deny(ctx, f"Deleting protected harness file '{t.raw_target}' is forbidden.", f"{cli} doctor", "GUARD-HARNESS-DELETE", emit)
            if hits_state: return _ask(ctx, f"Deleting harness state '{t.raw_target}' requires explicit user approval.", "GUARD-STATE-DELETE", emit)
        main_rels = [normalize_rel_path(r).lower() for p in t.resolved_paths for r in _rel_to_any(p, (ctx.main_project_root,))]
        if t.op in ("write", "delete") and (any(mr == "agents.md" for mr in main_rels) or (t.has_glob and any(_glob_hits(c, "agents.md", dot_ok=dok) for c in cands))): return _ask(ctx, "Modifying root AGENTS.md from shell requires explicit user approval.", "GUARD-ROOT-AGENTS-SHELL", emit)
    return None
PROTECTED_PAYLOAD_RE = re.compile(r"""(?:^|[\s'"(=,/])\.?/?(\.harness/(?:state|config\.json|evolution\.jsonl|mutation\.json|metrics\.jsonl|secrets\.env)\b|\.git/(?:refs|packed-refs|HEAD|hooks|config|worktrees)\b)""", re.IGNORECASE)
PATCH_PATH_RE = re.compile(r"^(?:diff --git a/(\S+) b/(\S+)|(?:\+\+\+|---) (?:[ab]/)?(\S+)|(?:rename|copy) to (\S+))", re.MULTILINE)
SCRIPT_INTERPRETERS: frozenset[str] = frozenset(("python", "python3", "node", "nodejs", "ruby", "perl", "php", "lua", *sp.SHELL_BINARIES))
MAX_PAYLOAD_BYTES = 4 * 1024 * 1024
def _payload_target_bad(member: str) -> bool:
    n = normalize_rel_path(member).lower()
    return ".." in n.split("/") or any(n == x or n.startswith(x + "/") or f"/{x}/" in f"/{n}/" for x in (".harness", ".git"))
def _check_content_payloads(seg: sp.ParsedSegment, git_inv: Optional[sp.GitInvocation], ctx: HarnessContext, emit: bool) -> Optional[CommandDecision]:
    """Inspect file-borne payloads (patches, archives, interpreter scripts) that could write .harness/state or .git."""
    if not seg.argv: return None
    cb, args = os.path.basename(seg.argv[0]), seg.argv[1:]; msg = "Payload would write protected harness state or git internals ({}); stamps and refs change only through the harness CLI."
    def _rd(raw: str) -> Optional[str]:
        fp = Path(raw) if os.path.isabs(raw) else (seg.cwd / raw)
        with contextlib.suppress(OSError):
            if fp.is_file() and fp.stat().st_size <= MAX_PAYLOAD_BYTES: return fp.read_text(encoding="utf-8", errors="replace")
        return None
    patch_src: Optional[list[str]] = None
    if git_inv is not None and git_inv.subcommand in ("apply", "am") and not (git_inv.subcommand == "apply" and any(a in ("--check", "--stat", "--numstat", "--summary") for a in git_inv.subcommand_args) and not any(a in ("--index", "--cached") for a in git_inv.subcommand_args)):
        patch_src = [a for a in _git_pos(git_inv.subcommand_args, ("-p", "-C"), ("--directory", "--exclude", "--include", "--whitespace", "--build-fake-ancestor")) if a != "-"]
    elif cb == "patch":
        patch_src = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-i", "--input")] + [a.split("=", 1)[1] for a in args if a.startswith("--input=")]
    if patch_src is not None:
        patch_src += [r.target for r in seg.redirects if r.op.lstrip("0123456789") == "<" and r.target]
        if not patch_src: return _deny(ctx, msg.format("patch read from stdin is uninspectable"), "git apply <file.patch>", "GUARD-PAYLOAD-WRITE", emit)
        for src in patch_src:
            body = _rd(src)
            if body is None: return _deny(ctx, msg.format(f"patch '{src}' is uninspectable"), "git status", "GUARD-PAYLOAD-WRITE", emit)
            bad = [p for m in PATCH_PATH_RE.finditer(body) for p in m.groups() if p and p != "/dev/null" and _payload_target_bad(p)]
            if bad: return _deny(ctx, msg.format(f"patch touches '{bad[0]}'"), "git status", "GUARD-PAYLOAD-WRITE", emit)
    is_tar_x = cb in ("tar", "gtar", "bsdtar") and any(a in ("-x", "--extract", "--get") or (not a.startswith("--") and a.lstrip("-") and "x" in a.lstrip("-") and (a.startswith("-") or i == 0)) for i, a in enumerate(args))
    if is_tar_x or cb == "unzip":
        arch = ""
        if cb == "unzip": arch = next((a for a in args if not a.startswith("-")), "")
        else:
            for i, a in enumerate(args):
                if a.startswith("--file="): arch = a.split("=", 1)[1]; break
                if a == "--file" or (not a.startswith("--") and "f" in a.lstrip("-") and (a.startswith("-") or i == 0)):
                    arch = args[i + 1] if i + 1 < len(args) else ""; break
        fp = Path(arch) if os.path.isabs(arch) else (seg.cwd / arch)
        try:
            if not arch or arch == "-" or not fp.is_file(): raise OSError("uninspectable")
            if cb == "unzip" or zipfile.is_zipfile(fp):
                with zipfile.ZipFile(fp) as zf: names = zf.namelist()
            else:
                with tarfile.open(fp) as tf: names = [m.name for m in tf.getmembers()] + [m.linkname for m in tf.getmembers() if m.issym() or m.islnk()]
        except (OSError, tarfile.TarError, zipfile.BadZipFile, EOFError):
            return _deny(ctx, msg.format(f"archive '{arch or '-'}' is uninspectable"), "tar -tf <archive>", "GUARD-PAYLOAD-WRITE", emit)
        bad_m = next((n for n in names if _payload_target_bad(n) or n.startswith("/")), None)
        if bad_m is not None: return _deny(ctx, msg.format(f"archive member '{bad_m}'"), "tar -tf <archive>", "GUARD-PAYLOAD-WRITE", emit)
    if cb in SCRIPT_INTERPRETERS or re.match(r"^python3\.\d+$", cb):
        script = next((a for a in args if not a.startswith("-")), "")
        exempt = not script or stamps_mod.is_test_file(script) or any(a in ("-c", "-e", "-E", "-m", "-r") for a in args[: args.index(script)])  # test files drive throwaway repos
        body = None if exempt else _rd(script)
        if body is not None and PROTECTED_PAYLOAD_RE.search(body) and (sp.INLINE_WRITE_RE.search(body) or ">" in body):
            return _deny(ctx, msg.format(f"script '{script}' names a protected path"), "git status", "GUARD-PAYLOAD-WRITE", emit)
    return None
def _is_dirty_tree(workspace: Path) -> bool:
    st_res = state_mod.run_git(workspace, ["status", "--porcelain"])
    if st_res.returncode != 0: return True
    for raw in st_res.stdout.splitlines():
        if not raw.strip(): continue
        if raw.startswith("?? "):
            p = normalize_rel_path(raw[3:].strip())
            if p in (".harness", ".worktrees") or p.startswith((".harness/", ".worktrees/")): continue
        return True
    return False
def _evaluate_pr_or_merge_gate(ctx: HarnessContext, target_ctx: HarnessContext, branch: str, mode: str, emit: bool) -> CommandDecision:
    cli = f"python3 {ctx.cli_path}"
    if _is_dirty_tree(target_ctx.workspace): return _deny(ctx, "Working tree is dirty; commit or clean working tree before PR/merge.", "git status", "GUARD-DIRTY-TREE", emit)
    sdir = target_ctx.state_root / state_mod.slugify_branch(branch); target_ref = branch if mode == "local" else "HEAD"; track = state_mod.read_json_file(sdir / "track.json") or {}; rec_head = str(track.get("recordedHeadOid") or "").strip()
    if state_mod.HEX_OID_RE.fullmatch(rec_head) and state_mod.run_git(target_ctx.workspace, ["merge-base", "--is-ancestor", rec_head, target_ref]).returncode != 0: return _deny(ctx, f"Stale track.json for '{branch}' belongs to a non-ancestor commit.", f"{cli} track --class small_change", "GUARD-STALE-TRACK", emit)
    t_class, base_ref = str(track.get("class") or ""), state_mod.resolve_base_branch(target_ctx.workspace, str(target_ctx.config.get("baseBranch") or "")); diff_files: list[str] = []
    if base_ref:
        mb = state_mod.run_git(target_ctx.workspace, ["merge-base", base_ref, target_ref])
        if mb.returncode == 0 and state_mod.HEX_OID_RE.fullmatch(mb.stdout.strip()):
            dres = state_mod.run_git(target_ctx.workspace, ["diff", "-z", "--name-only", "-M", f"{mb.stdout.strip()}..{target_ref}", "--"])
            if dres.returncode == 0: diff_files = [normalize_rel_path(p) for p in dres.stdout.split("\0") if normalize_rel_path(p)]
    if t_class != "quick_fix":
        pr_data = state_mod.read_json_file(sdir / "pr-review-pass.json")
        if isinstance(pr_data, dict):
            cc, ic = pr_data.get("criticalCount"), pr_data.get("importantCount")
            if isinstance(cc, bool) or not isinstance(cc, int) or isinstance(ic, bool) or not isinstance(ic, int): return _deny(ctx, "Tampered pr-review-pass.json finding counts.", f"{cli} pre-pr-run", "GUARD-PR-TAMPER", emit)
            if isinstance(pr_data.get("allowedFiles"), list):
                allow_set = {normalize_rel_path(str(x)) for x in pr_data["allowedFiles"]}; outside = [f for f in diff_files if not f.startswith("docs/walkthroughs/") and f != "docs/parking-lot.md" and f not in allow_set]
                if outside: return _deny(ctx, f"Changed file(s) outside pr-review-pass.json allowedFiles: {', '.join(outside)}.", f"{cli} pre-pr-run", "GUARD-ALLOWED-FILES", emit)
        ui_data = state_mod.read_json_file(sdir / "ui-pass.json")
        if isinstance(ui_data, dict) and isinstance(ui_data.get("scannedWebFiles"), list):
            scanned = {normalize_rel_path(str(x)) for x in ui_data["scannedWebFiles"]}; miss_ui = [f for f in diff_files if stamps_mod.is_ui_file(f) and f not in scanned]
            if miss_ui: return _deny(ctx, f"UI file(s) missing from ui-pass.json scannedWebFiles: {', '.join(miss_ui)}.", f"{cli} ui --verdict PASS --p0 0 --p1 0", "GUARD-UI-SCANNED", emit)
        if target_ctx.config.get("walkthrough") == "on":
            for wrel in (f for f in diff_files if f.startswith("docs/walkthroughs/") and f.endswith(".md")):
                show = state_mod.run_git(target_ctx.workspace, ["show", f"{target_ref}:{wrel}"])
                if show.returncode == 0 and re.search(r"\[(?:Özellik|ÜRETİLDİ\s*\|)", show.stdout): return _deny(ctx, f"Walkthrough '{wrel}' contains unedited template placeholders.", f"{cli} verify-pr-stamps", "GUARD-WALKTHROUGH-PLACEHOLDER", emit)
    pre_oid = state_mod.get_head_oid(target_ctx.workspace, target_ref); vres = stamps_mod.verify_pr_stamps(target_ctx, target_branch=(branch if mode == "local" else None)); eval_oid = state_mod.get_head_oid(target_ctx.workspace, target_ref)
    if pre_oid != eval_oid or eval_oid == "UNBORN": return _deny(ctx, "Concurrent ref update detected during stamp verification.", "git status", "GUARD-CONCURRENT-REF-RACE", emit)
    if vres.status == VERIFY_STATUS_STAMP_MISSING: return _deny(ctx, f"PR/merge stamps incomplete ({vres.summary}).", vres.next_cmd or f"{cli} pre-pr-run", "GUARD-PR-STAMPS", emit)
    if vres.status == VERIFY_STATUS_BUDGET_EXCEEDED: return _ask(ctx, f"Track file/LOC budget exceeded ({vres.summary}); explicit user approval required.", "GUARD-BUDGET-EXCEEDED", emit, pr_mode=mode, pr_branch=branch, pr_ws=target_ctx.workspace, pr_oid=eval_oid)
    return CommandDecision(decision="allow", pr_intent_mode=mode, pr_intent_branch=branch, pr_intent_workspace=target_ctx.workspace, pr_intent_head_oid=eval_oid)
def _check_git_staging(git_inv: sp.GitInvocation, target_dir: Path, ctx: HarnessContext, emit: bool) -> Optional[CommandDecision]:
    sub, args = git_inv.subcommand, git_inv.subcommand_args
    if sub not in ("add", "commit"): return None
    t_ctx, cli = _target_ctx_for(ctx, target_dir), f"python3 {ctx.cli_path}"; forb_pfx, forb_ex = list(FORBIDDEN_STAGE_PREFIXES), set(FORBIDDEN_STAGE_EXACT)
    def _is_forbidden_rel(rel: str) -> bool:
        n = normalize_rel_path(rel).lower(); return n in forb_ex or any(n.startswith(p) for p in forb_pfx)
    force_add = commit_all = broad = stop = False; pos, excluded_prefixes, idx = [], [], 0; val_opts = ("-m", "--message", "-F", "--file", "-C", "-c", "--reuse-message", "--reedit-message", "--author", "--date", "--cleanup", "--pathspec-from-file")
    while idx < len(args):
        a = args[idx]
        if not stop and a == "--": stop, idx = True, idx + 1; continue
        if not stop and a.startswith("-"):
            if a.split("=", 1)[0] in val_opts: idx += 1 if "=" in a else 2; continue
            if sub == "add" and (a in ("-f", "--force") or a.startswith("--for") or (not a.startswith("--") and "f" in a[1:])): force_add = True
            if sub == "add" and (a in ("-A", "--all", "-u", "--update") or (not a.startswith("--") and any(c in a[1:] for c in ("A", "u")))): broad = True
            if sub == "commit" and (a in ("-a", "--all") or (not a.startswith("--") and "a" in a[1:])): commit_all = broad = True
            idx += 1; continue
        pos.append(a); idx += 1
    wt_top, stage_msg = t_ctx.workspace.resolve(), "Harness çıktıları (docs/superpowers, docs/walkthroughs, docs/canon, docs/parking-lot.md, .harness/) git'e eklenemez."
    for raw_p in pos:
        p = raw_p
        if p.startswith(":"):
            m_neg = re.match(r"^:(?:\([^)]*\))?!/?(.*)$", p)
            if m_neg:
                if force_add: return _deny(ctx, stage_msg, "git status", "GUARD-STAGE-OUTPUTS", emit)
                excluded_prefixes.append(normalize_rel_path(m_neg.group(1)).lower().rstrip("/")); broad = True; continue
            p = re.sub(r"^:(?:\([^)]*\)|/)*", "", p)
        if p in (".", "*", "./"):
            broad = True
            if force_add: return _deny(ctx, stage_msg, "git status", "GUARD-STAGE-OUTPUTS", emit)
            continue
        cand = Path(p) if os.path.isabs(p) else (target_dir / p)
        if any(_is_forbidden_rel(r) for r in (_rel_to_any(cand, (wt_top, t_ctx.main_project_root)) or [normalize_rel_path(p)])): return _deny(ctx, stage_msg, "git status", "GUARD-STAGE-OUTPUTS", emit)
    if sub == "commit" and not pos:
        staged = state_mod.run_git(wt_top, ["diff", "--cached", "--name-only"]); bad_s = [ln.strip() for ln in staged.stdout.splitlines() if ln.strip() and _is_forbidden_rel(ln.strip())] if staged.returncode == 0 else []
        if bad_s: return _deny(ctx, f"Staged harness output '{bad_s[0]}' cannot be committed.", f"git rm --cached {bad_s[0]}", "GUARD-STAGE-OUTPUTS", emit)
    if broad:
        def _is_excl(probe: str) -> bool:
            pl = probe.lower(); return any(ex and (pl == ex or pl.startswith(ex + "/")) for ex in excluded_prefixes)
        mod_res = state_mod.run_git(wt_top, ["diff", "--name-only"]); bad_m = [ln.strip() for ln in mod_res.stdout.splitlines() if ln.strip() and _is_forbidden_rel(ln.strip()) and not _is_excl(ln.strip())] if mod_res.returncode == 0 else []
        if bad_m: return _deny(ctx, f"Tracked harness output '{bad_m[0]}' is modified and would be staged.", f"git rm --cached {bad_m[0]}", "GUARD-STAGE-TRACKED", emit)
        if sub == "add" and not any(a in ("-u", "--update") for a in args) and not commit_all:
            for pr in ("docs/superpowers/specs/_p", "docs/superpowers/plans/_p", "docs/walkthroughs/_p", "docs/canon/_p", "docs/parking-lot.md", ".harness/_p"):
                if not _is_excl(pr) and state_mod.run_git(wt_top, ["check-ignore", "-q", pr]).returncode != 0: return _deny(ctx, f"Broad 'git add' blocked because '{pr.rsplit('/_p', 1)[0]}' is not gitignored.", f"{cli} doctor --fix --only gitignore", "GUARD-STAGE-GITIGNORE", emit)
    return None
def _git_pos(args: list[str], val_shorts: tuple[str, ...] = (), val_longs: tuple[str, ...] = ()) -> list[str]:
    pos, idx, stop, vs_chars = [], 0, False, {s[1:] for s in val_shorts if len(s) == 2 and s.startswith("-")}
    while idx < len(args):
        a = args[idx]
        if not stop and a == "--": stop, idx = True, idx + 1; continue
        if not stop:
            m = sp._match_opt(args, idx, val_shorts, val_longs)
            if m: idx = m[2]; continue
            if a.startswith("-") and not a.startswith("--") and len(a) > 2 and vs_chars:
                adv = 1
                for ci, ch in enumerate(a[1:]):
                    if ch in vs_chars: adv = 1 if ci + 1 < len(a[1:]) else 2; break
                idx += adv; continue
            if a.startswith("-"): idx += 1; continue
        pos.append(a); idx += 1
    return pos
def _verify_pinned_origin_url(tdir: Path, git_dir: Optional[str], common_dir: Optional[Path], ctx: HarnessContext, emit: bool) -> bool:
    u_res = _run_git_target(tdir, git_dir, ["remote", "get-url", "origin"]); url = u_res.stdout.strip() if u_res.returncode == 0 else ""
    if not url or _is_local_or_same_repo_url(url, tdir, common_dir, is_remote_url=True): return False
    rew_res = _run_git_target(tdir, git_dir, ["config", "--get-regexp", r"^url\..*\.(insteadof|pushinsteadof)$"])
    if rew_res.returncode == 0 and rew_res.stdout.strip(): return False
    t_ctx = _target_ctx_for(ctx, tdir); pin_p = t_ctx.state_root / "pinned-origin.json"; pinned = state_mod.read_json_file(pin_p)
    if isinstance(pinned, dict) and pinned.get("originUrl"): return url == str(pinned["originUrl"]).strip()
    if emit and t_ctx.is_valid_scope:
        with contextlib.suppress(Exception): state_mod.atomic_write_json(t_ctx.state_root, "pinned-origin.json", {"originUrl": url, "pinnedAt": state_mod.utc_now_iso()})
    return True
def _check_git_protected_refs(git_inv: sp.GitInvocation, ctx: HarnessContext, emit: bool, is_second_pass: bool = False) -> Optional[CommandDecision]:
    sub, args, cli = git_inv.subcommand, git_inv.subcommand_args, f"python3 {ctx.cli_path}"; final_allow: Optional[CommandDecision] = None; prot = protected_branches(ctx)
    for tdir in git_inv.target_dirs:
        b_res = _run_git_target(tdir, git_inv.git_dir, ["symbolic-ref", "--quiet", "--short", "HEAD"]); gd_res = _run_git_target(tdir, git_inv.git_dir, ["rev-parse", "--git-common-dir"]); rem_res = _run_git_target(tdir, git_inv.git_dir, ["remote"]); inspect_ok, branch = (gd_res.returncode == 0), (b_res.stdout.strip() if b_res.returncode == 0 else ""); on_prot = branch.lower() in prot; raw_cd = gd_res.stdout.strip() if inspect_ok else ""; common_dir = (Path(raw_cd) if os.path.isabs(raw_cd) else (tdir / raw_cd)).resolve() if raw_cd else None; rnames = frozenset(("origin", "upstream", *(ln.strip().lower() for ln in (rem_res.stdout.splitlines() if rem_res.returncode == 0 else ()) if ln.strip()))); st_dec = _check_git_staging(git_inv, tdir, ctx, emit)
        if st_dec is not None: return st_dec
        if sub == "commit" and on_prot: return _deny(ctx, f"Direct commit on protected branch '{branch}' is forbidden.", "git switch -c feat/topic", "git_commit_on_protected", emit)
        if sub in ("cherry-pick", "revert", "am", "apply") and (on_prot or not inspect_ok):
            if sub != "apply" and any(a in ("--abort", "--quit") for a in args): continue
            if sub == "apply" and any(a in ("--check", "--stat", "--numstat", "--summary") for a in args) and not any(a in ("--index", "--cached") for a in args): continue
            return _deny(ctx, f"'git {sub}' on protected branch '{branch or 'HEAD'}' is forbidden.", "git switch -c feat/topic", ("git_merge_non_ff" if "--ff" in args else "git_commit_on_protected"), emit)
        if sub == "push":
            if any(a in ("--all", "--branches", "--mirror") for a in args if a != "--"): return _deny(ctx, "Broad 'git push --all/--branches/--mirror' is forbidden (Direct push to main/master blocked).", "git push -u origin HEAD", "git_push_to_protected", emit)
            pos = _git_pos(args, ("-o",), ("--repo", "--push-option", "--receive-pack", "--exec")); refspecs = pos[1:] if pos else []
            if not refspecs and (on_prot or not inspect_ok): return _deny(ctx, "Direct push to main/master while on protected branch is blocked.", "git switch -c feat/topic", "git_push_to_protected", emit)
            for rs in refspecs:
                clean = rs.lstrip("+")
                if clean == ":": return _deny(ctx, "Matching 'git push :' pushes every matching branch including protected ones (Direct push to main/master).", "git push origin feat/topic", "git_push_to_protected", emit)
                dst = clean.rsplit(":", 1)[1] if ":" in clean else clean  # ref names cannot contain ':', a reflog src (HEAD@{..:..}) can
                if _is_protected_ref(dst, rnames, prot) and not (":" not in clean and dst.lower() == "head" and not (on_prot or not inspect_ok)): return _deny(ctx, f"Direct push to main/master ('{rs}') is blocked.", "gh pr create --fill", "git_push_to_protected", emit)
                if "*" in _clean_ref_short(dst) or (":" not in clean and dst.lower() == "head" and (on_prot or not inspect_ok)): return _deny(ctx, f"Direct push to main/master ('{rs}') is blocked.", "gh pr create --fill", "git_push_to_protected", emit)
        elif sub == "merge":
            if any(a in ("--abort", "--quit") for a in args): continue
            ff_mode, pos, idx, stop = "default", [], 0, False
            while idx < len(args):
                a = args[idx]
                if not stop and a == "--": stop, idx = True, idx + 1; continue
                if not stop:
                    mm = sp._match_opt(args, idx, ("-m", "-s", "-X", "-F"), ("--message", "--strategy", "--strategy-option", "--file"))
                    if mm: idx = mm[2]; continue
                    if a == "--ff-only": ff_mode = "ff-only"; idx += 1; continue
                    if a in ("--no-ff", "--ff", "--squash"): ff_mode = a; idx += 1; continue
                    if a.startswith("-"): idx += 1; continue
                pos.append(a); idx += 1
            if on_prot or not inspect_ok:
                if ff_mode != "ff-only" or len(pos) != 1: return _deny(ctx, "Non-ff-only git merge into main/master/trunk is forbidden.", "git merge --ff-only <branch>", "git_merge_non_ff", emit)
                mref = pos[0]; m_rem = re.match(r"^(?:refs/remotes/)?([^/]+)/(" + "|".join(re.escape(p_n) for p_n in prot) + r")$", mref, re.IGNORECASE)
                if m_rem:
                    rem_n, prot_n = m_rem.group(1), m_rem.group(2)
                    if prot_n not in prot: return _deny(ctx, f"Case-variant protected ref '{mref}' is forbidden.", "git status", "git_merge_non_ff", emit)
                    if rem_n != "origin": return _deny(ctx, f"Remote-tracking fast-forward merge into '{branch}' is restricted to pinned 'origin' remote (got '{rem_n}').", "git remote -v", "git_pull_local_or_fake_remote", emit)
                    if _run_git_target(tdir, git_inv.git_dir, ["show-ref", "--verify", "--quiet", f"refs/heads/{rem_n}/{prot_n}"]).returncode == 0: return _deny(ctx, f"Local branch 'refs/heads/{rem_n}/{prot_n}' shadows remote-tracking ref.", f"git branch -D {rem_n}/{prot_n}", "git_pull_local_or_fake_remote", emit)
                    sym = _run_git_target(tdir, git_inv.git_dir, ["rev-parse", "--symbolic-full-name", mref])
                    if sym.returncode == 0 and sym.stdout.strip() == f"refs/remotes/{rem_n}/{prot_n}":
                        if not _verify_pinned_origin_url(tdir, git_inv.git_dir, common_dir, ctx, emit): return _deny(ctx, f"Fast-forward merge from unverified, rewritten, or local/fake remote '{rem_n}' is forbidden.", "git remote -v", "git_pull_local_or_fake_remote", emit)
                        continue
                dal = _clean_ref_short(mref)
                if is_second_pass and state_mod.HEX_OID_RE.fullmatch(dal): fe = _run_git_target(tdir, git_inv.git_dir, ["for-each-ref", "--format=%(objectname) %(refname:short)", "refs/heads/"]); dal = next((ln.split(" ", 1)[1].strip() for ln in (fe.stdout.splitlines() if fe.returncode == 0 else ()) if ln.startswith(dal + " ") and ln.split(" ", 1)[1].strip().lower() not in prot), dal)
                if dal.lower() in prot or _run_git_target(tdir, git_inv.git_dir, ["show-ref", "--verify", "--quiet", f"refs/heads/{dal}"]).returncode != 0: return _deny(ctx, f"Local merge target '{mref}' must be a verified local feature branch.", f"{cli} verify-pr-stamps --branch {dal}", "git_merge_non_ff", emit)
                gate_dec = _evaluate_pr_or_merge_gate(ctx, _target_ctx_for(ctx, tdir), dal, mode="local", emit=emit)
                if gate_dec.decision != "allow": return gate_dec
                final_allow = gate_dec
        elif sub == "remote":
            pos = _git_pos(args, ("-t", "-m"), ("--mirror",))
            if len(pos) >= 3 and pos[0] in ("add", "set-url") and any(_is_local_or_same_repo_url(u, tdir, common_dir, is_remote_url=True) for u in pos[2:]): return _deny(ctx, f"Adding or pointing git remote '{pos[1]}' to local/fake repository is forbidden.", "git remote -v", "git_pull_local_or_fake_remote", emit)
            if pos and pos[0] in ("add", "set-url", "rename", "remove", "rm"): return _ask(ctx, f"Mutating git remote configuration ('git remote {pos[0]}') requires explicit user approval.", "GUARD-GIT-REMOTE-MUTATE", emit)
        elif sub == "stash":
            pre_dd = args[: args.index("--")] if "--" in args else args; post_dd = args[args.index("--") + 1 :] if "--" in args else []; s_pos = _git_pos(pre_dd, ("-m",), ("--message", "--pathspec-from-file")); s_act = s_pos[0] if (s_pos and s_pos[0] in ("list", "show", "drop", "pop", "apply", "branch", "clear", "create", "store", "push", "save")) else "push"; has_all = s_act in ("push", "save") and any((a.startswith("--") and len(a) >= 3 and "--all".startswith(a)) or (a.startswith("-") and not a.startswith("--") and "a" in a[1:]) for a in pre_dd); p_specs = (s_pos[1:] if (s_pos and s_pos[0] == "push") else s_pos) + post_dd if s_act == "push" else []; wt_top_s = _target_ctx_for(ctx, tdir).workspace.resolve(); at_wt_top = (_safe_exists(tdir) and tdir.resolve() == wt_top_s); top_ex_re = r"^:(?:/!|!/|\(top,exclude\)|\(exclude,top\))/?\.harness(?:/\*\*)?/?$"; rel_ex_re = r"^:(?:\(exclude\)|!|\^)/?\.harness(?:/\*\*)?/?$"; has_exp_ex = any(re.match(top_ex_re, p) or (at_wt_top and re.match(rel_ex_re, p)) for p in p_specs); safe_lit_specs = bool(p_specs) and all(not p.startswith(":") and not any(ch in p for ch in "*?[") and normalize_rel_path(p).lower() not in ("", ".", "..", ".harness") and not normalize_rel_path(p).lower().startswith(".harness/") and not _safe_exists((Path(p) if os.path.isabs(p) else (tdir / p)) / ".harness") for p in p_specs)
            if has_all and not (has_exp_ex or safe_lit_specs): return _deny(ctx, "git stash with -a/--all would delete gitignored '.harness/' directory; exclude .harness explicitly.", "git stash push -u -- . ':/!.harness'", "GUARD-HARNESS-DELETE", emit)
        elif sub == "clean":
            is_dry = any(a in ("-n", "--dry-run") or (a.startswith("-") and not a.startswith("--") and "n" in a[1:]) for a in args if a != "--"); has_x = any(a == "--ignored" or a.startswith("--ignored=") or (a.startswith("-") and not a.startswith("--") and any(c in a[1:] for c in "xX")) for a in args if a != "--"); excl_h = any(a in ("--exclude=.harness", "--exclude=.harness/", "-e.harness") or (a in ("-e", "--exclude") and i_c + 1 < len(args) and args[i_c + 1].rstrip("/") == ".harness") for i_c, a in enumerate(args))
            if has_x and not is_dry and not excl_h: return _deny(ctx, "git clean with -x/-X would delete gitignored '.harness/' directory; exclude .harness explicitly.", "git clean -fd -e .harness", "GUARD-HARNESS-DELETE", emit)
        elif sub in ("pull", "fetch"):
            pos = _git_pos(args, ("-s", "-X", "-j", "-o"), ("--strategy", "--strategy-option", "--depth", "--deepen", "--shallow-since", "--shallow-exclude", "--jobs", "--server-option", "--negotiation-tip", "--upload-pack"))
            for i_a, a in enumerate(args):
                if a.startswith("--refmap=") or (a == "--refmap" and i_a + 1 < len(args)):
                    rm_v = a.split("=", 1)[1] if "=" in a else args[i_a + 1]
                    if ":" in rm_v and _is_protected_ref(rm_v.rsplit(":", 1)[1], rnames, prot): return _deny(ctx, f"git {sub} --refmap targeting protected ref is forbidden.", "git fetch origin", "git_fetch_refspec_to_protected", emit)
            if "--update-head-ok" in args and (on_prot or not inspect_ok): return _deny(ctx, f"git {sub} --update-head-ok on protected branch is forbidden.", "git fetch origin", "git_fetch_refspec_to_protected", emit)
            for rs in pos[1:]:
                if ":" in rs:
                    dst = rs.rsplit(":", 1)[1]
                    if _is_protected_ref(dst, rnames, prot) or "*" in dst: return _deny(ctx, f"git {sub} writing directly to protected ref ('{rs}') is forbidden.", "git fetch origin", "git_fetch_refspec_to_protected", emit)
            if sub == "pull" and (on_prot or not inspect_ok):
                ff_mode, has_rebase = "default", False
                for a in args:
                    if a == "--": break
                    if a == "--ff-only": ff_mode = "ff-only"
                    elif a in ("--no-ff", "--ff", "--squash"): ff_mode = a
                    elif a in ("-r", "--rebase") or a.startswith("--rebase="): has_rebase = True
                if ff_mode != "ff-only" or has_rebase: return _deny(ctx, "git pull on protected branch requires --ff-only without --rebase.", "git pull --ff-only origin main", "git_pull_local_or_fake_remote", emit)
                rem = pos[0] if pos else "origin"
                if _is_local_or_same_repo_url(rem, tdir, common_dir): return _deny(ctx, f"git pull from local path '{rem}' into protected branch is forbidden.", "git pull --ff-only origin main", "git_pull_local_or_fake_remote", emit)
                if rem != "origin": return _deny(ctx, f"git pull on protected branch is restricted to pinned 'origin' remote (got '{rem}').", "git pull --ff-only origin main", "git_pull_local_or_fake_remote", emit)
                if not _verify_pinned_origin_url(tdir, git_inv.git_dir, common_dir, ctx, emit): return _deny(ctx, f"git pull from unverified, rewritten, or local-backed remote '{rem}' is forbidden.", "git remote -v", "git_pull_local_or_fake_remote", emit)
                for rs in pos[1:]:
                    if any(_clean_ref_short(p).lower() not in prot for p in rs.lstrip("+").split(":", 1) if p): return _deny(ctx, f"git pull of non-protected ref '{rs}' into '{branch}' is forbidden.", "git pull --ff-only origin main", "git_pull_local_or_fake_remote", emit)
        elif sub == "reset" and on_prot: return _deny(ctx, f"git reset on protected branch '{branch}' is forbidden.", "git restore --staged .", "git_reset_rebase_update_ref", emit)
        elif sub == "rebase":
            pos = _git_pos(args, ("-s", "-X", "-x", "-S", "-C"), ("--onto", "--strategy", "--strategy-option", "--exec", "--gpg-sign", "--empty")); t_br = (pos[0] if ("--root" in args and pos) else (pos[1] if len(pos) >= 2 else ""))
            if on_prot or (t_br and _is_protected_ref(t_br, rnames, prot)): return _deny(ctx, "git rebase targeting protected branch main/master/trunk is forbidden.", "git switch feat/topic", "git_reset_rebase_update_ref", emit)
        elif sub == "update-ref":
            pos = _git_pos(args, ("-m",), ())
            if "--stdin" in args or (pos and _is_protected_ref(pos[0], rnames, prot)): return _deny(ctx, "git update-ref on protected ref or HEAD is forbidden.", "git status", "git_reset_rebase_update_ref", emit)
        elif sub == "branch":
            pos = _git_pos(args, ("-u",), ("--set-upstream-to", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at", "--sort", "--format", "--color", "--abbrev")); mut = any(a in ("-f", "--force", "-d", "-D", "--delete", "-m", "-M", "--move", "-c", "-C", "--copy") or (a.startswith("-") and not a.startswith("--") and any(c in a[1:] for c in "fdDmMcC")) for a in args if a != "--"); ro = not mut and any(a in ("-l", "--list", "-a", "--all", "-r", "--remotes", "-v", "-vv", "--show-current") or a.startswith(("--contains", "--no-contains", "--merged", "--no-merged", "--points-at", "--format", "--sort")) or (a.startswith("-") and not a.startswith("--") and any(c in a[1:] for c in "larv")) for a in args if a != "--")
            if mut and (any(_is_bad_local_branch_name(p, rnames, prot) for p in pos) or (on_prot and any(a in ("-m", "-M", "--move", "-d", "-D", "--delete") or (a.startswith("-") and not a.startswith("--") and any(c in a[1:] for c in "mMdD")) for a in args))): return _deny(ctx, "Force-moving, renaming, or deleting protected/shadow branch is forbidden.", "git switch -c feat/topic", "git_branch_force_or_checkout_B_switch_C", emit)
            if not mut and not ro and pos and _is_bad_local_branch_name(pos[0], rnames, prot): return _deny(ctx, f"Creating protected or remote-shadowing local branch '{pos[0]}' is forbidden.", "git switch -c feat/topic", "git_branch_force_or_checkout_B_switch_C", emit)
        elif sub in ("checkout", "switch"):
            shorts = ("-b", "-B") if sub == "checkout" else ("-c", "-C"); longs = ("--orphan",) if sub == "checkout" else ("--create", "--force-create", "--orphan"); c_chars = "bB" if sub == "checkout" else "cC"; idx = 0
            while idx < len(args):
                a = args[idx]
                if a == "--": break
                mb = sp._match_opt(args, idx, shorts, longs)
                if mb:
                    if _is_bad_local_branch_name(mb[1], rnames, prot): return _deny(ctx, f"'git {sub} {mb[0]} {mb[1]}' on protected/shadow branch name is forbidden.", "git switch -c feat/topic", "git_branch_force_or_checkout_B_switch_C", emit)
                    idx = mb[2]; continue
                if a.startswith("-") and not a.startswith("--") and len(a) > 2 and any(ch in a[1:] for ch in c_chars):
                    m_cl = re.search(r"[bBcC](.*)$", a[1:]); b_val = m_cl.group(1) if (m_cl and m_cl.group(1)) else (args[idx + 1] if idx + 1 < len(args) else "")
                    if b_val and _is_bad_local_branch_name(b_val, rnames, prot): return _deny(ctx, f"'git {sub}' creating/resetting protected/shadow branch '{b_val}' is forbidden.", "git switch -c feat/topic", "git_branch_force_or_checkout_B_switch_C", emit)
                    idx += 1 if (m_cl and m_cl.group(1)) else 2; continue
                idx += 1
        elif sub == "worktree":
            idx, saw_add, force_wt, detach_wt, pos_wt = 0, False, False, False, []
            while idx < len(args):
                a = args[idx]
                if a == "--": pos_wt.extend(args[idx + 1 :]); break
                if not saw_add and a == "add": saw_add, idx = True, idx + 1; continue
                if saw_add:
                    mb = sp._match_opt(args, idx, ("-b", "-B"), ("--orphan",))
                    if mb:
                        if _is_bad_local_branch_name(mb[1], rnames, prot): return _deny(ctx, f"'git worktree add {mb[0]} {mb[1]}' on protected/shadow branch is forbidden.", "git worktree list", "git_branch_force_or_checkout_B_switch_C", emit)
                        idx = mb[2]; continue
                    if a in ("-f", "--force"): force_wt = True
                    elif a in ("-d", "--detach"): detach_wt = True
                    elif a.startswith("-") and not a.startswith("--") and len(a) > 2 and ("b" in a[1:] or "B" in a[1:]):
                        m_cl = re.search(r"[bB](.*)$", a[1:]); b_val = m_cl.group(1) if (m_cl and m_cl.group(1)) else (args[idx + 1] if idx + 1 < len(args) else "")
                        if b_val and _is_bad_local_branch_name(b_val, rnames, prot): return _deny(ctx, f"'git worktree add' on protected/shadow branch '{b_val}' is forbidden.", "git worktree list", "git_branch_force_or_checkout_B_switch_C", emit)
                        idx += 1 if (m_cl and m_cl.group(1)) else 2; continue
                    elif not a.startswith("-"): pos_wt.append(a)
                idx += 1
            if saw_add and force_wt and not detach_wt and len(pos_wt) >= 2 and _is_protected_ref(pos_wt[1], rnames, prot): return _deny(ctx, "Force-checking out protected branch in secondary worktree is forbidden.", "git worktree list", "git_branch_force_or_checkout_B_switch_C", emit)
        elif sub == "symbolic-ref":
            pos = _git_pos(args, ("-m",), ())
            if (any(a in ("-d", "--delete") for a in args) or len(pos) >= 2) and (not pos or _is_protected_ref(pos[0], rnames, prot)): return _deny(ctx, "Mutating HEAD or protected ref via git symbolic-ref is forbidden.", "git switch feat/topic", "git_symbolic_ref_protected", emit)
    return final_allow
def _extract_harness_cli_args(argv: list[str]) -> Optional[list[str]]:
    if not argv: return None
    b0 = os.path.basename(argv[0])
    if b0 in ("harness.py", "harness_core.py", "stamp-gate.sh", "harness-doctor.sh"): return argv[1:]
    if b0 in ("python", "python3") or re.match(r"^python3\.\d+$", b0):
        idx = 1
        while idx < len(argv):
            a = argv[idx]
            if a in ("-W", "-X", "--check-hash-based-pycs") and idx + 1 < len(argv): idx += 2; continue
            if a == "-m" or (a.startswith("-") and not a.startswith("--") and a.endswith("m")):
                if idx + 1 < len(argv) and any(argv[idx + 1] == m or argv[idx + 1].endswith("." + m) for m in ("harness", "harness_core")): return argv[idx + 2 :]
                return None
            if a.startswith("-") and not a.startswith("--") and "m" in a[1:]: mod = a[1:].split("m", 1)[1]; return argv[idx + 1 :] if any(mod == m or mod.endswith("." + m) for m in ("harness", "harness_core")) else None
            if a.startswith("-"): idx += 1; continue
            return argv[idx + 1 :] if os.path.basename(a) in ("harness.py", "harness_core.py") else None
    return None
def _parse_harness_opts(sub: str, rest: list[str]) -> tuple[dict[str, Optional[str]], bool]:
    spec = HARNESS_SUB_OPTS.get(sub)
    if spec is None: return {}, True
    parsed: dict[str, Optional[str]] = {}; idx = 0
    while idx < len(rest):
        tok = rest[idx]
        if tok == "--": break
        if tok in ("-h", "--help"): parsed["--help"] = None; idx += 1; continue
        if tok.startswith("--"):
            opt_p, has_eq, eq_v = tok.partition("="); matches = [(fn, tv) for fn, tv in spec if fn == opt_p] or [(fn, tv) for fn, tv in spec if fn.startswith(opt_p)]
            if len(matches) != 1: return parsed, True
            canon, takes_v = matches[0]
            if takes_v:
                if has_eq: parsed[canon], idx = eq_v, idx + 1
                elif idx + 1 < len(rest): parsed[canon], idx = rest[idx + 1], idx + 2
                else: return parsed, True
            else:
                if has_eq: return parsed, True
                parsed[canon], idx = None, idx + 1
            continue
        if tok.startswith("-") and len(tok) > 1: return parsed, True
        idx += 1
    return parsed, False
def _check_harness_cli(seg: sp.ParsedSegment, ctx: HarnessContext, conv_state: Optional[Mapping[str, Any]], emit: bool) -> Optional[CommandDecision]:
    c_args = _extract_harness_cli_args(seg.argv)
    if c_args is None: return None
    idx = 0
    while idx < len(c_args) and (c_args[idx] == "--json" or ("--json".startswith(c_args[idx]) and c_args[idx].startswith("--j"))): idx += 1
    if idx >= len(c_args): return None
    sub, rest, t_ctx, cli = c_args[idx], c_args[idx + 1 :], _target_ctx_for(ctx, seg.cwd), f"python3 {ctx.cli_path}"
    if sub == "quiet":
        q_rest = [x for x in rest[:1] if x != "--json"] + rest[1:] if rest else []
        if not q_rest or q_rest[0].startswith("-"): return _deny(ctx, "Malformed 'harness quiet' invocation.", f"{cli} quiet test -- pytest -q", "GUARD-QUIET-BYPASS", emit)
        inner = q_rest[2:] if (len(q_rest) >= 2 and q_rest[1] == "--") else q_rest[1:]
        if not inner: return None
        if any(ch in inner[0] for ch in (" ", "\t", "\n", ";", "|", "&", "`", "$", "(", ")", "<", ">", '"', "'")):
            return _deny(ctx, "Blocked shell command string passed as executable name to harness quiet.", "git status", "GUARD-QUIET-BYPASS", emit)
        for cand_in in dict.fromkeys((" ".join(shlex.quote(x) for x in inner), " ".join(inner))):
            inner_dec = evaluate_command(cand_in, t_ctx, conv_state=conv_state, is_second_pass=True, base_cwd=seg.cwd)
            if inner_dec.decision != "allow": return _deny(ctx, f"Blocked command wrapped inside harness quiet ({inner_dec.reason or inner_dec.decision}).", "git status", inner_dec.rule_id or "GUARD-QUIET-BYPASS", emit)
        return None
    opts, bad_opt = _parse_harness_opts(sub, rest)
    if bad_opt: return _deny(ctx, f"Unrecognized or ambiguous option passed to 'harness.py {sub}'.", f"{cli} {sub} --help", "GUARD-HARNESS-CLI-OPT", emit)
    if "--help" in opts: return None
    if sub == "evolve" and ("--apply" in opts or "--rollback" in opts): return _ask(ctx, "Applying or rolling back harness self-evolution requires explicit user approval.", "GUARD-EVOLVE-APPLY", emit)
    if sub in ("doctor", "harness-doctor.sh") and "--fix" in opts and "--dry-run" not in opts and opts.get("--only") in (None, "config"): return _ask(ctx, "doctor --fix modifying .harness/config.json requires explicit user approval.", "GUARD-DOCTOR-CONFIG", emit)
    if sub == "pr-review-reset" or "--reset-rounds" in opts or "--circuit-breaker-override" in opts: return _ask(ctx, "Resetting review rounds or overriding circuit breaker requires explicit user approval.", "GUARD-CIRCUIT-BREAKER", emit)
    if "--record-stdin" in opts or "--record-file" in opts: return _ask(ctx, "Manual review verdict injection (--record-stdin/--record-file) requires explicit user approval.", "GUARD-MANUAL-VERDICT", emit)
    if sub in ("pr-review", "pr-review-stamp") and (opts.get("--verdict") or "").strip().upper() == "PASS": return _ask(ctx, "Manual 'pr-review --verdict PASS' stamping requires explicit user approval.", "GUARD-MANUAL-PR-PASS", emit)
    if sub == "mutation":
        if "--llm-report" in opts: return _ask(ctx, "mutation --llm-report requires explicit user approval.", "GUARD-MUTATION-LLM", emit)
        thr_s = opts.get("--threshold")
        if thr_s is not None:
            min_thr = max(70, int(t_ctx.config.get("mutationThreshold", 70)))
            if not thr_s.lstrip("-").isdigit() or int(thr_s) < min_thr: return _ask(ctx, f"Lowering mutation threshold below {min_thr} requires explicit user approval.", "GUARD-MUTATION-THRESHOLD", emit)
    if sub in ("review", "external-review", "pre-pr-run"):
        kind = (opts.get("--kind") or "pre-pr").strip(); r_kind = kind if kind in ("spec-plan", "pre-pr", "tdd") else "pre-pr"
        mr_raw = opts.get("--max-rounds"); mr_val: Optional[int] = int(mr_raw) if (mr_raw is not None and mr_raw.isdigit()) else None
        if mr_raw is not None and mr_val is None: return _ask(ctx, "Invalid --max-rounds override requires user review.", "GUARD-PROVIDER-OVERRIDE", emit)
        is_ovr, reasons = config_mod.is_provider_override(t_ctx.main_project_root, cli_provider=opts.get("--provider"), cli_model=opts.get("--model"), cli_max_rounds=mr_val, review_kind=r_kind, env={**os.environ, **seg.effective_env})
        eff_cli = (opts.get("--effort") or "").strip()
        if eff_cli:
            rev = t_ctx.config.get("review", {}); prov = (opts.get("--provider") or (rev.get("providers") or ["agy_cli"])[0]).strip(); eff_key = "agyEfforts" if prov == "agy_cli" else "openrouterEfforts"
            if eff_cli != str((rev.get(eff_key) or {}).get(r_kind) or "").strip(): reasons.append("--effort"); is_ovr = True
        if is_ovr: return _ask(ctx, f"Overriding configured review chain ({', '.join(reasons)}) requires explicit user approval.", "GUARD-PROVIDER-OVERRIDE", emit)
    if sub in ("track", "track-register"):
        ex_cls, new_cls = (state_mod.read_json_file(t_ctx.branch_state_dir / "track.json") or {}).get("class"), (opts.get("--class") or "").strip()
        if ex_cls and new_cls and ex_cls != new_cls: return _ask(ctx, f"Re-classifying track '{ex_cls}' -> '{new_cls}' changes the file/LOC budget and requires explicit user approval.", "GUARD-TRACK-RECLASSIFY", emit)
    if sub == "quick-fix" or (sub in ("track", "track-register") and (opts.get("--class") or "") == "quick_fix"):
        sdir = t_ctx.branch_state_dir; ex_track = state_mod.read_json_file(sdir / "track.json")
        if isinstance(ex_track, dict) and ex_track.get("class") not in (None, "quick_fix"): return _ask(ctx, f"Switching existing '{ex_track.get('class')}' track to quick_fix requires explicit user approval.", "GUARD-LATE-QUICK-FIX", emit)
        if sdir.is_dir() and (any(sdir.glob("review-rounds-*.json")) or (sdir / "pr-review-pass.json").is_file() or (sdir / "pre-pr-review.json").is_file()): return _ask(ctx, "Registering quick_fix after review rounds exist requires explicit user approval.", "GUARD-LATE-QUICK-FIX", emit)
        untracked = state_mod.run_git(t_ctx.workspace, ["ls-files", "--others", "--exclude-standard", "--", "docs/superpowers/specs", "docs/superpowers/plans"])
        if untracked.returncode == 0 and any(ln.strip().endswith(".md") for ln in untracked.stdout.splitlines()): return _ask(ctx, "Registering quick_fix while spec/plan markdown exists requires explicit user approval.", "GUARD-LATE-QUICK-FIX", emit)
        base_ref = state_mod.resolve_base_branch(t_ctx.workspace, str(t_ctx.config.get("baseBranch") or ""))
        if base_ref:
            bdiff = state_mod.run_git(t_ctx.workspace, ["diff", "--name-only", f"{base_ref}..HEAD", "--", "docs/superpowers/specs", "docs/superpowers/plans"])
            if bdiff.returncode == 0 and any(ln.strip().endswith(".md") for ln in bdiff.stdout.splitlines()): return _ask(ctx, "Registering quick_fix on a branch with committed spec/plan docs requires explicit user approval.", "GUARD-LATE-QUICK-FIX", emit)
    return None
def _is_pkg_verified_in_dir(pkg: str, target_dir: Path, ctx: HarnessContext) -> bool:
    t_ctx = _target_ctx_for(ctx, target_dir); c7 = state_mod.read_json_file(t_ctx.branch_state_dir / "context7-verified.json")
    if isinstance(c7, dict) and isinstance(c7.get("packages"), dict) and pkg in c7["packages"]: return True
    specs_dir = t_ctx.workspace / "docs" / "superpowers" / "specs"
    if specs_dir.is_dir():
        pat = re.compile(r"`" + re.escape(pkg) + r"`")
        for sf in sorted(specs_dir.glob("*.md")):
            m = re.search(r"^##\s+Global\s+Constraints\b(.*)$", sf.read_text(encoding="utf-8", errors="replace"), re.MULTILINE | re.DOTALL)
            if m and pat.search(re.split(r"\n##\s+", m.group(1), maxsplit=1)[0]): return True
    return False
def _check_pkg_mobile_and_auditor(seg: sp.ParsedSegment, ctx: HarnessContext, conv_state: Optional[Mapping[str, Any]], emit: bool) -> Optional[CommandDecision]:
    if not seg.argv: return None
    cli, cb, args = f"python3 {ctx.cli_path}", os.path.basename(seg.argv[0]), seg.argv[1:]; is_auditor = bool((conv_state and (conv_state.get("subagentTier") == "auditor" or str(conv_state.get("activeSubagentRole") or "").endswith(("auditor", "reviewer")))) or os.environ.get("HARNESS_SUBAGENT_READONLY") == "1")
    if is_auditor:
        if any(t.op in ("write", "delete") for t in seg.file_touches) or cb in AUDITOR_MUTATING_BINS: return _deny(ctx, f"Read-only auditor subagent cannot execute mutating command '{cb}'.", "git status", "GUARD-AUDITOR-READONLY", emit)
        if cb == "git" and args:
            gi = sp.parse_git_invocation(seg)
            if gi and (gi.subcommand in GIT_MUTATING_SUBS or (gi.subcommand == "branch" and any(a.startswith("-") and a not in ("-a", "-r", "-v", "-vv", "--list", "--show-current") for a in gi.subcommand_args))): return _deny(ctx, f"Read-only auditor subagent cannot execute mutating 'git {gi.subcommand}'.", "git status", "GUARD-AUDITOR-READONLY", emit)
    pkgs, explicit_dir = sp.extract_install_packages(seg.argv, seg.cwd)
    for pkg in pkgs:
        if not all(_is_pkg_verified_in_dir(pkg, d, ctx) for d in ((explicit_dir,) if explicit_dir != seg.cwd else seg.candidate_cwds)): return _deny(ctx, f"Package '{pkg}' is not verified via Context7 or Global Constraints.", f"{cli} context7 --package {pkg} --version 1.0.0 --source locked", "GUARD-CONTEXT7-PKG", emit)
    if cb == "adb" and "logcat" in args:
        after = args[args.index("logcat") + 1 :]
        if not any(a == "-d" or (a.startswith("-") and not a.startswith("--") and "d" in a[1:]) for a in after): return _deny(ctx, "Unbounded 'adb logcat' stream blocked; use bounded mobile-logs snapshot.", f"{cli} mobile-logs --platform android", "GUARD-MOBILE-LOGS", emit)
    if (cb == "xcrun" and args[:1] == ["simctl"]) or cb == "simctl":
        s_args = args[1:] if cb == "xcrun" else args
        if "log" in s_args and s_args[s_args.index("log") + 1 : s_args.index("log") + 2] == ["stream"]:
            if not any(a in ("--timeout", "--last") or a.startswith(("--timeout=", "--last=")) for a in s_args[s_args.index("log") + 2 :]): return _deny(ctx, "Unbounded 'simctl log stream' blocked; use bounded mobile-logs snapshot.", f"{cli} mobile-logs --platform ios", "GUARD-MOBILE-LOGS", emit)
    return None
def _origin_repo_slug(workspace: Path) -> str:
    u_res = state_mod.run_git(workspace, ["remote", "get-url", "origin"])
    if u_res.returncode != 0: return ""
    m = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?$", u_res.stdout.strip(), re.IGNORECASE); return m.group(1).lower() if m else ""
def _detect_auto_quiet_label(parsed: sp.ParsedCommand, ctx: HarnessContext) -> Optional[str]:
    if len(parsed.segments) != 1: return None
    seg = parsed.segments[0]
    if not seg.argv or seg.redirects or seg.in_pipeline or seg.has_heredoc_stdin or _extract_harness_cli_args(seg.argv) is not None or any(a in ("--watch", "--interactive", "-i") for a in seg.argv[1:]): return None
    cb, args = os.path.basename(seg.argv[0]), seg.argv[1:]; extra_bins = {os.path.basename(str(b)) for b in (ctx.config.get("shield", {}).get("quietAutoWrapExtraBins") or []) if str(b).strip()}
    if cb in ("pytest", "py.test") or (cb in ("python", "python3") and len(args) >= 2 and args[0] == "-m" and args[1] in ("unittest", "pytest")): return "test"
    if cb in NOISY_NPM_BINS and args:
        s0 = args[0]
        if s0 in ("test", "t", "tst") or (s0 == "run" and len(args) >= 2 and args[1].startswith("test")): return "test"
        if s0 == "build" or (s0 == "run" and len(args) >= 2 and args[1].startswith(("build", "typecheck"))): return "build"
        if s0 == "lint" or (s0 == "run" and len(args) >= 2 and args[1].startswith("lint")): return "lint"
    if cb in ("dotnet", "cargo", "go", "swift") and args and args[0] in ("test", "build", "check", "clippy"): return "test" if args[0] == "test" else "build"
    return "build" if cb in ("gradle", "gradlew", "xcodebuild") else ("exec" if cb in extra_bins else None)
def evaluate_command(
    command: str, ctx: HarnessContext, conv_state: Optional[Mapping[str, Any]] = None,
    is_second_pass: bool = False, base_cwd: Optional[Path] = None,
) -> CommandDecision:
    """Evaluate a shell CommandLine against all security, protected-ref, stamp, and 2nd-pass autoQuiet gates."""
    emit, cli = (not is_second_pass), f"python3 {ctx.cli_path}"
    if not command or not command.strip(): return CommandDecision(decision="allow")
    eff_cwd = base_cwd if base_cwd is not None else ctx.workspace; eff_ctx = _target_ctx_for(ctx, eff_cwd); seed_env = {k: v for k, v in os.environ.items() if k.startswith("HARNESS_")}
    try: parsed = sp.analyze_shell_command(command, eff_cwd, base_env=seed_env)
    except sp.ShellSecurityError as exc: err_s = str(exc); rid = "git_c_core_hooksPath_or_GIT_CONFIG_env" if any(x in err_s.lower() for x in ("git_config", "hookspath", "git -c", "git config")) else "GUARD-SHELL-PARSER"; return _deny(eff_ctx, err_s, "git status", rid, emit)
    first_ask: Optional[CommandDecision] = None; pr_intent: Optional[CommandDecision] = None; saw_branch_switch = saw_symlink = saw_repo_mutation = saw_gated_pr_merge = False; compound_toctou_reason = ""
    for seg in parsed.segments:
        cb = os.path.basename(seg.argv[0]) if seg.argv else ""; has_seg_writes = any(t.op in ("write", "delete") for t in seg.file_touches)
        if saw_symlink and has_seg_writes: compound_toctou_reason = compound_toctou_reason or "Chaining 'ln' before file writes in a compound command is forbidden."
        if saw_gated_pr_merge and (has_seg_writes or cb in AUDITOR_MUTATING_BINS): compound_toctou_reason = compound_toctou_reason or "Chaining file mutations after gated PR/merge is forbidden."
        for dec in (_check_file_touches(seg, eff_ctx, emit), _check_content_payloads(seg, sp.parse_git_invocation(seg) if seg.argv else None, eff_ctx, emit), (_check_harness_cli(seg, eff_ctx, conv_state, emit) if seg.argv else None), (_check_pkg_mobile_and_auditor(seg, eff_ctx, conv_state, emit) if seg.argv else None)):
            if dec is not None:
                if dec.decision == "deny": return dec
                if first_ask is None: first_ask = dec
        if not seg.argv:
            if has_seg_writes: saw_repo_mutation = True
            continue
        git_inv = sp.parse_git_invocation(seg)
        if git_inv is not None:
            gsub = git_inv.subcommand
            if saw_branch_switch and (gsub in GIT_MUTATING_SUBS or gsub == "branch"): compound_toctou_reason = compound_toctou_reason or f"Chaining branch switch before 'git {gsub}' is forbidden; run branch switch separately."
            if gsub == "merge" and not any(a in ("--abort", "--quit") for a in git_inv.subcommand_args):
                if saw_repo_mutation: compound_toctou_reason = compound_toctou_reason or "Chaining state/ref mutations with 'git merge' is forbidden; run merge standalone."
                saw_gated_pr_merge = True
            elif saw_gated_pr_merge and (gsub in GIT_MUTATING_SUBS or gsub == "branch"): compound_toctou_reason = compound_toctou_reason or "Chaining mutating git operations after gated PR/merge is forbidden."
            g_dec = _check_git_protected_refs(git_inv, eff_ctx, emit, is_second_pass=is_second_pass)
            if g_dec is not None:
                if g_dec.decision == "deny": return g_dec
                if g_dec.decision == "force_ask" and first_ask is None: first_ask = g_dec
                elif g_dec.pr_intent_mode: pr_intent = g_dec
            is_path_only_co = gsub == "checkout" and bool(git_inv.subcommand_args) and git_inv.subcommand_args[0] == "--"
            if gsub in ("switch", "checkout") and not is_path_only_co: saw_branch_switch = saw_repo_mutation = True
            elif gsub in GIT_MUTATING_SUBS or (gsub == "branch" and not any(a in ("-l", "--list", "-a", "--all", "--show-current") for a in git_inv.subcommand_args)): saw_repo_mutation = True
        if cb == "gh":
            gh_info = sp.parse_gh_invocation(seg.argv, seg.arg_dynamic)
            if gh_info.get("kind") == "pr_create":
                if saw_branch_switch or saw_repo_mutation: compound_toctou_reason = compound_toctou_reason or "Chaining commit/branch/file mutations with 'gh pr create' is forbidden; commit and verify stamps first."
                saw_gated_pr_merge = True
                for c_dir in seg.candidate_cwds:
                    t_ctx = _target_ctx_for(eff_ctx, c_dir); raw_repo_ovr = str(gh_info.get("repo") or seg.effective_env.get("GH_REPO") or os.environ.get("GH_REPO") or "").strip().lower().rstrip("/")
                    if raw_repo_ovr.startswith("github.com/"): raw_repo_ovr = raw_repo_ovr[len("github.com/") :]
                    if raw_repo_ovr.endswith(".git"): raw_repo_ovr = raw_repo_ovr[:-4]
                    gh_host = str(seg.effective_env.get("GH_HOST") or os.environ.get("GH_HOST") or "").strip().lower()
                    if (gh_host and gh_host != "github.com") or (raw_repo_ovr and raw_repo_ovr != _origin_repo_slug(t_ctx.workspace)): return _deny(eff_ctx, f"PR creation blocked: repo/host override '{raw_repo_ovr or gh_host}' does not match current repository origin.", "gh pr create --fill", "GUARD-PR-REPO-OVERRIDE", emit)
                    if t_ctx.branch.lower() in (*protected_branches(t_ctx), "head"): return _deny(eff_ctx, f"PR creation blocked: cannot run 'gh pr create' from '{t_ctx.branch}'.", "git switch -c feat/topic", "GUARD-PR-FROM-MAIN", emit)
                    base_ovr = str(gh_info.get("base") or "").strip(); raw_base = state_mod.resolve_base_branch(t_ctx.workspace, str(t_ctx.config.get("baseBranch") or "")); exp_base = raw_base[7:] if raw_base.startswith("origin/") else raw_base
                    if base_ovr and (base_ovr == t_ctx.branch or (exp_base and _clean_ref_short(base_ovr) != exp_base)): return _deny(eff_ctx, f"PR creation blocked: '--base {base_ovr}' does not match base branch '{exp_base or 'main'}'.", f"gh pr create --base {exp_base or 'main'} --fill", "GUARD-PR-HEAD-MISMATCH", emit)
                    head_ovr = str(gh_info.get("head") or "").strip()
                    if head_ovr:
                        h_br = head_ovr.split(":", 1)[-1].strip()
                        if h_br.lower() in (*protected_branches(t_ctx), "head") or h_br != t_ctx.branch: return _deny(eff_ctx, f"PR creation blocked: '--head {head_ovr}' does not match checked-out branch '{t_ctx.branch}'.", f"git switch {h_br}", "GUARD-PR-HEAD-MISMATCH", emit)
                    pr_dec = _evaluate_pr_or_merge_gate(eff_ctx, t_ctx, t_ctx.branch, mode="remote", emit=emit)
                    if pr_dec.decision == "deny": return pr_dec
                    if pr_dec.decision == "force_ask" and first_ask is None: first_ask = pr_dec
                    else: pr_intent = pr_dec
        if cb == "ln": saw_symlink = True
        if has_seg_writes: saw_repo_mutation = True
    if parsed.has_background and saw_repo_mutation: compound_toctou_reason = compound_toctou_reason or "Backgrounding ('&') mutating git or file commands is forbidden."
    if saw_gated_pr_merge and len(parsed.segments) > 1: compound_toctou_reason = compound_toctou_reason or "Gated 'git merge' / 'gh pr create' must run as a standalone single-segment command."
    if compound_toctou_reason: return _deny(eff_ctx, compound_toctou_reason, "git status", "GUARD-COMPOUND-TOCTOU", emit)
    if first_ask is not None: return first_ask
    base_allow = pr_intent if pr_intent is not None else CommandDecision(decision="allow")
    if not is_second_pass and eff_ctx.config.get("shield", {}).get("autoQuiet") == "on" and not base_allow.pr_intent_mode:
        q_label = _detect_auto_quiet_label(parsed, eff_ctx)
        if q_label is not None:
            wrapped = f"python3 {shlex.quote(str(eff_ctx.cli_path))} quiet {q_label} -- {command.strip()}"
            if (state_mod.read_json_file(eff_ctx.state_root / "runtime-capabilities.json") or {}).get("preToolUpdatedInput") is False: return _deny(eff_ctx, "Noisy build/test command must run via harness quiet.", wrapped, "GUARD-AUTO-QUIET-FALLBACK", emit)
            second = evaluate_command(wrapped, eff_ctx, conv_state=conv_state, is_second_pass=True, base_cwd=eff_cwd)
            if second.decision != "allow": return _deny(eff_ctx, f"Auto-quiet second-pass security validation failed ({second.reason or second.decision}).", cli, "GUARD-AUTO-QUIET-SECOND-PASS", emit)
            return CommandDecision(decision="allow", overwrite_command=wrapped)
    return base_allow
