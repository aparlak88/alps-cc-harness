# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _strip_shell_line_continuations(
    cmd_line: str, *, heredoc_mode: bool = False, parent_in_double: bool = False
) -> str:
    """Strip POSIX ``\\<newline>`` line continuations outside single quotes, ``$'...'``, and quoted heredocs."""
    if "\\" not in cmd_line:
        return cmd_line
    out: list[str] = []
    pending_heredocs: list[tuple[int, str, bool, bool]] = []
    in_single = False
    in_double = False
    in_ansi_c = False
    escape = False
    at_token_start = True
    i = 0
    n = len(cmd_line)
    while i < n:
        c = cmd_line[i]
        if escape:
            out.append(c)
            escape = False
            at_token_start = False
            i += 1
            continue
        if in_ansi_c:
            out.append(c)
            if c == "\\":
                if i + 1 < n:
                    out.append(cmd_line[i + 1])
                    i += 2
                    continue
            elif c == "'":
                in_ansi_c = False
            i += 1
            continue
        if in_single:
            out.append(c)
            if c == "'":
                in_single = False
            i += 1
            continue
        if c == "\\":
            if i + 1 < n and cmd_line[i + 1] == "\n":
                i += 2
                continue
            if heredoc_mode and not (i + 1 < n and cmd_line[i + 1] in ("$", "`", "\\")):
                out.append(c)
                i += 1
                continue
            escape = True
            at_token_start = False
            out.append(c)
            i += 1
            continue
        if not heredoc_mode and c == "$" and i + 1 < n:
            la = i + 1
            while la + 1 < n and cmd_line[la] == "\\" and cmd_line[la + 1] == "\n":
                la += 2
            if la != i + 1 and la < n and (
                cmd_line[la] in ("(", "{")
                or (not parent_in_double and not in_double and cmd_line[la] in ("'", '"'))
            ):
                i = la
                if cmd_line[i] == "'":
                    in_ansi_c = True
                    at_token_start = False
                    out.append("$'")
                    i += 1
                    continue
                if cmd_line[i] == '"':
                    in_double = True
                    at_token_start = False
                    out.append('$"')
                    i += 1
                    continue
                probe = "$" + cmd_line[i:]
                exp = _advance_shell_expansion(probe, 0, parent_in_double or in_double)
                if exp is not None:
                    rel_end, ok = exp
                    if ok:
                        inner_raw = cmd_line[i + 1 : i + rel_end - 2]
                        if cmd_line[i] == "{":
                            out.append("${" + _strip_shell_line_continuations(inner_raw, parent_in_double=(parent_in_double or in_double)) + "}")
                        else:
                            out.append("$(" + _strip_shell_line_continuations(inner_raw) + ")")
                        at_token_start = False
                        i += rel_end - 1
                        continue
        if not heredoc_mode and not parent_in_double and not in_double and c == "$" and i + 1 < n and cmd_line[i + 1] == "'":
            in_ansi_c = True
            at_token_start = False
            out.append("$'")
            i += 2
            continue
        if not heredoc_mode and not parent_in_double and not in_double and c == "$" and i + 1 < n and cmd_line[i + 1] == '"':
            in_double = True
            at_token_start = False
            out.append('$"')
            i += 2
            continue
        exp = _advance_shell_expansion(cmd_line, i, parent_in_double or in_double)
        if exp is not None:
            end_pos, ok = exp
            if ok:
                if c == "$":
                    inner_raw = cmd_line[i + 2 : end_pos - 1]
                    if cmd_line[i + 1] == "{":
                        out.append("${" + _strip_shell_line_continuations(inner_raw, parent_in_double=(parent_in_double or in_double)) + "}")
                    else:
                        out.append("$(" + _strip_shell_line_continuations(inner_raw) + ")")
                else:
                    out.append("`" + _strip_shell_line_continuations(cmd_line[i + 1 : end_pos - 1], heredoc_mode=True) + "`")
                at_token_start = False
                i = end_pos
                continue
        if not heredoc_mode and not parent_in_double and c == "'" and not in_double:
            in_single = True
            at_token_start = False
            out.append(c)
            i += 1
            continue
        if not heredoc_mode and c == '"':
            in_double = not in_double
            at_token_start = False
            out.append(c)
            i += 1
            continue
        if not heredoc_mode and not parent_in_double and not in_double:
            if c == "#" and at_token_start:
                while i < n and cmd_line[i] != "\n":
                    out.append(cmd_line[i])
                    i += 1
                continue
            if c == "<":
                lt_count, after_lt = _count_redirect_lt(cmd_line, i)
                if lt_count >= 3:
                    out.append("<<<")
                    at_token_start = False
                    i = after_lt
                    continue
                if lt_count == 2:
                    next_i, htext, entry, _ = _parse_heredoc_spec(cmd_line, i)
                    out.append(htext.replace("\\\n", ""))
                    if entry is not None:
                        pending_heredocs.append((0, *entry))
                    at_token_start = False
                    i = next_i
                    continue
            if c == "\n":
                out.append(c)
                at_token_start = True
                i += 1
                if pending_heredocs:
                    i, hbodies, _ = _consume_heredoc_bodies(cmd_line, i, pending_heredocs, capture_raw_spans=True)
                    for _, hbody in hbodies:
                        out.append(hbody)
                continue
        if not in_double and c in (" ", "\t", "\r", ";", "|", "&", "(", ")"):
            at_token_start = True
        else:
            at_token_start = False
        out.append(c)
        i += 1
    return "".join(out)


