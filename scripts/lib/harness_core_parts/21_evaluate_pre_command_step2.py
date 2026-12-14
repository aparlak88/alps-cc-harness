# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

HARNESS_OUTPUT_PREFIXES = (
    "docs/superpowers/specs/",
    "docs/superpowers/plans/",
    "docs/walkthroughs/",
    "docs/canon/",
    "docs/parking-lot.md",
    ".harness/",
)
HARNESS_OUTPUTS_STAGED_REASON = (
    "Harness çıktıları (docs/superpowers, docs/walkthroughs, docs/canon, docs/parking-lot.md, .harness/) git'e eklenemez."
)


def _harness_outputs_not_ignored_reason() -> str:
    """Deny reason for a broad add while ``.gitignore`` does not yet cover every harness output path."""
    return (
        "Harness çıktı yolları (docs/superpowers/specs/, docs/superpowers/plans/, docs/walkthroughs/, docs/canon/, "
        "docs/parking-lot.md, .harness/) .gitignore kapsamında değil; geniş kapsamlı git add bunları ekleyebilir. "
        f"`\"{PLUGIN_ROOT}/scripts/harness-doctor.sh\" --fix --only gitignore --yes` çalıştırın veya yalnızca açık dosya yollarını ekleyin."
    )


def _harness_outputs_tracked_reason(tracked: list[str]) -> str:
    """Deny reason for a broad stage that would pick up already-tracked, modified harness outputs."""
    shown = " ".join(tracked[:5]) + (" ..." if len(tracked) > 5 else "")
    return (
        f"Git'te izlenen harness çıktıları değişmiş ({shown}); bu komut onları commit'e ekler. "
        "Önce 'git rm --cached <yol>' ile izlemeden çıkarın (dosya çalışma ağacında kalır) veya yalnızca açık dosya yollarını ekleyin."
    )
_GIT_COMMIT_VALUE_OPTS = (
    "-m", "--message", "-F", "--file", "-C", "--reuse-message", "-c", "--reedit-message", "-t", "--template",
    "--author", "--date", "--cleanup", "--fixup", "--squash", "--trailer", "--pathspec-from-file",
)


