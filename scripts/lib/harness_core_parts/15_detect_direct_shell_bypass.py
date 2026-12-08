# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _detect_direct_shell_bypass(
    raw_seg: str,
    tokens: list[str],
    delim: str = "",
    prev_delim: str = "",
    in_piped_group: bool = False,
    cwds: Optional[list[Path]] = None,
    written_targets: Optional[set[str]] = None,
    inherited_stdin_redir: bool = False,
    *,
    pre_raw_words: Optional[list[_RawWord]] = None,
    pre_rem_words: Optional[list[_RawWord]] = None,
    pre_wrapper_err: Optional[str] = None,
    pre_cmd_info: Optional[_CmdInfo] = None,
    has_pre_wrappers: bool = False,
) -> Optional[str]:
    """Detect direct shell, git config/alias, xargs, and GitHub API write bypass vectors."""
    if has_pre_wrappers:
        raw_words = pre_raw_words if pre_raw_words is not None else []
        rem_words = pre_rem_words if pre_rem_words is not None else raw_words
        env_err = pre_wrapper_err
        cmd_info = pre_cmd_info
    else:
        raw_words = _scan_words_with_expansion(_strip_unquoted_redirections(raw_seg))
        rem_words, env_err, cmd_info, _, _, _ = _parse_segment_wrappers(raw_words)

    if env_err:
        return env_err

    if cmd_info is not None:
        cmd_word, was_quoted, has_exp, has_ansi_c, has_glob = cmd_info
        if has_ansi_c:
            return f"Blocked ANSI-C $'...' quoting in command position: '{cmd_word}'."
        if has_glob:
            return f"Blocked glob or brace expansion in command position: '{cmd_word}'."
        if has_exp or not was_quoted:
            if (cmd_word == "$" and delim == "(") or re.search(r"\$[A-Za-z_0-9@*?#!\-{(`]|`", cmd_word):
                return f"Blocked dynamic variable or command substitution in command position: '{cmd_word}'."

    if delim == "(" and raw_seg.rstrip().endswith(("<", ">")):
        return "Blocked process substitution in command position."

    if not tokens:
        return None
    cmd_base = os.path.basename(tokens[0])
    in_piped_stdin = in_piped_group or (prev_delim in ("|", "|&"))

    if cmd_base in _GUARDED_BRACE_CMDS:
        for rw_tok, _, _, _, _, rw_glob in raw_words:
            if rw_glob and "{" in rw_tok and "}" in rw_tok and ("," in rw_tok or ".." in rw_tok):
                return f"Blocked unexpanded brace expansion in guarded '{cmd_base}' arguments."

    if tokens[0].startswith(("<(", ">(")):
        return "Blocked process substitution in command position."

    err = _check_shell_wrapper_and_stdin_bypass(cmd_base, tokens, raw_seg, delim, in_piped_stdin, inherited_stdin_redir)
    if err:
        return err

    if cmd_base == "git":
        return _check_git_bypass(tokens)
    if cmd_base == "gh":
        return _check_gh_api_bypass(tokens, rem_words)
    if cmd_base in ("curl", "wget"):
        return _check_http_client_bypass(cmd_base, raw_seg, tokens, in_piped_stdin, cwds, written_targets)
    return None


def _has_unclosed_shell_quotes(raw_seg: str) -> bool:
    """Return True if ``raw_seg`` has unterminated quotes, ANSI-C strings, nested expansions, or trailing backslash."""
    in_single = False
    in_double = False
    in_ansi_c = False
    escape = False
    i = 0
    n = len(raw_seg)
    while i < n:
        c = raw_seg[i]
        if escape:
            escape = False
            i += 1
            continue
        if in_ansi_c:
            if c == "\\":
                if i + 1 < n:
                    i += 2
                    continue
                return True
            if c == "'":
                in_ansi_c = False
            i += 1
            continue
        if c == "\\" and not in_single:
            escape = True
            i += 1
            continue
        if not in_single and not in_double and c == "$" and i + 1 < n and raw_seg[i + 1] == "'":
            in_ansi_c = True
            i += 2
            continue
        if not in_single and not in_double and c == "$" and i + 1 < n and raw_seg[i + 1] == '"':
            in_double = True
            i += 2
            continue
        if c == "'" and not in_double:
            in_single = not in_single
        elif c == '"' and not in_single:
            in_double = not in_double
        elif not in_single:
            if c == "$" and i + 1 < n and raw_seg[i + 1] == "(":
                end_pos, ok = _skip_cmd_sub_span(raw_seg, i)
                if not ok:
                    return True
                i = end_pos
                continue
            if c == "$" and i + 1 < n and raw_seg[i + 1] == "{":
                end_pos, ok = _skip_param_exp_span(raw_seg, i, in_double)
                if not ok:
                    return True
                i = end_pos
                continue
            if c == "`":
                end_pos, ok = _skip_backtick_span(raw_seg, i)
                if not ok:
                    return True
                i = end_pos
                continue
        i += 1
    return in_single or in_double or in_ansi_c or escape