def _skip_backtick_span(s: str, start_idx: int) -> tuple[int, bool]:
    """Return ``(end_idx, ok)`` for backtick command substitution starting at ``start_idx``."""
    n = len(s)
    j = start_idx + 1
    while j < n:
        c = s[j]
        if c == "\\":
            if j + 1 < n:
                j += 2
                continue
            return n, False
        if c == "`":
            return j + 1, True
        j += 1
    return n, False


def _skip_param_exp_span(s: str, start_idx: int, parent_in_double: bool = False) -> tuple[int, bool]:
    """Return ``(end_idx, ok)`` for ``${...}`` parameter expansion starting at ``start_idx``."""
    n = len(s)
    j = start_idx + 2
    bdepth = 1
    sub_single = False
    sub_double = False
    sub_ansi_c = False
    sub_esc = False
    while j < n and bdepth > 0:
        sc = s[j]
        if sub_esc:
            sub_esc = False
            j += 1
            continue
        if sub_ansi_c:
            if sc == "\\":
                j += 2 if j + 1 < n else 1
                continue
            if sc == "'":
                sub_ansi_c = False
            j += 1
            continue
        if sc == "\\" and not sub_single:
            if j + 1 < n and s[j + 1] == "\n":
                j += 2
                continue
            sub_esc = True
            j += 1
            continue
        if not parent_in_double and not sub_single and not sub_double and sc == "$" and j + 1 < n and s[j + 1] == "'":
            sub_ansi_c = True
            j += 2
            continue
        if not parent_in_double and not sub_single and not sub_double and sc == "$" and j + 1 < n and s[j + 1] == '"':
            sub_double = True
            j += 2
            continue
        if not parent_in_double and not sub_double and sc == "'":
            sub_single = not sub_single
            j += 1
            continue
        if not sub_single and sc == '"':
            sub_double = not sub_double
            j += 1
            continue
        if not sub_single:
            if sc == "$" and j + 1 < n:
                la = j + 1
                while la + 1 < n and s[la] == "\\" and s[la + 1] == "\n":
                    la += 2
                if la < n and s[la] == "(":
                    if la == j + 1:
                        j, ok = _skip_cmd_sub_span(s, j)
                    else:
                        rel, ok = _skip_cmd_sub_span("$" + s[la:], 0)
                        j = la + (rel - 1)
                    if not ok:
                        return n, False
                    continue
                if la < n and s[la] == "{":
                    if la == j + 1:
                        j, ok = _skip_param_exp_span(s, j, parent_in_double or sub_double)
                    else:
                        rel, ok = _skip_param_exp_span("$" + s[la:], 0, parent_in_double or sub_double)
                        j = la + (rel - 1)
                    if not ok:
                        return n, False
                    continue
            if sc == "`":
                j, ok = _skip_backtick_span(s, j)
                if not ok:
                    return n, False
                continue
        if not sub_single and not sub_double:
            if sc == "{":
                bdepth += 1
            elif sc == "}":
                bdepth -= 1
                if bdepth == 0:
                    return j + 1, True
        j += 1
    return n, False
