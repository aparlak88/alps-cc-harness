# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _strip_unquoted_redirections(raw_seg: str) -> str:
    """Remove unquoted POSIX I/O redirection operators and their targets anywhere in a simple command."""
    if "<" not in raw_seg and ">" not in raw_seg:
        return raw_seg
    out: list[str] = []
    unquoted_tok_start = 0
    in_single = False
    in_double = False
    in_ansi_c = False
    escape = False
    i = 0
    n = len(raw_seg)
    while i < n:
        c = raw_seg[i]
        if escape:
            out.append(c)
            escape = False
            i += 1
            continue
        if in_ansi_c:
            out.append(c)
            if c == "\\":
                if i + 1 < n:
                    out.append(raw_seg[i + 1])
                    i += 2
                    continue
            elif c == "'":
                in_ansi_c = False
            i += 1
            continue
        if c == "\\" and not in_single:
            out.append(c)
            escape = True
            i += 1
            continue
        if not in_single and not in_double and c == "$" and i + 1 < n and raw_seg[i + 1] == "'":
            in_ansi_c = True
            out.append("$'")
            i += 2
            continue
        if not in_single and not in_double and c == "$" and i + 1 < n and raw_seg[i + 1] == '"':
            in_double = True
            out.append('$"')
            i += 2
            continue
        if c == "'" and not in_double:
            in_single = not in_single
            out.append(c)
            i += 1
            continue
        if c == '"' and not in_single:
            in_double = not in_double
            out.append(c)
            i += 1
            continue
        if not in_single:
            exp = _advance_shell_expansion(raw_seg, i, in_double)
            if exp is not None:
                end_pos, _ = exp
                out.append(raw_seg[i:end_pos])
                i = end_pos
                continue
        if not in_single and not in_double:
            if c in (" ", "\t", "\r", "\n"):
                out.append(c)
                unquoted_tok_start = len(out)
                i += 1
                continue
            if c in ("<", ">"):
                if i + 1 < n and raw_seg[i + 1] == "(":
                    out.append(c)
                    i += 1
                    continue
                prefix = "".join(out[unquoted_tok_start:])
                is_redir_prefix = bool(prefix) and (prefix.isdigit() or prefix == "&")
                if is_redir_prefix:
                    del out[unquoted_tok_start:]
                if raw_seg.startswith(("<<<", "<<-"), i):
                    op_len = 3
                elif raw_seg.startswith(("<<", "<>", "<&", ">>", ">|", ">&"), i):
                    op_len = 2
                else:
                    op_len = 1
                j = i + op_len
                while j < n and raw_seg[j] in (" ", "\t"):
                    j += 1
                if j >= n:
                    if is_redir_prefix:
                        out.append(prefix)
                    out.append(raw_seg[i:])
                    break
                t_single = False
                t_double = False
                t_ansi_c = False
                t_escape = False
                while j < n:
                    tc = raw_seg[j]
                    if t_escape:
                        t_escape = False
                        j += 1
                        continue
                    if t_ansi_c:
                        if tc == "\\":
                            j += 2 if j + 1 < n else 1
                            continue
                        if tc == "'":
                            t_ansi_c = False
                        j += 1
                        continue
                    if tc == "\\" and not t_single:
                        t_escape = True
                        j += 1
                        continue
                    if not t_single and not t_double and tc == "$" and j + 1 < n and raw_seg[j + 1] == "'":
                        t_ansi_c = True
                        j += 2
                        continue
                    if not t_single and not t_double and tc == "$" and j + 1 < n and raw_seg[j + 1] == '"':
                        t_double = True
                        j += 2
                        continue
                    if tc == "'" and not t_double:
                        t_single = not t_single
                        j += 1
                        continue
                    if tc == '"' and not t_single:
                        t_double = not t_double
                        j += 1
                        continue
                    if not t_single:
                        t_exp = _advance_shell_expansion(raw_seg, j, t_double)
                        if t_exp is not None:
                            j = t_exp[0]
                            continue
                    if not t_single and not t_double:
                        if tc in (" ", "\t", "\r", "\n", "<", ">", "(", ")", ";", "|", "&"):
                            break
                    j += 1
                if out and out[-1] not in (" ", "\t", "\r", "\n"):
                    out.append(" ")
                unquoted_tok_start = len(out)
                i = j
                continue
        out.append(c)
        i += 1
    return "".join(out)


def _split_env_split_string(raw_val: str) -> tuple[list[str], Optional[str]]:
    """Tokenize BSD/GNU ``env -S`` split-string honoring ``\\_``; fail closed on dynamic ``$`` or unsupported escapes."""
    args: list[str] = []
    buf: list[str] = []
    has_tok = False
    in_single = False
    in_double = False
    i = 0
    n = len(raw_val)
    escape_map = {
        "t": "\t",
        "n": "\n",
        "r": "\r",
        "f": "\f",
        "v": "\v",
        "\\": "\\",
        '"': '"',
        "'": "'",
        "#": "#",
        "$": "$",
    }
    while i < n:
        c = raw_val[i]
        if in_single:
            if c == "\\":
                if i + 1 >= n:
                    return [], "Blocked unterminated escape inside 'env -S' split-string."
                nxt = raw_val[i + 1]
                if nxt == "_":
                    buf.append(" ")
                elif nxt in ("'", "\\"):
                    buf.append(nxt)
                else:
                    return [], f"Blocked unsupported escape '\\{nxt}' inside 'env -S' split-string."
                has_tok = True
                i += 2
                continue
            if c == "'":
                in_single = False
                i += 1
                continue
            if c in ("$", "`"):
                return [], "Blocked dynamic expansion inside 'env -S' split-string."
            buf.append(c)
            has_tok = True
            i += 1
            continue
        if c == "\\":
            if i + 1 >= n:
                return [], "Blocked unterminated escape inside 'env -S' split-string."
            nxt = raw_val[i + 1]
            if nxt == "c":
                break
            if nxt == "_":
                if in_double:
                    buf.append(" ")
                    has_tok = True
                else:
                    if has_tok:
                        args.append("".join(buf))
                        buf = []
                        has_tok = False
                i += 2
                continue
            if nxt in escape_map:
                if not in_double and nxt in ("t", "n", "r", "f", "v"):
                    if has_tok:
                        args.append("".join(buf))
                        buf = []
                        has_tok = False
                else:
                    buf.append(escape_map[nxt])
                    has_tok = True
                i += 2
                continue
            return [], f"Blocked unsupported escape '\\{nxt}' inside 'env -S' split-string."
        if c in ("$", "`"):
            return [], "Blocked dynamic expansion inside 'env -S' split-string."
        if not in_double and c == "'":
            in_single = True
            has_tok = True
            i += 1
            continue
        if c == '"':
            in_double = not in_double
            has_tok = True
            i += 1
            continue
        if not in_double:
            if c == "#" and not has_tok:
                break
            if c in (" ", "\t", "\n", "\r", "\f", "\v"):
                if has_tok:
                    args.append("".join(buf))
                    buf = []
                    has_tok = False
                i += 1
                continue
        buf.append(c)
        has_tok = True
        i += 1
    if in_single or in_double:
        return [], "Blocked unclosed quote inside 'env -S' split-string."
    if has_tok:
        args.append("".join(buf))
    return args, None


_RawWord = tuple[str, bool, bool, bool, bool, bool]
_CmdInfo = tuple[str, bool, bool, bool, bool]
_GitEnvDirs = tuple[Optional[str], Optional[str], Optional[str]]
