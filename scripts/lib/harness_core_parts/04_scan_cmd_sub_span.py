# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _scan_cmd_sub_span(s: str, start_idx: int, is_arith_cmd: bool = False) -> tuple[int, bool, bool]:
    """Return ``(end_idx, ok, saw_mid_pdepth_1)`` for ``$(...)``, ``$((...))``, or ``((...))`` at ``start_idx``."""
    n = len(s)
    if is_arith_cmd:
        is_arith = True
        j = start_idx + 2
        pdepth = 2
    else:
        is_arith = start_idx + 2 < n and s[start_idx + 2] == "("
        j = start_idx + (3 if is_arith else 2)
        pdepth = 2 if is_arith else 1
    saw_mid_pdepth_1 = False
    sub_single = False
    sub_double = False
    sub_ansi_c = False
    sub_esc = False
    sub_at_tok_start = True
    sub_cmd_pos = True
    sub_word_cmd_pos = True
    sub_word_quoted = False
    sub_word: list[str] = []
    sub_expect_arg: Optional[str] = None
    case_stack: list[str] = []
    while j < n and pdepth > 0:
        sc = s[j]
        if sub_esc:
            sub_esc = False
            if not sub_word:
                sub_word_cmd_pos = sub_cmd_pos
            sub_word_quoted = True
            sub_word.append(sc)
            sub_at_tok_start = False
            j += 1
            continue
        if sub_ansi_c:
            if sc == "\\":
                if j + 1 < n:
                    j += 2
                    continue
                return n, False, saw_mid_pdepth_1
            if sc == "'":
                sub_ansi_c = False
            j += 1
            continue
        if sc == "\\" and not sub_single:
            if j + 1 < n and s[j + 1] == "\n":
                j += 2
                continue
            sub_esc = True
            sub_at_tok_start = False
            j += 1
            continue
        if not sub_single and not sub_double and sc == "$" and j + 1 < n and s[j + 1] == "'":
            sub_ansi_c = True
            if not sub_word:
                sub_word_cmd_pos = sub_cmd_pos
            sub_word_quoted = True
            sub_at_tok_start = False
            j += 2
            continue
        if not sub_single and not sub_double and sc == "$" and j + 1 < n and s[j + 1] == '"':
            sub_double = True
            if not sub_word:
                sub_word_cmd_pos = sub_cmd_pos
            sub_word_quoted = True
            sub_at_tok_start = False
            j += 2
            continue
        if sc == "'" and not sub_double:
            sub_single = not sub_single
            if not sub_word:
                sub_word_cmd_pos = sub_cmd_pos
            sub_word_quoted = True
            sub_at_tok_start = False
            j += 1
            continue
        if sc == '"' and not sub_single:
            sub_double = not sub_double
            if not sub_word:
                sub_word_cmd_pos = sub_cmd_pos
            sub_word_quoted = True
            sub_at_tok_start = False
            j += 1
            continue
        if not sub_single:
            if sc == "$" and j + 1 < n:
                la = j + 1
                while la + 1 < n and s[la] == "\\" and s[la + 1] == "\n":
                    la += 2
                if la < n and s[la] == "{":
                    if la == j + 1:
                        j, ok = _skip_param_exp_span(s, j, sub_double)
                    else:
                        rel, ok = _skip_param_exp_span("$" + s[la:], 0, sub_double)
                        j = la + (rel - 1)
                    if not ok:
                        return n, False, saw_mid_pdepth_1
                    sub_at_tok_start = False
                    continue
                if la < n and s[la] == "(":
                    if la == j + 1:
                        j, ok = _skip_cmd_sub_span(s, j)
                    else:
                        rel, ok = _skip_cmd_sub_span("$" + s[la:], 0)
                        j = la + (rel - 1)
                    if not ok:
                        return n, False, saw_mid_pdepth_1
                    sub_at_tok_start = False
                    continue
            if sc == "`":
                j, ok = _skip_backtick_span(s, j)
                if not ok:
                    return n, False, saw_mid_pdepth_1
                sub_at_tok_start = False
                continue
        if not sub_single and not sub_double:
            if sub_at_tok_start and sc == "#":
                nl = s.find("\n", j)
                if nl < 0:
                    return n, False, saw_mid_pdepth_1
                j = nl + 1
                sub_at_tok_start = True
                sub_cmd_pos = True
                sub_word = []
                sub_word_quoted = False
                continue
            if sc in (" ", "\t", "\r", "\n", ";", "&", "|", "(", ")"):
                if sub_word:
                    w = "".join(sub_word)
                    handled_expect = False
                    if not (case_stack and case_stack[-1] in ("wait_subject", "wait_in", "pattern")):
                        if sub_expect_arg == "time_opts":
                            if not sub_word_quoted and w.startswith("-"):
                                sub_cmd_pos = True
                                handled_expect = True
                            else:
                                sub_expect_arg = None
                        elif sub_expect_arg == "repeat_cnt":
                            sub_expect_arg = None
                            sub_cmd_pos = True
                            handled_expect = True
                        elif sub_expect_arg == "coproc_arg":
                            sub_expect_arg = None
                            if not sub_word_quoted and w == "{" :
                                sub_cmd_pos = True
                                handled_expect = True
                    if not handled_expect:
                        if not sub_word_quoted and w == "case" and sub_word_cmd_pos:
                            case_stack.append("wait_subject")
                            sub_cmd_pos = False
                        elif case_stack and case_stack[-1] == "wait_subject":
                            case_stack[-1] = "wait_in"
                            sub_cmd_pos = False
                        elif not sub_word_quoted and w == "in" and case_stack and case_stack[-1] == "wait_in":
                            case_stack[-1] = "pattern"
                            sub_cmd_pos = False
                        elif not sub_word_quoted and w == "esac" and sub_word_cmd_pos and case_stack:
                            case_stack.pop()
                            sub_cmd_pos = False
                        elif not sub_word_quoted and w == "{":
                            sub_cmd_pos = True
                        elif not sub_word_quoted and sub_word_cmd_pos and w == "time":
                            sub_expect_arg = "time_opts"
                            sub_cmd_pos = True
                        elif not sub_word_quoted and sub_word_cmd_pos and w == "repeat":
                            sub_expect_arg = "repeat_cnt"
                            sub_cmd_pos = False
                        elif not sub_word_quoted and sub_word_cmd_pos and w == "coproc":
                            sub_expect_arg = "coproc_arg"
                            sub_cmd_pos = True
                        elif (
                            not sub_word_quoted
                            and sub_word_cmd_pos
                            and (
                                w in ("if", "then", "do", "else", "elif", "while", "until", "noglob", "nocorrect", "!")
                                or re.match(r"^\d*[<>]", w)
                            )
                        ):
                            sub_cmd_pos = True
                        elif "=" in w and sub_word_cmd_pos and w.split("=", 1)[0].rstrip("+").isidentifier():
                            sub_cmd_pos = True
                        else:
                            sub_cmd_pos = False
                    sub_word = []
                    sub_word_quoted = False
                if sc == ";" and j + 1 < n and s[j + 1] in (";", "&"):
                    if case_stack and case_stack[-1] == "body":
                        case_stack[-1] = "pattern"
                if sc in ("\n", ";", "&", "|", "("):
                    sub_cmd_pos = True
                    sub_expect_arg = None
                if sc == "(":
                    if not (case_stack and case_stack[-1] == "pattern"):
                        pdepth += 1
                elif sc == ")":
                    if case_stack and case_stack[-1] == "pattern":
                        case_stack[-1] = "body"
                        sub_cmd_pos = True
                    else:
                        pdepth -= 1
                        if pdepth == 0:
                            if is_arith_cmd and saw_mid_pdepth_1:
                                return j + 1, False, saw_mid_pdepth_1
                            return j + 1, (not case_stack), saw_mid_pdepth_1
                        if is_arith and pdepth == 1 and not (j + 1 < n and s[j + 1] == ")" and not case_stack):
                            saw_mid_pdepth_1 = True
                sub_at_tok_start = True
                j += 1
                continue
            if not sub_word:
                sub_word_cmd_pos = sub_cmd_pos
            sub_word.append(sc)
            sub_at_tok_start = False
        j += 1
    return n, False, saw_mid_pdepth_1


