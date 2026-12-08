# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _iter_command_segments_with_possible_cwds_detailed(
    cmd_line: str,
    initial_cwd: Path,
    pre_tokenized: Optional[tuple[list[tuple[str, str]], list[tuple[int, str]]]] = None,
) -> list[
    tuple[
        list[str],
        list[Path],
        str,
        str,
        bool,
        bool,
        list[str],
        list[_RawWord],
        Optional[str],
        Optional[_CmdInfo],
        _GitEnvDirs,
        list[_RawWord],
    ]
]:
    """Parse command segments once, returning tokens, cwds, control flags, heredocs, pre-scanned words, and wrapper metadata."""
    try:
        init_real = Path(os.path.realpath(str(initial_cwd)))
    except OSError:
        init_real = initial_cwd
    possible_states: list[tuple[Path, Path, tuple[Path, ...]]] = [(init_real, init_real, ())]
    pipeline_entry: list[tuple[Path, Path, tuple[Path, ...]]] = list(possible_states)
    pipeline_uncertain = False
    pipeline_changed_dir = False
    control_depth = 0
    case_stack: list[bool] = []
    piped_group_stack: list[bool] = []
    active_cdpath: list[str] = []
    cdpath_uncertain = False
    active_git_dir: Optional[str] = None
    active_git_common: Optional[str] = None
    active_work_tree: Optional[str] = None
    cwd_stack: list[
        tuple[
            list[tuple[Path, Path, tuple[Path, ...]]],
            list[tuple[Path, Path, tuple[Path, ...]]],
            bool,
            bool,
            int,
            list[bool],
        ]
    ] = []
    prev_delim = ""
    out: list[
        tuple[
            list[str],
            list[Path],
            str,
            str,
            bool,
            bool,
            list[str],
            list[_RawWord],
            Optional[str],
            Optional[_CmdInfo],
            _GitEnvDirs,
            list[_RawWord],
        ]
    ] = []

    def _dedup_states(
        states: list[tuple[Path, Path, tuple[Path, ...]]]
    ) -> list[tuple[Path, Path, tuple[Path, ...]]]:
        seen: set[tuple[str, str, tuple[str, ...]]] = set()
        res: list[tuple[Path, Path, tuple[Path, ...]]] = []
        for cw, pw, st in states:
            key = (str(cw), str(pw), tuple(str(p) for p in st))
            if key not in seen:
                seen.add(key)
                res.append((cw, pw, st))
        return res

    if pre_tokenized is not None:
        raw_segments, unquoted_heredocs = pre_tokenized
    else:
        raw_segments, unquoted_heredocs, _ = _tokenize_raw_segments_with_heredocs(cmd_line)
    heredocs_by_seg: dict[int, list[str]] = {}
    for h_seg_idx, h_body in unquoted_heredocs:
        heredocs_by_seg.setdefault(h_seg_idx, []).append(h_body)

    for seg_idx, (raw_seg, delim) in enumerate(raw_segments):
        seg_heredocs = heredocs_by_seg.get(seg_idx, [])
        is_cond = bool(_CONTROL_KEYWORD_RE.match(raw_seg))
        raw_words = _scan_words_with_expansion(_strip_unquoted_redirections(raw_seg))
        wi = 0
        while wi < len(raw_words):
            w, was_quoted = raw_words[wi][0], raw_words[wi][1]
            if was_quoted:
                break
            if w == "time":
                wi += 1
                while wi < len(raw_words) and raw_words[wi][0].startswith("-"):
                    ttok = raw_words[wi][0]
                    if ttok == "--":
                        wi += 1
                        break
                    if ttok in _TIME_LONG_VAL or _short_flag_needs_next_arg(ttok, _TIME_SHORT_VAL):
                        wi += 2
                    else:
                        wi += 1
                continue
            if w == "function" and wi + 1 < len(raw_words):
                wi += 2
                while wi < len(raw_words) and raw_words[wi][0] in ("(", ")", "()"):
                    wi += 1
                continue
            if w == "coproc":
                wi += 1
                if wi + 1 < len(raw_words) and raw_words[wi + 1][0] == "{":
                    wi += 1
                continue
            if w in ("if", "while", "until", "for", "select", "{"):
                control_depth += 1
                piped_group_stack.append(prev_delim in ("|", "|&"))
                wi += 1
            elif w == "case":
                control_depth += 1
                case_stack.append(True)
                piped_group_stack.append(prev_delim in ("|", "|&"))
                wi += 1
            elif w in ("fi", "done", "}"):
                control_depth = max(0, control_depth - 1)
                if piped_group_stack:
                    piped_group_stack.pop()
                wi += 1
            elif w == "esac":
                control_depth = max(0, control_depth - 1)
                if case_stack:
                    case_stack.pop()
                if piped_group_stack:
                    piped_group_stack.pop()
                wi += 1
            elif w in ("then", "do", "else", "elif", "!"):
                wi += 1
            else:
                break

        rem_words, wrapper_err, cmd_info, wrapper_chdirs, cd_wrapper_portable, seg_git_dirs = _parse_segment_wrappers(raw_words)
        cleaned = [] if wrapper_err else [w[0] for w in rem_words]
        dir_cmd = cleaned[0] if cleaned and cleaned[0] in ("cd", "pushd", "popd") else ""
        if prev_delim not in ("&&", "||"):
            pipeline_entry = list(possible_states)
            pipeline_uncertain = False
            pipeline_changed_dir = False

        in_cond_block = (control_depth > 0) or is_cond or (len(cwd_stack) > 0) or (delim == ")")
        in_piped_group = any(piped_group_stack)
        # Track CDPATH and GIT_DIR/GIT_WORK_TREE overrides from leading assignments or export/declare/readonly
        seg_cdpath: Optional[list[str]] = None
        for r_tok, _, r_lhs_q, r_has_exp, r_has_ansi, _ in raw_words:
            if not r_lhs_q and "=" in r_tok:
                r_key, r_val = r_tok.split("=", 1)
                r_base = r_key.rstrip("+")
                if r_base == "CDPATH":
                    if r_has_exp or r_has_ansi:
                        cdpath_uncertain = True
                    else:
                        parts = r_val.split(":")
                        active_cdpath = (active_cdpath + parts) if r_key.endswith("+") else parts
                        cdpath_uncertain = False
                        seg_cdpath = active_cdpath
                    continue
                if r_base in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"):
                    continue
            break
        if cleaned and cleaned[0] in ("export", "declare", "typeset", "readonly", "local"):
            for tok in cleaned[1:]:
                if "=" in tok:
                    k_raw, v_raw = tok.split("=", 1)
                    k_base = k_raw.strip().rstrip("+").split("[", 1)[0].strip()
                    if k_base == "CDPATH":
                        parts = v_raw.split(":")
                        active_cdpath = (active_cdpath + parts) if k_raw.strip().endswith("+") else parts
                        if "$" in tok:
                            cdpath_uncertain = True
                    elif k_base == "GIT_DIR":
                        active_git_dir = "$" if "$" in v_raw else v_raw
                    elif k_base == "GIT_COMMON_DIR":
                        active_git_common = "$" if "$" in v_raw else v_raw
                    elif k_base == "GIT_WORK_TREE":
                        active_work_tree = "$" if "$" in v_raw else v_raw
                elif not tok.startswith("-"):
                    k_bare = tok.split("[", 1)[0].strip()
                    if k_bare == "GIT_DIR" and active_git_dir is None:
                        active_git_dir = "$"
                    elif k_bare == "GIT_COMMON_DIR" and active_git_common is None:
                        active_git_common = "$"
                    elif k_bare == "GIT_WORK_TREE" and active_work_tree is None:
                        active_work_tree = "$"
        elif cleaned and cleaned[0] in ("printf", "read", "for", "select", "mapfile", "readarray"):
            taint_vars = [t.split("=", 1)[0].split("[", 1)[0].strip() for t in cleaned[1:] if not t.startswith("-")]
            for tv in taint_vars:
                if tv == "GIT_DIR":
                    active_git_dir = "$"
                elif tv == "GIT_COMMON_DIR":
                    active_git_common = "$"
                elif tv == "GIT_WORK_TREE":
                    active_work_tree = "$"

        eff_git_dirs: _GitEnvDirs = (
            seg_git_dirs[0] if seg_git_dirs[0] is not None else active_git_dir,
            seg_git_dirs[1] if seg_git_dirs[1] is not None else active_git_common,
            seg_git_dirs[2] if seg_git_dirs[2] is not None else active_work_tree,
        )
        # Bare assignment without command persists active_git_* across segments
        if not cleaned and not wrapper_err:
            if seg_git_dirs[0] is not None:
                active_git_dir = seg_git_dirs[0]
            if seg_git_dirs[1] is not None:
                active_git_common = seg_git_dirs[1]
            if seg_git_dirs[2] is not None:
                active_work_tree = seg_git_dirs[2]

        if wrapper_chdirs:
            seg_base_cwds: list[Path] = []
            for cw, _, _ in possible_states:
                cur_cw = cw
                for wdir in wrapper_chdirs:
                    cur_cw = _resolve_dir_arg(cur_cw, wdir, physical=True)
                seg_base_cwds.append(cur_cw)
            seg_cwds = _dedup_paths(seg_base_cwds)
        else:
            seg_cwds = _dedup_paths([cw for cw, _, _ in possible_states])

        if cleaned:
            out.append(
                (
                    cleaned,
                    seg_cwds,
                    delim,
                    raw_seg,
                    in_cond_block,
                    in_piped_group,
                    seg_heredocs,
                    raw_words,
                    wrapper_err,
                    cmd_info,
                    eff_git_dirs,
                    rem_words,
                )
            )
            if dir_cmd and cleaned[0] == dir_cmd and delim not in ("|", "|&", "&"):
                valid_next: list[tuple[Path, Path, tuple[Path, ...]]] = []
                all_guaranteed = cd_wrapper_portable
                has_stack_rot = dir_cmd in ("pushd", "popd") and any(re.match(r"^[+-]\d+$", t) for t in cleaned[1:])
                eff_cdpath = seg_cdpath if seg_cdpath is not None else active_cdpath
                for cw, pw, st in possible_states:
                    if dir_cmd == "cd":
                        nxt, new_prev, portable = _apply_cd_segment_checked(cleaned, cw, pw)
                        new_st = st
                        valid_next.append((nxt, new_prev, new_st))
                        cd_pos = [t for t in cleaned[1:] if t != "--" and not (t.startswith("-") and t != "-")]
                        if eff_cdpath and len(cd_pos) == 1:
                            cd_tgt = cd_pos[0]
                            if not os.path.isabs(cd_tgt) and not cd_tgt.startswith((".", "~", "-")):
                                for cp_entry in eff_cdpath:
                                    base_cp = cw if not cp_entry else _resolve_dir_arg(cw, cp_entry)
                                    valid_next.append((_resolve_dir_arg(base_cp, cd_tgt), cw, new_st))
                                all_guaranteed = False
                        if cdpath_uncertain:
                            all_guaranteed = False
                    else:
                        st_list = list(st)
                        nxt, new_prev, portable = _apply_pushd_popd_segment(cleaned, cw, pw, st_list)
                        new_st = tuple(st_list)
                        valid_next.append((nxt, new_prev, new_st))
                        if has_stack_rot and st:
                            for s_idx, stack_dir in enumerate(st):
                                rot_stack = tuple(st[:s_idx] + (cw,) + st[s_idx + 1 :])
                                valid_next.append((stack_dir, cw, rot_stack))
                            all_guaranteed = False
                    if not portable or not nxt.is_dir():
                        all_guaranteed = False
                if prev_delim in ("|", "|&"):
                    pipeline_uncertain = True
                    possible_states = _dedup_states(possible_states + valid_next)
                else:
                    can_replace = (
                        (control_depth == 0)
                        and (not is_cond)
                        and (prev_delim not in ("||", "|", "|&"))
                        and (not pipeline_uncertain)
                        and all_guaranteed
                        and ((delim == "&&") or (prev_delim != "&&" and not pipeline_changed_dir))
                    )
                    if can_replace:
                        possible_states = _dedup_states(valid_next)
                        pipeline_changed_dir = True
                    else:
                        pipeline_uncertain = True
                        possible_states = _dedup_states(possible_states + valid_next)
        elif raw_seg.strip() or seg_heredocs or wrapper_err:
            out.append(
                (
                    [],
                    seg_cwds,
                    delim,
                    raw_seg,
                    in_cond_block,
                    in_piped_group,
                    seg_heredocs,
                    raw_words,
                    wrapper_err,
                    cmd_info,
                    eff_git_dirs,
                    rem_words,
                )
            )

        if delim != "&&" and (pipeline_uncertain or (prev_delim == "&&" and pipeline_changed_dir)):
            possible_states = _dedup_states(possible_states + pipeline_entry)

        if delim in (";;", ";&", ";;&") and case_stack:
            case_stack[-1] = True
        elif delim == "(":
            if not (case_stack and case_stack[-1]):
                piped_group_stack.append(prev_delim in ("|", "|&"))
                cwd_stack.append(
                    (
                        list(possible_states),
                        list(pipeline_entry),
                        pipeline_uncertain,
                        pipeline_changed_dir,
                        control_depth,
                        list(case_stack),
                    )
                )
        elif delim == ")":
            if case_stack and case_stack[-1]:
                case_stack[-1] = False
            else:
                if piped_group_stack:
                    piped_group_stack.pop()
                if cwd_stack:
                    possible_states, pipeline_entry, pipeline_uncertain, pipeline_changed_dir, control_depth, case_stack = (
                        cwd_stack.pop()
                    )
        prev_delim = delim

    return out