def _git_stages_harness_output(seg: list[str], git_subcmd: str, subcmd_idx: int, git_target_dir: Path, seg_ws: Path) -> str:
    """Return a deny reason when a ``git add|stage|commit`` segment would stage a harness output path (spec §4.12), else ``""``."""
    if git_subcmd not in ("add", "stage", "commit") or subcmd_idx < 0:
        return ""
    is_add = git_subcmd != "commit"
    force = add_all = tracked_all = ancestor = include = False
    paths: list[str] = []
    i, n, after_dd = subcmd_idx + 1, len(seg), False
    while i < n:
        tok = seg[i]
        i += 1
        if after_dd or not tok.startswith("-") or tok == "-":
            paths.append(tok)
        elif tok == "--":
            after_dd = True
        elif tok.startswith("--pathspec-from-file"):
            ancestor = True
            i += 0 if "=" in tok else 1
        elif is_add:
            short = "" if tok.startswith("--") else tok[1:]
            force = force or _match_long_flag(tok, "--force", "--f")[0] or "f" in short
            add_all = add_all or _match_long_flag(tok, "--all", "--a")[0] or "A" in short
            tracked_all = tracked_all or _match_long_flag(tok, "--update", "--u")[0] or "u" in short
        elif tok in _GIT_COMMIT_VALUE_OPTS:
            i += 1
        elif tok == "--all":
            tracked_all = True
        elif _match_long_flag(tok, "--include", "--inc")[0]:
            include = True
        elif not tok.startswith("--"):
            for j, ch in enumerate(tok[1:], 1):
                if ch == "a":
                    tracked_all = True
                if ch == "i":
                    include = True
                if ch in "mFCct":
                    i += 1 if j == len(tok) - 1 else 0
                    break
    if (add_all or tracked_all) and not paths:
        ancestor = True  # whole-tree flags ignore the subdirectory cwd
    try:
        root = Path(os.path.realpath(str(seg_ws)))
        base = os.path.realpath(str(git_target_dir))
    except OSError:
        root, base = seg_ws, str(git_target_dir)
    positive = broad = False  # an exclude-only pathspec list means "everything except"
    for raw in paths:
        path_base = base
        if raw.startswith(":"):
            # Pathspec magic: ':(top,glob)x', ':/x', ':!x' -- skip exclusions, honour 'top', keep the path.
            long_magic = re.match(r":\(([^)]*)\)(.*)$", raw, re.S)
            if long_magic:
                magic = {w.split("=", 1)[0].strip() for w in long_magic.group(1).split(",")}
                raw = long_magic.group(2)
            else:
                short_magic = re.match(r":([/!^]*):?(.*)$", raw, re.S)
                magic = {"top" if c == "/" else "exclude" for c in short_magic.group(1)}
                raw = short_magic.group(2)
            if "exclude" in magic:
                continue
            if not magic <= {"", "top", "glob", "literal"}:
                # icase/attr/... can match outputs the literal check misses: treat as whole-tree.
                broad = ancestor = True
                continue
            if "top" in magic:
                path_base = str(root)
        positive = True
        literal = re.split(r"[*?\[]", raw, maxsplit=1)
        lit = literal[0] if len(literal) == 1 else posixpath.dirname(literal[0])
        cand = os.path.normpath(os.path.join(path_base, lit or "."))
        cand = os.path.join(os.path.realpath(os.path.dirname(cand)), os.path.basename(cand))
        rel = os.path.relpath(cand, str(root))
        rel = rel.replace(os.sep, "/")
        if rel.startswith(".."):
            continue
        if any(rel == p or (p.endswith("/") and (rel + "/").startswith(p)) for p in HARNESS_OUTPUT_PREFIXES):
            return HARNESS_OUTPUTS_STAGED_REASON
        if rel == "." or any(p.startswith(rel + "/") for p in HARNESS_OUTPUT_PREFIXES):
            ancestor = True
    if not positive:
        ancestor = ancestor or bool(paths)
    if not is_add and (include or broad or not positive):
        # A commit without an --only pathspec records the whole index: deny already-staged harness outputs.
        staged = _run_git(seg_ws, ["diff", "--cached", "--name-only", "--", *HARNESS_OUTPUT_PREFIXES])
        if staged.returncode != 0 or staged.stdout.strip():
            return HARNESS_OUTPUTS_STAGED_REASON
    if not ancestor:
        return ""
    # Tracked harness outputs (e.g. committed before the harness ignored them) are staged by add ./-A/-u and commit -a/<broad pathspec>.
    tracked = _run_git(seg_ws, ["ls-files", "-m", "-d", "--", *HARNESS_OUTPUT_PREFIXES])
    if tracked.returncode != 0:
        return HARNESS_OUTPUTS_STAGED_REASON
    tracked_paths = sorted({line.strip() for line in tracked.stdout.splitlines() if line.strip()})
    if tracked_paths:
        return _harness_outputs_tracked_reason(tracked_paths)
    if not is_add or (tracked_all and not add_all):
        return ""
    if force:
        return HARNESS_OUTPUTS_STAGED_REASON
    probes = [p if not p.endswith("/") else p + ".harness-probe" for p in HARNESS_OUTPUT_PREFIXES]
    res = _run_git(seg_ws, ["check-ignore", "--no-index", "--", *probes])
    if res.returncode not in (0, 1):
        return _harness_outputs_not_ignored_reason()
    ignored = {line.strip() for line in res.stdout.splitlines()}
    return _harness_outputs_not_ignored_reason() if any(p not in ignored for p in probes) else ""