def _skip_cmd_sub_span(s: str, start_idx: int, is_arith_cmd: bool = False) -> tuple[int, bool]:
    """Return ``(end_idx, ok)`` for ``$(...)``, ``$((...))``, or arithmetic ``((...))`` at ``start_idx``."""
    end_idx, ok, _ = _scan_cmd_sub_span(s, start_idx, is_arith_cmd=is_arith_cmd)
    return end_idx, ok


def _advance_shell_expansion(s: str, i: int, in_double: bool) -> Optional[tuple[int, bool]]:
    """Advance past ``$(...)``, ``${...}``, or backtick span at ``s[i]``, or return None."""
    n = len(s)
    c = s[i]
    if c == "$" and i + 1 < n:
        nxt = s[i + 1]
        if nxt == "(":
            return _skip_cmd_sub_span(s, i)
        if nxt == "{":
            return _skip_param_exp_span(s, i, in_double)
    elif c == "`":
        return _skip_backtick_span(s, i)
    return None


_ARITH_PREFIX_STRIP_RE = re.compile(
    r"^(?:!+\s*|\{\s*|function\b\s+[^\s;|&(){}<>]+\s*(?:\(\s*\)\s*)?|time\b(?:\s+(?:-[a-zA-Z]+|--))*\s*|coproc\b(?:\s+[A-Za-z_][A-Za-z0-9_]*)?\s*|repeat\b\s+\S+\s*|(?:if|elif|while|until|then|else|do|for)\b\s*)+"
)


