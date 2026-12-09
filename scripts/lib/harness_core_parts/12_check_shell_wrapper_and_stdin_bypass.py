# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _check_shell_wrapper_and_stdin_bypass(
    cmd_base: str,
    tokens: list[str],
    raw_seg: str,
    delim: str,
    in_piped_stdin: bool,
    inherited_stdin_redir: bool,
) -> Optional[str]:
    """Detect ``eval``, ``trap``, ``alias``, ``let``, ``for``, ``mapfile``, ``printf -v``, ``read``, ``source``/shell stdin/fd, and ``xargs`` bypasses."""
    if cmd_base == "eval":
        return "Blocked 'eval' dynamic shell execution."

    if cmd_base == "let":
        if any("$(" in t or "`" in t for t in tokens[1:]):
            return "Blocked 'let' arithmetic evaluation containing command substitution."

    if cmd_base in ("for", "select") and len(tokens) >= 2:
        loop_var = tokens[1].split("[", 1)[0].strip()
        if _is_blocked_git_env_key(loop_var):
            return f"Blocked '{cmd_base} {loop_var}' GIT_CONFIG environment override."
        if _is_blocked_shell_env_key(loop_var):
            return f"Blocked '{cmd_base} {loop_var}' shell startup/trace environment override."

    if cmd_base in ("mapfile", "readarray"):
        mi = 1
        mn = len(tokens)
        arr_name = "MAPFILE"
        mf_val_opts = "dnOsuCc"
        while mi < mn:
            mtok = tokens[mi]
            if mtok == "--":
                if mi + 1 < mn:
                    arr_name = tokens[mi + 1].split("[", 1)[0].strip()
                break
            if mtok.startswith("-") and mtok != "-":
                if "C" in mtok[1:]:
                    return f"Blocked '{cmd_base} -C' dynamic callback execution."
                mi += 2 if _short_flag_needs_next_arg(mtok, mf_val_opts) else 1
                continue
            arr_name = mtok.split("[", 1)[0].strip()
            break
        if _is_blocked_git_env_key(arr_name):
            return f"Blocked '{cmd_base} {arr_name}' GIT_CONFIG environment override."
        if _is_blocked_shell_env_key(arr_name):
            return f"Blocked '{cmd_base} {arr_name}' shell startup/trace environment override."

    if cmd_base == "trap":
        trap_pos: list[str] = []
        trap_ro = False
        saw_dd = False
        for ttok in tokens[1:]:
            if not saw_dd and ttok == "--":
                saw_dd = True
                continue
            if not saw_dd and ttok.startswith("-") and ttok != "-":
                if "l" in ttok[1:] or "p" in ttok[1:]:
                    trap_ro = True
                continue
            trap_pos.append(ttok)
        if not trap_ro and trap_pos:
            action = trap_pos[0]
            if not (action in ("-", "") or (len(trap_pos) == 1 and action.isdigit())):
                return "Blocked 'trap' dynamic signal handler."

    if cmd_base == "alias":
        saw_dd = False
        for atok in tokens[1:]:
            if not saw_dd and atok == "--":
                saw_dd = True
                continue
            if not saw_dd and atok.startswith("-"):
                continue
            if "=" in atok:
                return f"Blocked 'alias' definition '{atok.split('=', 1)[0]}'."

    if cmd_base in ("export", "declare", "typeset", "readonly", "local"):
        has_int_flag = any(
            t.startswith("-") and not t.startswith("--") and "i" in t[1:] for t in tokens[1:]
        )
        for tok in tokens[1:]:
            if tok.startswith("-"):
                continue
            if has_int_flag and ("$(" in tok or "`" in tok):
                return f"Blocked '{cmd_base} -i' arithmetic evaluation containing command substitution."
            ekey = tok.split("=", 1)[0].strip().rstrip("+").split("[", 1)[0].strip()
            if _is_blocked_git_env_key(ekey):
                return f"Blocked '{cmd_base} {ekey}' GIT_CONFIG/hook environment override."
            if _is_blocked_shell_env_key(ekey):
                return f"Blocked '{cmd_base} {ekey}' shell startup/trace environment override."

    if cmd_base == "printf":
        pi = 1
        pn = len(tokens)
        while pi < pn:
            ptok = tokens[pi]
            if ptok == "--":
                break
            vname = ""
            if ptok == "-v" and pi + 1 < pn:
                vname = tokens[pi + 1].split("[", 1)[0].strip()
                pi += 2
            elif ptok.startswith("-v") and len(ptok) > 2:
                vname = ptok[2:].split("[", 1)[0].strip()
                pi += 1
            else:
                pi += 1
                continue
            if _is_blocked_git_env_key(vname):
                return f"Blocked 'printf -v {vname}' GIT_CONFIG environment override."
            if _is_blocked_shell_env_key(vname):
                return f"Blocked 'printf -v {vname}' shell environment override."

    if cmd_base == "read":
        ri = 1
        rn = len(tokens)
        read_val_chars = "pdinNtu"
        saw_dd = False
        while ri < rn:
            rtok = tokens[ri]
            if not saw_dd and rtok == "--":
                saw_dd = True
                ri += 1
                continue
            if not saw_dd and rtok.startswith("-") and rtok != "-":
                if _short_flag_needs_next_arg(rtok, "a"):
                    arr_name = tokens[ri + 1].strip() if ri + 1 < rn else ""
                    if _is_blocked_git_env_key(arr_name):
                        return f"Blocked 'read -a {arr_name}' GIT_CONFIG environment override."
                    if _is_blocked_shell_env_key(arr_name):
                        return f"Blocked 'read -a {arr_name}' shell environment override."
                    ri += 2
                    continue
                ri += 2 if _short_flag_needs_next_arg(rtok, read_val_chars) else 1
                continue
            vname = rtok.split("[", 1)[0].strip()
            if _is_blocked_git_env_key(vname):
                return f"Blocked 'read {vname}' GIT_CONFIG environment override."
            if _is_blocked_shell_env_key(vname):
                return f"Blocked 'read {vname}' shell environment override."
            ri += 1

    if cmd_base in ("source", "."):
        if (delim == "(" and raw_seg.rstrip().endswith(("<", ">"))) or any(
            "<(" in t or ">(" in t for t in tokens[1:]
        ):
            return f"Blocked '{cmd_base}' with process substitution."
        if in_piped_stdin:
            return f"Blocked piped stdin execution into '{cmd_base}'."
        if _has_unquoted_heredoc(raw_seg):
            return f"Blocked heredoc/here-string execution into '{cmd_base}'."
        src_pos = [t for t in tokens[1:] if t == "-" or not t.startswith("-")]
        if src_pos and _is_fd_or_stdin_script_path(src_pos[0]):
            return f"Blocked '{cmd_base}' reading dynamic commands from stdin/fd ({src_pos[0]})."
        if inherited_stdin_redir:
            return f"Blocked heredoc/here-string execution into '{cmd_base}'."

    if cmd_base in _SHELL_C_EXES:
        if (delim == "(" and raw_seg.rstrip().endswith(("<", ">"))) or any(
            "<(" in t or ">(" in t for t in tokens[1:]
        ):
            return f"Blocked '{cmd_base}' with process substitution."
        if in_piped_stdin:
            return f"Blocked piped stdin execution into shell '{cmd_base}'."
        sh_payload, sh_script, sh_forces_stdin, sh_info_only, sh_startup_flag = _inspect_shell_invocation_detailed(tokens)
        if sh_startup_flag:
            return f"Blocked shell startup file flag '{sh_startup_flag}'."
        if sh_payload is None:
            if _has_unquoted_heredoc(raw_seg) or inherited_stdin_redir:
                return f"Blocked heredoc/here-string execution into shell '{cmd_base}'."
            if sh_forces_stdin:
                return f"Blocked '{cmd_base} -s' stdin script execution."
            if sh_script is not None:
                if _is_fd_or_stdin_script_path(sh_script):
                    return f"Blocked '{cmd_base}' executing stdin/fd script path ({sh_script})."
            elif not sh_info_only:
                return f"Blocked bare '{cmd_base}' invocation reading commands from stdin."

    if cmd_base == "xargs":
        xargs_val_short_chars = "ILnPdEsRSJa"
        xargs_val_long = (
            "--max-args",
            "--max-procs",
            "--delimiter",
            "--max-chars",
            "--arg-file",
            "--process-slot-var",
        )
        repl_strs: set[str] = set()
        i = 1
        n = len(tokens)
        while i < n:
            tok = tokens[i]
            if tok == "--":
                i += 1
                break
            if tok == "--replace":
                repl_strs.add("{}")
                i += 1
                continue
            if tok.startswith("--replace="):
                repl_strs.add(tok.split("=", 1)[1] or "{}")
                i += 1
                continue
            if tok in xargs_val_long:
                i += 2
                continue
            if tok == "--max-lines":
                i += 2 if (i + 1 < n and tokens[i + 1].isdigit()) else 1
                continue
            if tok.startswith("--") and "=" in tok:
                i += 1
                continue
            if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
                step = 1
                for pos, ch in enumerate(tok[1:]):
                    rem = tok[1 + pos + 1 :]
                    if ch in ("I", "J"):
                        rval = rem if rem else (tokens[i + 1] if i + 1 < n else "")
                        if rval:
                            repl_strs.add(rval)
                        if not rem:
                            step = 2
                        break
                    if ch == "i":
                        repl_strs.add(rem if rem else "{}")
                        break
                    if ch in xargs_val_short_chars:
                        if not rem:
                            step = 2
                        break
                i += step
                continue
            if tok.startswith("-"):
                i += 1
                continue
            break
        rem_tokens = tokens[i:]
        inner_tokens = _strip_tokens_wrappers(rem_tokens)
        if inner_tokens:
            if any(r and (inner_tokens[0] == r or r in inner_tokens[0]) for r in repl_strs):
                return f"Blocked 'xargs' using dynamic replacement placeholder '{inner_tokens[0]}' in command position."
            target_base = os.path.basename(inner_tokens[0])
            if target_base in _XARGS_BLOCKED_TARGETS:
                return f"Blocked 'xargs' targeting restricted command '{target_base}'."
        elif rem_tokens:
            return "Blocked 'xargs' targeting command wrapper without explicit target."

    return None
