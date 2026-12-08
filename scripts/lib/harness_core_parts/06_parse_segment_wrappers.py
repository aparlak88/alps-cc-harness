# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _parse_segment_wrappers(
    raw_words: list[_RawWord],
) -> tuple[list[_RawWord], Optional[str], Optional[_CmdInfo], list[str], bool, _GitEnvDirs]:
    """Canonical single-pass wrapper walker for assignments, keywords, ``env``/``sudo``/``time``/``nice``/``command``/``exec``/``nohup``/``builtin``."""
    for w_tok, _, _, _, _, _ in raw_words:
        if "\x00" in w_tok:
            return [], "Blocked NUL byte inside ANSI-C literal.", None, [], True, (None, None, None)

    words = list(raw_words)
    idx = 0
    saw_assignment = False
    splices = 0
    wrapper_ansi_c = False
    dir_cmd_portable = True
    wrapper_chdirs: list[str] = []
    git_dir_val: Optional[str] = None
    git_common_val: Optional[str] = None
    git_work_tree_val: Optional[str] = None

    def _check_env_kv(ekey: str, eval_str: str, has_exp: bool) -> Optional[str]:
        nonlocal git_dir_val, git_common_val, git_work_tree_val
        if _is_blocked_git_env_key(ekey):
            return f"Blocked '{ekey}' GIT_CONFIG environment config override."
        if _is_blocked_shell_env_key(ekey):
            return f"Blocked '{ekey}' shell startup/trace environment override."
        if ekey == "GIT_DIR":
            git_dir_val = "$" if has_exp else eval_str
        elif ekey == "GIT_COMMON_DIR":
            git_common_val = "$" if has_exp else eval_str
        elif ekey == "GIT_WORK_TREE":
            git_work_tree_val = "$" if has_exp else eval_str
        return None

    def _record_chdir(raw_dir: str, d_exp: bool, d_ansi: bool) -> Optional[str]:
        if d_exp or d_ansi:
            return "Blocked dynamic directory override in command wrapper."
        wrapper_chdirs.append(raw_dir)
        return None

    SUDO_SHORT_VAL = "ughpDUCTRrt"
    SUDO_LONG_VAL = (
        "--user",
        "--group",
        "--host",
        "--prompt",
        "--chdir",
        "--other-user",
        "--close-from",
        "--command-timeout",
        "--chroot",
        "--role",
        "--type",
    )

    while idx < len(words):
        tok, was_quoted, lhs_quoted, has_exp, has_ansi_c, has_glob = words[idx]
        if not lhs_quoted and "=" in tok and tok.split("=", 1)[0].rstrip("+").isidentifier():
            ekey, eval_str = tok.split("=", 1)
            ekey = ekey.strip().rstrip("+")
            err = _check_env_kv(ekey, eval_str, has_exp)
            if err:
                return [], err, None, wrapper_chdirs, dir_cmd_portable, (git_dir_val, git_common_val, git_work_tree_val)
            saw_assignment = True
            idx += 1
            continue
        if not was_quoted and not saw_assignment and tok in ("{", "!", "then", "do", "else", "elif", "if", "while", "until"):
            idx += 1
            continue
        if tok in ("noglob", "nocorrect", "-"):
            dir_cmd_portable = False
            idx += 1
            continue
        if not was_quoted and tok == "repeat":
            dir_cmd_portable = False
            idx += 2 if idx + 1 < len(words) else 1
            continue
        if not lhs_quoted and tok.startswith("=") and len(tok) > 1 and not tok[1:].startswith("="):
            words[idx] = (tok[1:], was_quoted, lhs_quoted, has_exp, has_ansi_c, has_glob)
            continue
        if not was_quoted and not saw_assignment and tok == "function":
            probe = idx + 1
            if probe < len(words) and words[probe][0] not in ("{", "(", "()"):
                probe += 1
            while probe < len(words) and words[probe][0] in ("(", ")", "()"):
                probe += 1
            if probe < len(words) and words[probe][0] == "{":
                idx = probe + 1
                continue
            if probe >= len(words):
                idx = probe
                continue
        if not was_quoted and not saw_assignment and tok == "coproc":
            idx += 1
            if idx < len(words) and words[idx][0] == "{":
                idx += 1
            elif idx + 1 < len(words) and words[idx + 1][0] == "{":
                idx += 2
            continue
        base = os.path.basename(tok)
        if base == "time":
            dir_cmd_portable = False
            wrapper_ansi_c = wrapper_ansi_c or has_ansi_c
            idx += 1
            while idx < len(words) and words[idx][0].startswith("-"):
                ttok, _, _, _, _, tglob = words[idx]
                if tglob:
                    return [], f"Blocked unexpanded glob or brace expansion in wrapper option '{ttok}'.", None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                if ttok == "--":
                    idx += 1
                    break
                if ttok in _TIME_LONG_VAL or _short_flag_needs_next_arg(ttok, _TIME_SHORT_VAL):
                    idx += 2
                else:
                    idx += 1
            continue
        if base == "nice":
            dir_cmd_portable = False
            wrapper_ansi_c = wrapper_ansi_c or has_ansi_c
            idx += 1
            while idx < len(words) and words[idx][0].startswith("-"):
                ntok, _, _, _, _, nglob = words[idx]
                if nglob:
                    return [], f"Blocked unexpanded glob or brace expansion in wrapper option '{ntok}'.", None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                if ntok == "--":
                    idx += 1
                    break
                if ntok == "--adjustment" or _short_flag_needs_next_arg(ntok, "n"):
                    idx += 2
                else:
                    idx += 1
            continue
        if base in ("builtin", "nohup"):
            dir_cmd_portable = False
            wrapper_ansi_c = wrapper_ansi_c or has_ansi_c
            idx += 1
            if idx < len(words) and words[idx][0] == "--":
                idx += 1
            continue
        if base == "exec":
            dir_cmd_portable = False
            wrapper_ansi_c = wrapper_ansi_c or has_ansi_c
            idx += 1
            while idx < len(words) and words[idx][0].startswith("-"):
                xtok, _, _, _, _, xglob = words[idx]
                if xglob:
                    return [], f"Blocked unexpanded glob or brace expansion in wrapper option '{xtok}'.", None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                if xtok == "--":
                    idx += 1
                    break
                idx += 2 if _short_flag_needs_next_arg(xtok, "a") else 1
            continue
        if base == "command":
            dir_cmd_portable = False
            wrapper_ansi_c = wrapper_ansi_c or has_ansi_c
            probe_idx = idx + 1
            is_query = False
            while probe_idx < len(words) and words[probe_idx][0].startswith("-"):
                ctok, _, _, _, _, cglob = words[probe_idx]
                if cglob:
                    return [], f"Blocked unexpanded glob or brace expansion in wrapper option '{ctok}'.", None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                if ctok == "--":
                    probe_idx += 1
                    break
                if not ctok.startswith("--") and ("v" in ctok[1:] or "V" in ctok[1:]):
                    is_query = True
                    break
                probe_idx += 1
            if is_query:
                cmd_info: _CmdInfo = (tok, was_quoted, has_exp, (has_ansi_c or wrapper_ansi_c), has_glob)
                return words[idx:], None, cmd_info, wrapper_chdirs, dir_cmd_portable, (git_dir_val, git_common_val, git_work_tree_val)
            idx = probe_idx
            continue
        if base == "sudo":
            dir_cmd_portable = False
            wrapper_ansi_c = wrapper_ansi_c or has_ansi_c
            sudo_shell_mode = False
            sudo_end_opts = False
            idx += 1
            while idx < len(words):
                stok, _, _, shas_exp, shas_ansi, shas_glob = words[idx]
                if not stok.startswith("-") and "=" in stok:
                    s_ekey, s_eval = stok.split("=", 1)
                    s_clean = s_ekey.strip().rstrip("+")
                    if s_clean and "/" not in s_clean:
                        err = _check_env_kv(s_clean, s_eval, shas_exp)
                        if err:
                            return [], err, None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                        idx += 1
                        continue
                if sudo_end_opts or not stok.startswith("-"):
                    break
                if shas_glob:
                    return [], f"Blocked unexpanded glob or brace expansion in wrapper option '{stok}'.", None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                if stok == "--":
                    sudo_end_opts = True
                    idx += 1
                    continue
                if stok in ("--shell", "--login"):
                    sudo_shell_mode = True
                    idx += 1
                    continue
                if stok.startswith("--chdir="):
                    err = _record_chdir(stok[len("--chdir=") :], shas_exp, shas_ansi)
                    if err:
                        return [], err, None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                    idx += 1
                    continue
                if stok in ("-D", "--chdir"):
                    if idx + 1 < len(words):
                        d_tok, _, _, d_exp, d_ansi, _ = words[idx + 1]
                        err = _record_chdir(d_tok, d_exp, d_ansi)
                        if err:
                            return [], err, None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                    idx += 2
                    continue
                if stok in SUDO_LONG_VAL:
                    idx += 2
                    continue
                if stok.startswith("--"):
                    idx += 1
                    continue
                step = 1
                for pos, ch in enumerate(stok[1:]):
                    rem = stok[1 + pos + 1 :]
                    if ch == "D":
                        if rem:
                            err = _record_chdir(rem, shas_exp, shas_ansi)
                        elif idx + 1 < len(words):
                            d_tok, _, _, d_exp, d_ansi, _ = words[idx + 1]
                            err = _record_chdir(d_tok, d_exp, d_ansi)
                            step = 2
                        else:
                            err = None
                        if err:
                            return [], err, None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                        break
                    if ch in ("s", "i"):
                        sudo_shell_mode = True
                    elif ch in SUDO_SHORT_VAL:
                        if not rem:
                            step = 2
                        break
                idx += step
            if sudo_shell_mode:
                tail = words[idx:]
                if not tail:
                    rem_words: list[_RawWord] = [("bash", False, False, False, False, False)]
                else:
                    joined = " ".join(w[0] for w in tail)
                    rem_words = [
                        ("bash", False, False, False, False, False),
                        ("-c", False, False, False, False, False),
                        (joined, True, False, any(w[3] for w in tail), any(w[4] for w in tail), any(w[5] for w in tail)),
                    ]
                w0 = rem_words[0]
                cmd_info = (w0[0], w0[1], w0[3], (w0[4] or wrapper_ansi_c), w0[5])
                return rem_words, None, cmd_info, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
            continue
        if base == "env":
            dir_cmd_portable = False
            wrapper_ansi_c = wrapper_ansi_c or has_ansi_c
            env_end_opts = False
            idx += 1
            while idx < len(words):
                etok, _, _, ehas_exp, ehas_ansi, ehas_glob = words[idx]
                if not env_end_opts:
                    if ehas_glob and etok.startswith("-"):
                        return [], f"Blocked unexpanded glob or brace expansion in wrapper option '{etok}'.", None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                    if etok == "--":
                        env_end_opts = True
                        idx += 1
                        continue
                    if etok == "--split-string" or etok.startswith("--split-string="):
                        if splices >= 4:
                            return [], "Blocked 'env -S' exceeding max recursive split-string depth (4).", None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                        del_end = idx + 1
                        if etok == "--split-string":
                            if idx + 1 >= len(words):
                                idx += 1
                                continue
                            val_tok, _, _, val_exp, val_ansi, val_glob = words[idx + 1]
                            if val_exp or val_ansi:
                                cmd_info = (val_tok, False, val_exp, (val_ansi or wrapper_ansi_c), val_glob)
                                return words[idx:], None, cmd_info, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                            raw_val = val_tok
                            del_end = idx + 2
                        else:
                            if ehas_exp or ehas_ansi:
                                cmd_info = (etok, False, ehas_exp, (ehas_ansi or wrapper_ansi_c), ehas_glob)
                                return words[idx:], None, cmd_info, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                            raw_val = etok[len("--split-string=") :]
                        split_args, split_err = _split_env_split_string(raw_val)
                        if split_err:
                            return [], split_err, None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                        words[idx:del_end] = [
                            (arg, True, False, ("$" in arg or "`" in arg), False, False) for arg in split_args
                        ]
                        splices += 1
                        continue
                    if etok.startswith("--chdir="):
                        err = _record_chdir(etok[len("--chdir=") :], ehas_exp, ehas_ansi)
                        if err:
                            return [], err, None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                        idx += 1
                        continue
                    if etok in ("-C", "--chdir"):
                        if idx + 1 < len(words):
                            d_tok, _, _, d_exp, d_ansi, _ = words[idx + 1]
                            err = _record_chdir(d_tok, d_exp, d_ansi)
                            if err:
                                return [], err, None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                        idx += 2
                        continue
                    if etok in ("--unset", "--argv0"):
                        idx += 2
                        continue
                    if etok.startswith("--"):
                        idx += 1
                        continue
                    if etok == "-":
                        idx += 1
                        continue
                    if etok.startswith("-") and len(etok) > 1:
                        step = 1
                        spliced = False
                        for pos, ch in enumerate(etok[1:]):
                            rem = etok[1 + pos + 1 :]
                            if ch == "S":
                                if splices >= 4:
                                    return [], "Blocked 'env -S' exceeding max recursive split-string depth (4).", None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                                del_end = idx + 1
                                if rem:
                                    if ehas_exp or ehas_ansi:
                                        cmd_info = (etok, False, ehas_exp, (ehas_ansi or wrapper_ansi_c), ehas_glob)
                                        return words[idx:], None, cmd_info, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                                    raw_val = rem
                                elif idx + 1 < len(words):
                                    val_tok, _, _, val_exp, val_ansi, val_glob = words[idx + 1]
                                    if val_exp or val_ansi:
                                        cmd_info = (val_tok, False, val_exp, (val_ansi or wrapper_ansi_c), val_glob)
                                        return words[idx:], None, cmd_info, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                                    raw_val = val_tok
                                    del_end = idx + 2
                                else:
                                    break
                                split_args, split_err = _split_env_split_string(raw_val)
                                if split_err:
                                    return [], split_err, None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                                words[idx:del_end] = [
                                    (arg, True, False, ("$" in arg or "`" in arg), False, False) for arg in split_args
                                ]
                                splices += 1
                                spliced = True
                                break
                            if ch == "C":
                                if rem:
                                    err = _record_chdir(rem, ehas_exp, ehas_ansi)
                                elif idx + 1 < len(words):
                                    d_tok, _, _, d_exp, d_ansi, _ = words[idx + 1]
                                    err = _record_chdir(d_tok, d_exp, d_ansi)
                                    step = 2
                                else:
                                    err = None
                                if err:
                                    return [], err, None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                                break
                            if ch in ("u", "P", "a"):
                                if not rem:
                                    step = 2
                                break
                        if spliced:
                            continue
                        idx += step
                        continue
                if "=" in etok:
                    ekey, eval_str = etok.split("=", 1)
                    if not ekey.strip():
                        return [], "Blocked malformed empty-key assignment in 'env'.", None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                    err = _check_env_kv(ekey.strip(), eval_str, ehas_exp)
                    if err:
                        return [], err, None, wrapper_chdirs, False, (git_dir_val, git_common_val, git_work_tree_val)
                    idx += 1
                    continue
                break
            continue
        cmd_info = (tok, was_quoted, has_exp, (has_ansi_c or wrapper_ansi_c), has_glob)
        return words[idx:], None, cmd_info, wrapper_chdirs, dir_cmd_portable, (git_dir_val, git_common_val, git_work_tree_val)

    return [], None, None, wrapper_chdirs, dir_cmd_portable, (git_dir_val, git_common_val, git_work_tree_val)