def _evaluate_pre_command_step2(base_common_dir, branch_pipeline_entry, branch_pipeline_uncertain, cwds, exe_base, from_cond_shell, get_ws_ctx, in_cond_block, prev_delim, seg, seg_cwd, seg_delim, virtual_branches, workspace, ws_resolve_memo):
    # Gate 2: PR-only main/master guard
    if exe_base == "git":
        git_subcmd, git_target_dir, subcmd_idx = _parse_git_invocation(seg, seg_cwd)
        seg_ws = _resolve_segment_workspace(workspace, base_common_dir, git_target_dir, ws_resolve_memo)
        ctx = get_ws_ctx(seg_ws)
        if ctx["ignored"]:
            return ("C", None, {})
        staged_reason = _git_stages_harness_output(seg, git_subcmd, subcmd_idx, git_target_dir, seg_ws)
        if staged_reason:
            return ("R", {"decision": "deny", "reason": staged_reason}, None)
        ws_key = str(seg_ws)
        effective_branches = virtual_branches.get(ws_key, {ctx["branch"]})
        is_protected_branch = any(b in ("main", "master") for b in effective_branches)
        rem_res = ctx["remRes"]
        remotes = ctx["remotes"]

        switched, proven_switch = _parse_git_branch_switch(seg, git_subcmd, subcmd_idx, seg_ws)
        if switched is not None:
            cur_set = set(virtual_branches.get(ws_key, {ctx["branch"]}))
            if ws_key not in branch_pipeline_entry:
                branch_pipeline_entry[ws_key] = set(cur_set)
            unconditional = (
                proven_switch
                and len(cwds) == 1
                and not in_cond_block
                and not from_cond_shell
                and prev_delim not in ("||", "|", "|&")
                and seg_delim == "&&"
            )
            if switched == "-":
                cur_set.add("main")
                virtual_branches[ws_key] = cur_set
                branch_pipeline_uncertain.add(ws_key)
            elif unconditional:
                virtual_branches[ws_key] = {switched}
                branch_pipeline_uncertain.add(ws_key)
            else:
                cur_set.add(switched)
                virtual_branches[ws_key] = cur_set
                branch_pipeline_uncertain.add(ws_key)
            return ("C", None, {})

        if git_subcmd == "push":
            if subcmd_idx >= 0:
                pos: list[str] = []
                push_all_or_mirror = False
                pi = subcmd_idx + 1
                pn = len(seg)
                saw_push_dd = False
                push_val_opts = ("-o", "--push-option", "--repo", "--receive-pack", "--exec", "--upload-pack")
                while pi < pn:
                    ptok = seg[pi]
                    if not saw_push_dd and ptok == "--":
                        saw_push_dd = True
                        pi += 1
                        continue
                    if not saw_push_dd and ptok.startswith("-"):
                        if ptok in ("--all", "--mirror", "--branches"):
                            push_all_or_mirror = True
                        elif ptok in push_val_opts:
                            pi += 2
                            continue
                        elif not ptok.startswith("--") and len(ptok) > 2 and "o" in ptok[1:]:
                            if ptok.index("o") == len(ptok) - 1:
                                pi += 2
                                continue
                            pi += 1
                            continue
                        pi += 1
                        continue
                    pos.append(ptok)
                    pi += 1

                targets_main = "ok"
                if push_all_or_mirror:
                    targets_main = "targets_main"
                elif len(pos) == 0:
                    targets_main = "bare"
                elif len(pos) == 1:
                    targets_main = "remote_only"
                else:
                    for refspec in pos[1:]:
                        stripped = refspec.lstrip("+")
                        if stripped == ":":
                            targets_main = "targets_main"
                            break
                        if ":" in refspec:
                            dest = refspec.rsplit(":", 1)[1].lstrip("+")
                            dest_norm = re.sub(r"^(?:refs/)?heads/", "", dest)
                            if dest_norm in ("main", "master") or (
                                any(ch in dest for ch in "*?[")
                                and any(
                                    fnmatch.fnmatchcase(cand, dest)
                                    for cand in ("main", "master", "heads/main", "heads/master", "refs/heads/main", "refs/heads/master")
                                )
                            ):
                                targets_main = "targets_main"
                                break
                        else:
                            ref_norm = re.sub(r"^(?:refs/)?heads/", "", stripped)
                            if (
                                ref_norm in ("main", "master")
                                or (is_protected_branch and ref_norm in ("HEAD", "@"))
                                or (
                                    any(ch in stripped for ch in "*?[")
                                    and any(
                                        fnmatch.fnmatchcase(cand, stripped)
                                        for cand in ("main", "master", "heads/main", "heads/master", "refs/heads/main", "refs/heads/master")
                                    )
                                )
                            ):
                                targets_main = "targets_main"
                                break

                if rem_res.returncode != 0 and (
                    targets_main == "targets_main"
                    or (targets_main in ("bare", "remote_only") and is_protected_branch)
                ):
                    return ("R", ({
                        "decision": "deny",
                        "reason": "Unable to verify git remotes on main/master (git remote failed or timed out).",
                    }), None)
                if remotes:
                    if targets_main == "targets_main":
                        return ("R", ({
                            "decision": "deny",
                            "reason": "Direct push to main/master is blocked. Pull requests are required for main/master.",
                        }), None)
                    if targets_main in ("bare", "remote_only") and is_protected_branch:
                        return ("R", ({
                            "decision": "deny",
                            "reason": "Direct push to main/master is blocked. Pull requests are required for main/master.",
                        }), None)
        elif git_subcmd == "merge" and is_protected_branch:
            ff_only = False
            merge_pos: list[str] = []
            if subcmd_idx >= 0:
                mi = subcmd_idx + 1
                mn = len(seg)
                saw_merge_dd = False
                merge_val_opts = (
                    "-m",
                    "-F",
                    "-s",
                    "-X",
                    "--message",
                    "--file",
                    "--strategy",
                    "--strategy-option",
                    "--into-name",
                    "--cleanup",
                )
                merge_eq_opts = (
                    "--message=",
                    "--file=",
                    "--strategy=",
                    "--strategy-option=",
                    "--into-name=",
                    "--cleanup=",
                    "--gpg-sign=",
                )
                while mi < mn:
                    mtok = seg[mi]
                    if not saw_merge_dd and mtok == "--":
                        saw_merge_dd = True
                        mi += 1
                        continue
                    if not saw_merge_dd and mtok.startswith("-"):
                        if mtok == "--ff-only":
                            ff_only = True
                        elif mtok in ("--no-ff", "--ff"):
                            ff_only = False
                        elif mtok in merge_val_opts:
                            mi += 2
                            continue
                        elif mtok.startswith(merge_eq_opts) or mtok == "--gpg-sign":
                            mi += 1
                            continue
                        elif not mtok.startswith("--") and len(mtok) > 1:
                            consumed = False
                            for pos_ch, ch in enumerate(mtok[1:]):
                                if ch in ("m", "F", "s", "X"):
                                    mi += 2 if pos_ch == len(mtok[1:]) - 1 else 1
                                    consumed = True
                                    break
                            if consumed:
                                continue
                        mi += 1
                        continue
                    merge_pos.append(mtok)
                    mi += 1
            if rem_res.returncode != 0:
                return ("R", ({
                    "decision": "deny",
                    "reason": "Unable to verify git remotes on main/master (git remote failed or timed out).",
                }), None)
            if not (ff_only and remotes):
                if remotes:
                    return ("R", ({
                        "decision": "deny",
                        "reason": "Direct git merge into main/master is blocked when a remote is configured. Pull requests are required.",
                    }), None)
                target_branch = merge_pos[0] if merge_pos else ""
                if target_branch:
                    mb_res = _run_git(seg_ws, ["merge-base", "HEAD", target_branch])
                    merge_base = mb_res.stdout.strip() if mb_res.returncode == 0 else "HEAD"
                    diff_res = _run_git(seg_ws, ["diff", "--name-only", "--diff-filter=ACMR", f"{merge_base}..{target_branch}"])
                    all_res = _run_git(seg_ws, ["diff", "--name-only", f"{merge_base}..{target_branch}"])
                    if diff_res.returncode != 0 or all_res.returncode != 0:
                        return ("R", ({
                            "decision": "deny",
                            "reason": "Merge blocked: unable to inspect branch diff (git diff failed or timed out).",
                        }), None)
                    diff_files = [l for l in diff_res.stdout.splitlines() if l.strip()]
                    all_merge_diff = [l for l in all_res.stdout.splitlines() if l.strip()]

                    wt_for_branch: Optional[Path] = None
                    for wt_info in list_linked_worktrees(seg_ws):
                        if wt_info.get("branch") == target_branch:
                            wt_for_branch = Path(wt_info["path"])
                            break

                    target_slug = slugify_branch(target_branch)
                    wt_state_dir = wt_for_branch / ".harness" / "state" / target_slug if wt_for_branch is not None else None
                    seg_state_dir = seg_ws / ".harness" / "state" / target_slug

                    track_state_dir = (
                        wt_state_dir
                        if (wt_state_dir is not None and (wt_state_dir / "track.json").is_file())
                        else seg_state_dir
                    )
                    branch_track = get_branch_track(seg_ws, state_dir=track_state_dir, target_ref=target_branch)

                    if branch_track != "quick_fix" and walkthrough_enabled(seg_ws):
                        walkthrough_found = False
                        has_any_wt = False
                        wt_err = ""
                        for f in diff_files:
                            if f.startswith("docs/walkthroughs/") and f.endswith(".md"):
                                has_any_wt = True
                                show_res = _run_git(seg_ws, ["show", f"{target_branch}:{f}"])
                                wt_content = show_res.stdout if show_res.returncode == 0 else ""
                                ok, err = validate_walkthrough(wt_content, all_merge_diff)
                                if ok:
                                    walkthrough_found = True
                                    break
                                wt_err = err
                        if not walkthrough_found:
                            check_ws = wt_for_branch or seg_ws
                            search_roots = (
                                [wt_for_branch, seg_ws]
                                if (wt_for_branch is not None and wt_for_branch != seg_ws)
                                else [seg_ws]
                            )
                            local_ok, local_has_any, local_err = _find_valid_gitignored_walkthrough(
                                check_ws, search_roots, all_merge_diff
                            )
                            if local_ok:
                                walkthrough_found = True
                            elif local_has_any:
                                has_any_wt = True
                                if local_err:
                                    wt_err = local_err

                        if not walkthrough_found:
                            if not has_any_wt:
                                return ("R", ({
                                    "decision": "deny",
                                    "reason": "Local merge into main requires a walkthrough in docs/walkthroughs/*.md covering every changed file.",
                                }), None)
                            return ("R", ({"decision": "deny", "reason": f"Local merge into main blocked: {wt_err}"}), None)

                    for f in diff_files:
                        if f in ("docs/canon/glossary.md", "docs/parking-lot.md"):
                            continue
                        if f == "README.md" or (f.startswith("docs/") and f.endswith(".md")):
                            show_doc = _run_git(seg_ws, ["show", f"{target_branch}:{f}"])
                            doc_content = show_doc.stdout if show_doc.returncode == 0 else ""
                            if not has_glossary_section(doc_content):
                                return ("R", ({
                                    "decision": "deny",
                                    "reason": f"Local merge documentation file '{f}' is missing a valid Technical Glossary section",
                                }), None)

                    if branch_track != "quick_fix":
                        target_tree_sha = compute_code_tree_sha(seg_ws, target_branch)
                        if target_tree_sha == "UNBORN":
                            return ("R", ({
                                "decision": "deny",
                                "reason": f"Local merge stamps cannot verify UNBORN tree SHA for '{target_branch}'.",
                            }), None)

                        pr_review_path = (
                            wt_state_dir / "pr-review-pass.json"
                            if (wt_state_dir is not None and (wt_state_dir / "pr-review-pass.json").is_file())
                            else seg_state_dir / "pr-review-pass.json"
                        )
                        pr_ok, pr_err, pr_data = _validate_pr_review_stamp_data(
                            pr_review_path,
                            target_tree_sha,
                            f"Local merge into main blocked (state .harness/state/{target_slug})",
                        )
                        if not pr_ok:
                            return ("R", ({"decision": "deny", "reason": pr_err}), None)

                        scope_err = _check_allowed_files_scope(
                            all_merge_diff,
                            pr_data,
                            "Local merge blocked",
                        )
                        if scope_err is not None:
                            return ("R", (scope_err), None)

                        need_ui, seg_ui_info, _ = requires_ui_stamp(wt_for_branch or seg_ws, diff_files=diff_files)
                        ui_path = (
                            wt_state_dir / "ui-pass.json"
                            if (wt_state_dir is not None and (wt_state_dir / "ui-pass.json").is_file())
                            else seg_state_dir / "ui-pass.json"
                        )
                        if need_ui or ui_path.is_file():
                            if wt_for_branch is not None:
                                req_web = [f for f in seg_ui_info["webFiles"] if (wt_for_branch / f).is_file()]
                            else:
                                req_web = [
                                    f
                                    for f in seg_ui_info["webFiles"]
                                    if _run_git(seg_ws, ["cat-file", "-e", f"{target_branch}:{f}"]).returncode == 0
                                ]
                            ui_ok, ui_err = _validate_ui_stamp_data(
                                ui_path,
                                target_tree_sha,
                                req_web,
                                f"Local merge blocked (state .harness/state/{target_slug})",
                            )
                            if not ui_ok:
                                return ("R", ({"decision": "deny", "reason": ui_err}), None)

                        mut_path = (
                            wt_state_dir / "mutation.json"
                            if (wt_state_dir is not None and (wt_state_dir / "mutation.json").is_file())
                            else seg_state_dir / "mutation.json"
                        )
                        mut_ok, mut_err = _validate_mutation_stamp_data(
                            mut_path,
                            target_tree_sha,
                            f"Local merge blocked (state .harness/state/{target_slug})",
                        )
                        if not mut_ok:
                            return ("R", ({"decision": "deny", "reason": mut_err}), None)
    return (None, None, {})