def _tokenize_raw_segments_with_heredocs(cmd_line: str) -> tuple[list[tuple[str, str]], list[tuple[int, str]], bool]:
    """Split a shell command into ``(segment_text, delimiter)`` pairs, seg-indexed unquoted heredoc bodies, and error flag."""
    if not cmd_line:
        return [], [], False
    cmd_line = _strip_shell_line_continuations(cmd_line)

    segments: list[tuple[str, str]] = []
    unquoted_heredoc_bodies: list[tuple[int, str]] = []
    unterminated_heredoc = False
    pending_heredocs: list[tuple[int, str, bool, bool]] = []
    current: list[str] = []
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
            current.append(c)
            escape = False
            at_token_start = False
            i += 1
            continue
        if in_ansi_c:
            current.append(c)
            if c == "\\":
                if i + 1 < n:
                    current.append(cmd_line[i + 1])
                    i += 2
                    continue
            elif c == "'":
                in_ansi_c = False
            at_token_start = False
            i += 1
            continue
        if c == "\\" and not in_single:
            escape = True
            at_token_start = False
            current.append(c)
            i += 1
            continue
        if not in_single and not in_double and c == "$" and i + 1 < n and cmd_line[i + 1] == "'":
            in_ansi_c = True
            at_token_start = False
            current.append("$'")
            i += 2
            continue
        if not in_single and not in_double and c == "$" and i + 1 < n and cmd_line[i + 1] == '"':
            in_double = True
            at_token_start = False
            current.append('$"')
            i += 2
            continue
        if c == "'" and not in_double:
            in_single = not in_single
            at_token_start = False
            current.append(c)
            i += 1
            continue
        if c == '"' and not in_single:
            in_double = not in_double
            at_token_start = False
            current.append(c)
            i += 1
            continue
        if not in_single:
            exp = _advance_shell_expansion(cmd_line, i, in_double)
            if exp is not None:
                end_pos, _ = exp
                current.append(cmd_line[i:end_pos])
                at_token_start = False
                i = end_pos
                continue

        if not in_single and not in_double:
            if c == "#" and at_token_start:
                while i < n and cmd_line[i] != "\n":
                    i += 1
                continue
            if c in (" ", "\t"):
                at_token_start = True
                current.append(c)
                i += 1
                continue
            if c == "(" and i + 1 < n and cmd_line[i + 1] == "(":
                cur_pref = _strip_unquoted_redirections("".join(current)).strip()
                if at_token_start or not cur_pref or _ARITH_PREFIX_STRIP_RE.sub("", cur_pref) == "":
                    end_pos, ok = _skip_cmd_sub_span(cmd_line, i, is_arith_cmd=True)
                    if ok:
                        current.append(cmd_line[i:end_pos])
                        at_token_start = False
                        i = end_pos
                        continue
            if c == "<":
                lt_count, after_lt = _count_redirect_lt(cmd_line, i)
                if lt_count >= 3:
                    current.append("<<<")
                    at_token_start = False
                    i = after_lt
                    continue
                if lt_count == 2:
                    next_i, htext, entry, hbad = _parse_heredoc_spec(cmd_line, i)
                    current.append(htext)
                    if hbad:
                        unterminated_heredoc = True
                    elif entry is not None:
                        pending_heredocs.append((len(segments), *entry))
                    at_token_start = False
                    i = next_i
                    continue
            if c == ";" and i + 2 < n and cmd_line[i + 1] == ";" and cmd_line[i + 2] == "&":
                seg = "".join(current).strip()
                segments.append((seg, ";;&"))
                current = []
                at_token_start = True
                i += 3
                continue
            if (
                (c in ("&", "|", ";") and i + 1 < n and cmd_line[i + 1] == c)
                or (c in ("|", ";") and i + 1 < n and cmd_line[i + 1] == "&")
            ):
                delim = cmd_line[i : i + 2]
                seg = "".join(current).strip()
                segments.append((seg, delim))
                current = []
                at_token_start = True
                i += 2
                continue
            if c == "&" and ((i > 0 and cmd_line[i - 1] in (">", "<")) or (i + 1 < n and cmd_line[i + 1] == ">")):
                at_token_start = False
                current.append(c)
                i += 1
                continue
            if c == "|" and i > 0 and cmd_line[i - 1] == ">":
                at_token_start = False
                current.append(c)
                i += 1
                continue
            if c in (";", "\n", "|", "&", "(", ")"):
                seg = "".join(current).strip()
                segments.append((seg, c))
                current = []
                at_token_start = True
                i += 1
                if c == "\n" and pending_heredocs:
                    i, hbodies, h_unterm = _consume_heredoc_bodies(cmd_line, i, pending_heredocs)
                    if h_unterm:
                        unterminated_heredoc = True
                    unquoted_heredoc_bodies.extend(hbodies)
                continue
        at_token_start = False
        current.append(c)
        i += 1

    tail = "".join(current).strip()
    if tail:
        segments.append((tail, ""))
    if pending_heredocs:
        unterminated_heredoc = True
        pending_heredocs.clear()
    return segments, unquoted_heredoc_bodies, unterminated_heredoc


def _tokenize_raw_segments(cmd_line: str) -> list[tuple[str, str]]:
    """Split a shell command into ``(segment_text, delimiter)`` pairs respecting quotes, comments, and heredocs."""
    return _tokenize_raw_segments_with_heredocs(cmd_line)[0]


_TIME_SHORT_VAL = "of"
_TIME_LONG_VAL = ("--output", "--format")


def _short_flag_needs_next_arg(flag: str, val_chars: str) -> bool:
    """Return True if short flag cluster ``flag`` ends with an option character consuming the next argv token."""
    if not flag.startswith("-") or flag.startswith("--") or len(flag) < 2:
        return False
    for pos, ch in enumerate(flag[1:], start=1):
        if ch in val_chars:
            return pos == len(flag) - 1
    return False