def _strip_tokens_wrappers(tokens: list[str]) -> list[str]:
    """Strip leading assignments, keywords, and ``env``/``sudo``/``nice``/``builtin``/``command``/``exec``/``nohup``/``time`` wrappers."""
    if not tokens:
        return []
    raw_words: list[_RawWord] = [(t, False, False, "$" in t or "`" in t, False, False) for t in tokens]
    rem, err, _, _, _, _ = _parse_segment_wrappers(raw_words)
    return [] if err else [w[0] for w in rem]


def _strip_segment_wrappers(seg: str) -> list[str]:
    """Tokenize a single shell segment with shell-aware quoting/expansions and strip wrappers."""
    if not seg:
        return []
    raw_words = _scan_words_with_expansion(_strip_unquoted_redirections(seg))
    rem, err, _, _, _, _ = _parse_segment_wrappers(raw_words)
    return [] if err else [w[0] for w in rem]


def parse_command_segments(cmd_line: str) -> list[list[str]]:
    """Split a shell command string into argv token segments respecting quotes and wrappers."""
    result: list[list[str]] = []
    for seg, _ in _tokenize_raw_segments(cmd_line):
        cleaned = _strip_segment_wrappers(seg)
        if cleaned:
            result.append(cleaned)
    return result


def _resolve_dir_arg(base: Path, raw_dir: str, physical: bool = False) -> Path:
    """Resolve a path argument relative to ``base``, honoring physical symlink resolution only when ``physical=True``."""
    expanded = os.path.expanduser(raw_dir)
    if physical:
        base_str = str(base)
        if not os.path.isabs(expanded):
            try:
                base_str = os.path.realpath(base_str)
            except OSError:
                pass
        joined = expanded if os.path.isabs(expanded) else os.path.join(base_str, expanded)
        if os.path.exists(joined):
            try:
                return Path(os.path.realpath(joined))
            except OSError:
                pass
        return Path(os.path.normpath(joined))
    joined = expanded if os.path.isabs(expanded) else os.path.join(str(base), expanded)
    return Path(os.path.normpath(joined))