def _evaluate_pre_command_step3(base_common_dir, get_ws_ctx, seg, seg_cwd, workspace, ws_resolve_memo):
    # Gate 3: Package install verification
    pkgs = extract_install_packages(seg)
    if pkgs:
        pkg_target_dir = _extract_pkg_target_dir(seg, seg_cwd)
        seg_ws = _resolve_segment_workspace(workspace, base_common_dir, pkg_target_dir, ws_resolve_memo)
        ctx = get_ws_ctx(seg_ws)
        if not ctx["ignored"]:
            verified_data = read_json_file(ctx["stateDir"] / "context7-verified.json") or {}
            verified_pkgs = verified_data.get("packages") if isinstance(verified_data.get("packages"), dict) else {}
            unverified: list[str] = []
            for pkg in pkgs:
                if verified_pkgs.get(pkg) is not None:
                    continue
                if _check_pkg_in_specs_with_index(seg_ws, pkg, spec_index=ctx["specIndex"]):
                    continue
                unverified.append(pkg)
            if unverified:
                return ("R", ({
                    "decision": "deny",
                    "reason": (
                        f"Package install blocked: unverified package(s): {' '.join(unverified)}. "
                        "Verify versions using dependency-versions / context7 before installing. "
                        f"Run: \"{PLUGIN_ROOT}/scripts/stamp-gate.sh\" context7 --package <pkg> --version <ver> --source <locked|greenfield-latest>"
                    ),
                }), None)
    return (None, None, {})