def _expand_shell_c_segments(
    cmd_line: str,
    initial_cwd: Path,
    depth: int = 0,
    from_cond_shell: bool = False,
    inherited_stdin_redir: bool = False,
    parent_shell: str = "",
    written_targets: Optional[set[str]] = None,
) -> tuple[list[tuple[list[str], list[Path], str, bool, bool]], Optional[str]]:
    """Recursively expand ``bash/sh/zsh/dash -c`` and command substitutions up to ``MAX_SHELL_RECURSION_DEPTH``."""
    if depth > MAX_SHELL_RECURSION_DEPTH:
        return ([], f"Blocked nested shell execution exceeding max recursion depth ({MAX_SHELL_RECURSION_DEPTH}).")

    raw_segments, unquoted_heredocs, unterminated_heredoc = _tokenize_raw_segments_with_heredocs(cmd_line)
    if unterminated_heredoc:
        return ([], "Blocked unterminated heredoc or malformed shell expansion.")

    expanded: list[tuple[list[str], list[Path], str, bool, bool]] = []
    detailed = _iter_command_segments_with_possible_cwds_detailed(
        cmd_line, initial_cwd, pre_tokenized=(raw_segments, unquoted_heredocs)
    )
    prev_delim = ""
    wt_set = written_targets if written_targets is not None else set()
    exec_stdin_redir = inherited_stdin_redir
    saw_sq_cmd_sub = False
    saw_arith_ctx = False
    for seg, cwds, delim, raw_seg, in_cond_block, in_piped_group, seg_heredocs, raw_words, wrapper_err, cmd_info, seg_git_dirs, rem_words in detailed:
        if not seg and _has_unquoted_heredoc(raw_seg):
            if any(w[0] == "exec" and not w[1] for w in raw_words):
                exec_stdin_redir = True
        if (
            re.search(r"'[^']*(?:\$\(|`)", raw_seg)
            or re.search(r'"(?:[^"\\]|\\.)*\\(?:\$\(|`)', raw_seg)
            or re.search(r"(?:^|[^\\])\\\$[\\'\"`]*\(|(?:^|[^\\])\\`", raw_seg)
            or any((not w[3] or w[4]) and ("$(" in w[0] or "`" in w[0]) for w in raw_words)
        ):
            saw_sq_cmd_sub = True
        if (
            "$((" in raw_seg
            or _ARITH_PREFIX_STRIP_RE.sub("", _strip_unquoted_redirections(raw_seg).lstrip()).startswith("((")
            or re.search(r"(?:^|[\s;|&({!])(?:for|if|elif|while|until|then|else|do|time|coproc|function)\b[^\n;]*\(\(", raw_seg)
            or re.search(r"\[\[[^\]]+\s-(?:eq|ne|lt|le|gt|ge)\s", raw_seg)
            or re.search(r"\$\{[A-Za-z_][A-Za-z_0-9]*\[[^\]]+\]", raw_seg)
            or re.search(r"\$\{(?:[A-Za-z_][A-Za-z_0-9]*|[@*]|[0-9]+):(?![-=+?])[^}]+\}", raw_seg)
            or any("$((" in hb for hb in seg_heredocs)
            or (seg and seg[0] == "let")
            or (seg and seg[0] in ("declare", "typeset", "local", "readonly") and any(t.startswith("-") and not t.startswith("--") and "i" in t[1:] for t in seg[1:]))
        ):
            saw_arith_ctx = True
        if saw_sq_cmd_sub and saw_arith_ctx:
            return ([], "Blocked arithmetic evaluation combined with command-substitution string (variable indirection risk).")

        bypass_reason = _detect_direct_shell_bypass(
            raw_seg,
            seg,
            delim=delim,
            prev_delim=prev_delim,
            in_piped_group=in_piped_group,
            cwds=cwds,
            written_targets=wt_set,
            inherited_stdin_redir=exec_stdin_redir,
            pre_raw_words=raw_words,
            pre_rem_words=rem_words,
            pre_wrapper_err=wrapper_err,
            pre_cmd_info=cmd_info,
            has_pre_wrappers=True,
        )
        if bypass_reason:
            return ([], bypass_reason)
        wt_set.update(_extract_output_redirect_targets(raw_seg, cwds))
        if seg:
            seg_exe = os.path.basename(seg[0])
            if seg_exe in ("tee", "cp", "mv", "dd", "install", "python", "python3") or (
                seg_exe in ("sed", "perl") and any(t == "-i" or t.startswith("-i") for t in seg[1:])
            ):
                wt_set.add("*")

        if parent_shell in ("sh", "dash", "ash"):
            core_sh = _strip_unquoted_redirections(raw_seg).strip()
            core_sh = _ARITH_PREFIX_STRIP_RE.sub("", core_sh).strip()
            if core_sh.startswith("((") and core_sh.endswith("))"):
                for seg_cwd in cwds:
                    sub_segs, sub_deny = _expand_shell_c_segments(
                        core_sh[2:-2],
                        seg_cwd,
                        depth + 1,
                        from_cond_shell=True,
                        parent_shell=parent_shell,
                        written_targets=wt_set,
                    )
                    if sub_deny:
                        return ([], sub_deny)
                    expanded.extend(sub_segs)

        subs, malformed_sub = _extract_cmd_substitutions(raw_seg)
        if malformed_sub:
            return ([], "Blocked malformed or unterminated command substitution.")
        if _has_unclosed_shell_quotes(raw_seg):
            return ([], "Blocked malformed or unterminated shell quote command.")
        for sub_cmd in subs:
            for seg_cwd in cwds:
                sub_segs, sub_deny = _expand_shell_c_segments(
                    sub_cmd,
                    seg_cwd,
                    depth + 1,
                    from_cond_shell=True,
                    parent_shell=parent_shell,
                    written_targets=wt_set,
                )
                if sub_deny:
                    return ([], sub_deny)
                expanded.extend(sub_segs)

        for hbody in seg_heredocs:
            h_subs, h_bad = _extract_cmd_substitutions(hbody, heredoc_mode=True)
            if h_bad:
                return ([], "Blocked malformed or unterminated command substitution in heredoc.")
            for h_cmd in h_subs:
                for seg_cwd in cwds:
                    sub_segs, sub_deny = _expand_shell_c_segments(
                        h_cmd,
                        seg_cwd,
                        depth + 1,
                        from_cond_shell=True,
                        parent_shell=parent_shell,
                        written_targets=wt_set,
                    )
                    if sub_deny:
                        return ([], sub_deny)
                    expanded.extend(sub_segs)

        payload = _extract_shell_c_payload(seg)
        if payload is not None:
            if not payload.strip():
                return ([], "Blocked empty or missing shell -c payload.")
            outer_cond = from_cond_shell or in_cond_block or (prev_delim in ("||", "|", "|&")) or (delim in ("||", "|", "|&", "&"))
            child_stdin_redir = exec_stdin_redir or _has_unquoted_heredoc(raw_seg) or in_piped_group or (prev_delim in ("|", "|&"))
            child_shell = os.path.basename(seg[0])
            for seg_cwd in cwds:
                sub_segs, sub_deny = _expand_shell_c_segments(
                    payload,
                    seg_cwd,
                    depth + 1,
                    from_cond_shell=outer_cond,
                    inherited_stdin_redir=child_stdin_redir,
                    parent_shell=child_shell,
                    written_targets=wt_set,
                )
                if sub_deny:
                    return ([], sub_deny)
                expanded.extend(sub_segs)
            prev_delim = delim
            continue

        out_seg = list(seg)
        if out_seg and os.path.basename(out_seg[0]) == "git":
            gd_val, gcd_val, gwt_val = seg_git_dirs
            injected: list[str] = []
            if gd_val is not None:
                injected.extend(["--git-dir", gd_val])
            if gcd_val is not None and gd_val is None:
                injected.extend(["--git-dir", gcd_val])
            if gwt_val is not None:
                injected.extend(["--work-tree", gwt_val])
            if injected:
                out_seg = [out_seg[0], *injected, *out_seg[1:]]
            gi = 1
            gn = len(out_seg)
            dyn_git_dir = False
            git_sub = ""
            while gi < gn:
                gtok = out_seg[gi]
                if gtok in ("--git-dir", "--work-tree"):
                    if gi + 1 < gn and "$" in out_seg[gi + 1]:
                        dyn_git_dir = True
                    gi += 2
                    continue
                if gtok.startswith(("--git-dir=", "--work-tree=")):
                    if "$" in gtok.split("=", 1)[1]:
                        dyn_git_dir = True
                    gi += 1
                    continue
                if gtok in ("-C", "-c", "--namespace", "--super-prefix", "--config-env", "--attr-source"):
                    gi += 2
                    continue
                if (gtok.startswith("-C") or gtok.startswith("-c")) and len(gtok) > 2:
                    gi += 1
                    continue
                if gtok.startswith(("--namespace=", "--super-prefix=", "--config-env=", "--attr-source=")):
                    gi += 1
                    continue
                if gtok.startswith("-"):
                    gi += 1
                    continue
                git_sub = gtok
                break
            if dyn_git_dir and git_sub in ("push", "merge", "config", "checkout", "switch", "symbolic-ref"):
                return ([], "Blocked git command with dynamic --git-dir/--work-tree/GIT_DIR override.")
        expanded.append((out_seg, cwds, delim, in_cond_block, from_cond_shell))
        prev_delim = delim

    return (expanded, None)
