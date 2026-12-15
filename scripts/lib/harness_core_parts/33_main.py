# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def main(argv: Optional[list[str]] = None) -> int:
    """CLI entrypoint shared by fallback hook scripts and utilities."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Alps CC Harness shared deterministic core CLI.",
        allow_abbrev=False,
    )
    sub = parser.add_subparsers(
        dest="subcommand",
        required=True,
        parser_class=functools.partial(argparse.ArgumentParser, allow_abbrev=False),
    )

    p_seg = sub.add_parser("parse-segments")
    p_seg.add_argument("--cmd", default="")

    p_wt = sub.add_parser("validate-walkthrough")
    p_wt.add_argument("--wt-file", default="")
    p_wt.add_argument("--diff-file", default="")

    for hook_sub in (
        "eval-pre-command",
        "eval-pre-edit",
        "eval-post-command",
        "eval-session-start",
        "eval-pre-subagent",
        "eval-stop-gate",
    ):
        ph = sub.add_parser(hook_sub)
        ph.add_argument("--workspace", default="")

    p_disp = sub.add_parser("dispatch-register")
    p_disp.add_argument("--workspace", default=".")
    p_disp.add_argument("--role", required=True)
    p_disp.add_argument("--type", required=True, dest="type_name")
    p_disp.add_argument("--tier", required=True)
    p_disp.add_argument("--model", required=True)
    p_disp.add_argument("--effort", required=True)
    p_disp.add_argument("--session-id", default="")
    p_disp.add_argument("--routing-profile", default=DEFAULT_ROUTING_PROFILE)

    p_rp = sub.add_parser("routing-profile")
    p_rp.add_argument("--workspace", default=".")

    p_c7 = sub.add_parser("context7-register")
    p_c7.add_argument("--workspace", default=".")
    p_c7.add_argument("--package", required=True)
    p_c7.add_argument("--version", required=True)
    p_c7.add_argument("--source", required=True)

    p_ui = sub.add_parser("ui-stamp")
    p_ui.add_argument("--workspace", default=".")
    p_ui.add_argument("--verdict", required=True)
    p_ui.add_argument("--p0", type=int, default=0)
    p_ui.add_argument("--p1", type=int, default=0)
    p_ui.add_argument("--target", action="append", default=[])

    p_mut = sub.add_parser("mutation-gate")
    p_mut.add_argument("--workspace", default=".")
    p_mut.add_argument("--auto-stamp", action="store_true")
    p_mut.add_argument("--threshold", default="70")
    p_mut.add_argument("--llm-report", default="")
    p_mut.add_argument("--reset-rounds", action="store_true")
    p_mut.add_argument("--dry-run", action="store_true")
    p_mut.add_argument("--full", action="store_true")
    p_mut.add_argument("--incremental", action="store_true")

    p_less = sub.add_parser("lessons-suggest")
    p_less.add_argument("--workspace", default=".")

    p_retro = sub.add_parser("retro")
    p_retro.add_argument("--workspace", default=".")
    p_retro.add_argument("--last", type=int, default=0)
    p_retro.add_argument("--out", default="")

    p_tdd = sub.add_parser("tdd-stamp")
    p_tdd.add_argument("--workspace", default=".")
    p_tdd.add_argument("--verdict", required=True)
    p_tdd.add_argument("--critical-gaps", type=int, default=0)
    p_tdd.add_argument("--important-gaps", type=int, default=0)
    p_tdd.add_argument("--provider", required=True, choices=sorted(VALID_TDD_PROVIDERS))
    p_tdd.add_argument("--model", required=True)
    p_tdd.add_argument("--effort", default="")
    p_tdd.add_argument("--file", action="append", default=[])

    p_rev = sub.add_parser("external-review")
    p_rev.add_argument("--workspace", default=".")
    p_rev.add_argument("--kind", required=True)
    p_rev.add_argument("--provider", default="", choices=("", "agy", "openrouter"))
    p_rev.add_argument("--model", default="")
    p_rev.add_argument("--effort", default="")
    p_rev.add_argument("--target", action="append", default=[])
    p_rev.add_argument("--plan", default="")
    p_rev.add_argument("--allow-file", action="append", default=[], dest="allow_files")
    p_rev.add_argument("--reset-rounds", action="store_true")
    p_rev.add_argument("--auto-stamp", action="store_true")

    p_track = sub.add_parser("track-register")
    p_track.add_argument("--workspace", default=".")
    p_track.add_argument("--class", required=True, dest="track_class")
    p_track.add_argument("--confidence", default=None)

    p_pr_rev = sub.add_parser("pr-review-stamp")
    p_pr_rev.add_argument("--workspace", default=".")
    p_pr_rev.add_argument("--verdict", required=True)
    p_pr_rev.add_argument("--critical", type=int, required=True)
    p_pr_rev.add_argument("--important", type=int, required=True)
    p_pr_rev.add_argument("--provider", required=True, choices=sorted(VALID_PR_REVIEW_PROVIDERS))
    p_pr_rev.add_argument("--model", required=True)
    p_pr_rev.add_argument("--effort", default="")
    p_pr_rev.add_argument("--plan", default="")
    p_pr_rev.add_argument("--allow-file", action="append", default=[], dest="allow_files")
    p_pr_rev.add_argument("--round", type=int, default=1, dest="round_num")
    p_pr_rev.add_argument("--circuit-breaker-override", action="store_true")
    p_pr_rev.add_argument("--reason", default="", dest="override_reason")

    p_pr_reset = sub.add_parser("pr-review-reset")
    p_pr_reset.add_argument("--workspace", default=".")

    p_vpr = sub.add_parser("verify-pr-stamps")
    p_vpr.add_argument("--workspace", default=".")

    p_sec_sha = sub.add_parser("security-tree-sha")
    p_sec_sha.add_argument("--workspace", default=".")

    p_sec_stamp = sub.add_parser("security-stamp")
    p_sec_stamp.add_argument("--workspace", default=".")
    p_sec_stamp.add_argument("--verdict", required=True)
    p_sec_stamp.add_argument("--critical", type=int, required=True)
    p_sec_stamp.add_argument("--important", type=int, required=True)
    p_sec_stamp.add_argument("--audited-head", default="")

    p_sec_scope = sub.add_parser("security-scope")
    p_sec_scope.add_argument("--workspace", default=".")

    p_clear_pr = sub.add_parser("clear-pr-audit")
    p_clear_pr.add_argument("--workspace", default=".")

    p_doc = sub.add_parser("doctor")
    p_doc.add_argument("--workspace", default=".")
    p_doc.add_argument("--json", action="store_true")
    p_doc.add_argument("--fix", action="store_true")
    p_doc.add_argument("--dry-run", action="store_true")
    p_doc.add_argument("--yes", "-y", action="store_true")
    p_doc.add_argument("--only", default="")

    p_deps = sub.add_parser("setup-deps")
    p_deps.add_argument("--workspace", default=".")
    p_deps.add_argument("--json", action="store_true")
    p_deps.add_argument("--dry-run", action="store_true")
    p_deps.add_argument("--yes", "-y", action="store_true")
    p_deps.add_argument("--only", default="plugins")

    p_ios = sub.add_parser("parse-ios-crash")
    p_ios.add_argument("--diag-dir", required=True)
    p_ios.add_argument("--bundle-id", default="")

    args = parser.parse_args(argv)

    if args.subcommand == "parse-segments":
        cmd_str = args.cmd if args.cmd else ("" if sys.stdin.isatty() else sys.stdin.read())
        print(json.dumps(parse_command_segments(cmd_str)))
        return 0

    if args.subcommand == "validate-walkthrough":
        wt_text = Path(args.wt_file).read_text(encoding="utf-8", errors="ignore") if args.wt_file else os.environ.get("WT_TEXT", "")
        diff_raw = Path(args.diff_file).read_text(encoding="utf-8", errors="ignore") if args.diff_file else os.environ.get("DIFF_FILES_RAW", "")
        ok, err = validate_walkthrough(wt_text, diff_raw.splitlines())
        if not ok:
            print(err)
            return 1
        return 0

    hook_evaluators = {
        "eval-pre-edit": ("PreToolUse", evaluate_pre_edit),
        "eval-pre-command": ("PreToolUse", evaluate_pre_command),
        "eval-post-command": ("PostToolUse", evaluate_post_command),
        "eval-session-start": ("SessionStart", build_session_start_payload),
        "eval-pre-subagent": ("PreToolUse", evaluate_pre_subagent),
        "eval-stop-gate": ("Stop", evaluate_stop_gate),
    }
    if args.subcommand in hook_evaluators:
        event, evaluator = hook_evaluators[args.subcommand]
        payload = _read_stdin_json()
        ws = _resolve_workspace_arg(args.workspace or None, payload)
        with harness_project_scope(harness_project_root(ws)):
            print(json.dumps(format_hook_output(event, evaluator(ws, payload)), ensure_ascii=False))
        return 0

    if args.subcommand == "dispatch-register":
        dispatch_register(
            Path(args.workspace),
            role=args.role,
            type_name=args.type_name,
            tier=args.tier,
            model=args.model,
            effort=args.effort,
            session_id=args.session_id,
            routing_profile=args.routing_profile,
        )
        append_metric(
            harness_project_root(Path(args.workspace)),
            {
                "kind": "dispatch",
                "tier": args.tier,
                "type": args.type_name,
                "model": args.model,
                "effort": args.effort,
                "routingProfile": args.routing_profile,
            },
        )
        return 0

    if args.subcommand == "routing-profile":
        profile, source, error = read_routing_profile(Path(args.workspace))
        print(json.dumps({"profile": profile, "source": source, "error": error}, ensure_ascii=False))
        return 0

    if args.subcommand == "context7-register":
        context7_register(
            Path(args.workspace),
            pkg=args.package,
            ver=args.version,
            src=args.source,
        )
        return 0

    if args.subcommand == "ui-stamp":
        ok, err, rc = ui_stamp_register(
            Path(args.workspace),
            verdict=args.verdict,
            p0=args.p0,
            p1=args.p1,
            explicit_targets=args.target or None,
        )
        if not ok:
            print(err, file=sys.stderr)
            return rc
        return 0

    if args.subcommand == "mutation-gate":
        rc, out_text, err_text = mutation_gate_run(
            Path(args.workspace),
            auto_stamp=args.auto_stamp,
            threshold=args.threshold,
            llm_report=args.llm_report,
            reset_rounds=args.reset_rounds,
            dry_run=args.dry_run,
            full=args.full,
            incremental=args.incremental,
        )
        if out_text:
            print(out_text)
        if err_text:
            print(err_text, file=sys.stderr)
        return rc

    if args.subcommand == "lessons-suggest":
        for line in lessons_suggest(Path(args.workspace)):
            print(line)
        return 0

    if args.subcommand == "retro":
        ws = Path(args.workspace)
        if args.last < 0:
            print("Error: retro --last must be >= 0", file=sys.stderr)
            return 1
        out_path, path_err = validate_retro_out_path(ws, args.out or "")
        if path_err or out_path is None:
            print(path_err, file=sys.stderr)
            return 1
        report = retro_report(ws, args.last)
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(report, encoding="utf-8")
        except OSError as exc:
            print(f"Error: cannot write retro report: {exc}", file=sys.stderr)
            return 1
        print(report, end="")
        print(f"Retro report written to {out_path}", file=sys.stderr)
        return 0

    if args.subcommand == "tdd-stamp":
        ok, err, rc = tdd_stamp_register(
            Path(args.workspace),
            verdict=args.verdict,
            critical_gaps=args.critical_gaps,
            important_gaps=args.important_gaps,
            provider=args.provider,
            model=args.model,
            effort=args.effort,
            explicit_files=args.file or None,
        )
        if not ok:
            print(err, file=sys.stderr)
            return rc
        return 0

    if args.subcommand == "external-review":
        res, rc = run_external_review(
            Path(args.workspace),
            kind=args.kind,
            provider=args.provider,
            model=args.model,
            effort=args.effort,
            targets=args.target or None,
            auto_stamp=args.auto_stamp,
            plan=args.plan,
            allowed_files=args.allow_files or None,
            reset_rounds=args.reset_rounds,
        )
        print(json.dumps(res, ensure_ascii=False))
        return rc

    if args.subcommand == "track-register":
        conf_val: Optional[float] = None
        if args.confidence is not None and str(args.confidence).strip() != "":
            try:
                conf_val = float(str(args.confidence).strip())
            except ValueError:
                print(
                    f"Error: track --confidence must be a finite number in [0.0, 1.0] (got '{args.confidence}')",
                    file=sys.stderr,
                )
                return 1
        ok, err, rc = track_register(
            Path(args.workspace),
            track_class=args.track_class,
            confidence=conf_val,
        )
        if not ok:
            print(err, file=sys.stderr)
            return rc
        return 0

    if args.subcommand == "pr-review-stamp":
        ok, err, rc = pr_review_stamp_register(
            Path(args.workspace),
            verdict=args.verdict,
            critical=args.critical,
            important=args.important,
            provider=args.provider,
            model=args.model,
            effort=args.effort,
            plan=args.plan,
            allowed_files=args.allow_files or None,
            round_num=args.round_num,
            circuit_breaker_override=args.circuit_breaker_override,
            override_reason=args.override_reason,
        )
        if not ok:
            print(err, file=sys.stderr)
            return rc
        return 0

    if args.subcommand == "pr-review-reset":
        reset_res = reset_pre_pr_rounds(Path(args.workspace))
        print(json.dumps(reset_res, ensure_ascii=False))
        return 0

    if args.subcommand == "verify-pr-stamps":
        ok, err = verify_pr_stamps(Path(args.workspace))
        if not ok:
            print(err, file=sys.stderr)
            return 1
        if err:
            print(err)  # informational notes (e.g. "test-only change, stamp still valid")
        return 0

    if args.subcommand == "security-tree-sha":
        print(compute_security_tree_sha(Path(args.workspace)))
        return 0

    if args.subcommand == "security-stamp":
        ok, err, rc = security_stamp_register(
            Path(args.workspace),
            verdict=args.verdict,
            critical=args.critical,
            important=args.important,
            audited_head=args.audited_head,
        )
        if not ok:
            print(err, file=sys.stderr)
            return rc
        return 0

    if args.subcommand == "security-scope":
        scope_res = compute_security_audit_scope(Path(args.workspace))
        print(json.dumps(scope_res, ensure_ascii=False))
        return 1 if scope_res.get("diffError") else 0

    if args.subcommand == "clear-pr-audit":
        clear_pr_audit(Path(args.workspace))
        return 0

    if args.subcommand in ("doctor", "setup-deps"):
        ws = Path(args.workspace)
        cfg_dir = Path(os.environ.get("HARNESS_CONFIG_DIR") or (Path.home() / ".claude"))
        is_fix_mode = (args.subcommand == "setup-deps") or bool(getattr(args, "fix", False)) or bool(args.dry_run)
        if not is_fix_mode:
            if args.only:
                print("Error: --only requires --fix or --dry-run", file=sys.stderr)
                return 2
            res = run_doctor_checks(ws, config_dir=cfg_dir)
            if args.json:
                print(json.dumps(res, indent=2))
            else:
                print(format_doctor_text(res, ws, cfg_dir))
            return 0 if res.get("healthy") else 1

        fix_res, rc = run_doctor_fix(
            ws,
            config_dir=cfg_dir,
            dry_run=bool(args.dry_run),
            assume_yes=bool(args.yes),
            only=args.only or None,
        )
        if args.json:
            print(json.dumps(fix_res, indent=2))
        else:
            out_text = format_doctor_fix_text(fix_res, ws, cfg_dir)
            if fix_res.get("error"):
                print(out_text, file=sys.stderr)
            else:
                print(out_text)
        return rc

    if args.subcommand == "parse-ios-crash":
        res = parse_ios_crash_report(Path(args.diag_dir), bundle_id=args.bundle_id, allow_unmatched_fallback=True)
        for line in res.get("lines", []):
            print(line)
        return 0

    return 1