def iter_command_segments_with_possible_cwds(cmd_line: str, initial_cwd: Path) -> list[tuple[list[str], list[Path]]]:
    """Parse command segments returning conservative possible CWD branches across conditional/failing ``cd``."""
    return [
        (item[0], item[1])
        for item in _iter_command_segments_with_possible_cwds_detailed(cmd_line, initial_cwd)
        if item[0]
    ]


MAX_SHELL_RECURSION_DEPTH = 3
_SHELL_C_EXES = frozenset(("bash", "sh", "zsh", "dash", "ksh", "mksh", "ash", "csh", "tcsh", "fish"))
_XARGS_BLOCKED_TARGETS = frozenset(
    (
        "xargs",
        "git",
        "gh",
        "curl",
        "wget",
        "sh",
        "bash",
        "zsh",
        "dash",
        "ksh",
        "mksh",
        "ash",
        "csh",
        "tcsh",
        "fish",
        "adb",
        "simctl",
        "xcrun",
        "npm",
        "pnpm",
        "yarn",
        "uv",
        "cargo",
        "dotnet",
    )
)
_BLOCKED_GIT_ENV_EXACT = frozenset(
    (
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_GLOBAL",
        "GIT_CONFIG_SYSTEM",
        "GIT_CONFIG",
        "GIT_EXTERNAL_DIFF",
        "GIT_SSH_COMMAND",
        "GIT_SSH",
        "GIT_PROXY_COMMAND",
        "GIT_PAGER",
        "GIT_EDITOR",
        "GIT_SEQUENCE_EDITOR",
        "GIT_ASKPASS",
        "GIT_EXEC_PATH",
        "VISUAL",
        "EDITOR",
        "PAGER",
        "GH_CONFIG_DIR",
        "GH_PAGER",
        "_HARNESS_REF_TX_BUFFERED",
        "_HARNESS_REF_TX_INPUT",
    )
)
_BLOCKED_SHELL_ENV_EXACT = frozenset(
    (
        "BASH_ENV",
        "ENV",
        "ZDOTDIR",
        "FPATH",
        "PS4",
        "PROMPT_COMMAND",
        "SHELLOPTS",
        "BASHOPTS",
        "CURL_HOME",
        "WGETRC",
    )
)


def _is_blocked_git_env_key(key: str) -> bool:
    """Return True if ``key`` can override git config/hooks or reference-transaction buffering."""
    return key in _BLOCKED_GIT_ENV_EXACT or key.startswith("GIT_CONFIG_KEY_")


def _is_blocked_shell_env_key(key: str) -> bool:
    """Return True if ``key`` triggers shell startup/trace or function-import code execution."""
    return key in _BLOCKED_SHELL_ENV_EXACT or key.startswith("BASH_FUNC_")
