# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _scan_words_with_expansion(raw_seg: str) -> list[tuple[str, bool, bool, bool, bool, bool]]:
    """Return ``(word, was_quoted, lhs_quoted, has_shell_expansion, has_ansi_c, has_glob_or_brace)`` tuples."""
    words: list[tuple[str, bool, bool, bool, bool, bool]] = []
    buf: list[str] = []
    brace_mask: list[bool] = []
    has_token = False
    was_quoted = False
    lhs_quoted = False
    saw_eq = False
    is_var_assign_lhs = False
    has_expansion = False
    has_ansi_c = False
    has_glob_or_brace = False
    in_single = False
    in_double = False
    escape = False
    i = 0
    n = len(raw_seg)

    def _emit_word() -> None:
        nonlocal buf, brace_mask, has_token, was_quoted, lhs_quoted, saw_eq, is_var_assign_lhs
        nonlocal has_expansion, has_ansi_c, has_glob_or_brace
        raw_word = "".join(buf)
        expanded_words, too_complex = _expand_word_braces(raw_word, brace_mask)
        if too_complex:
            has_glob_or_brace = True
        for ew in expanded_words:
            words.append((ew, was_quoted, lhs_quoted, has_expansion, has_ansi_c, has_glob_or_brace))
        buf = []
        brace_mask = []
        has_token = False
        was_quoted = False
        lhs_quoted = False
        saw_eq = False
        is_var_assign_lhs = False
        has_expansion = False
        has_ansi_c = False
        has_glob_or_brace = False

    while i < n:
        c = raw_seg[i]
        if escape:
            buf.append(c)
            brace_mask.append(False)
            escape = False
            has_token = True
            was_quoted = True
            if not saw_eq:
                lhs_quoted = True
            i += 1
            continue
        if in_double and c == "\\":
            has_token = True
            was_quoted = True
            if i + 1 < n and raw_seg[i + 1] in ("$", "`", '"', "\\"):
                buf.append(raw_seg[i + 1])
                brace_mask.append(False)
                i += 2
            else:
                buf.append("\\")
                brace_mask.append(False)
                i += 1
            continue
        if c == "\\" and not in_single:
            escape = True
            has_token = True
            was_quoted = True
            if not saw_eq:
                lhs_quoted = True
            i += 1
            continue
        if not in_single and not in_double and c == "$" and i + 1 < n and raw_seg[i + 1] == "'":
            decoded_chunk, next_i = _decode_ansi_c_chunk(raw_seg, i)
            has_token = True
            was_quoted = True
            has_ansi_c = True
            if not saw_eq:
                lhs_quoted = True
            for dch in decoded_chunk:
                buf.append(dch)
                brace_mask.append(False)
            i = next_i
            continue
        if not in_single and not in_double and c == "$" and i + 1 < n and raw_seg[i + 1] == '"':
            in_double = True
            has_token = True
            was_quoted = True
            if not saw_eq:
                lhs_quoted = True
            i += 2
            continue
        if c == "'" and not in_double:
            in_single = not in_single
            has_token = True
            was_quoted = True
            if not saw_eq:
                lhs_quoted = True
            i += 1
            continue
        if c == '"' and not in_single:
            in_double = not in_single and not in_double
            has_token = True
            was_quoted = True
            if not saw_eq:
                lhs_quoted = True
            i += 1
            continue
        if not in_single:
            exp = _advance_shell_expansion(raw_seg, i, in_double)
            if exp is not None:
                end_pos, _ = exp
                span = raw_seg[i:end_pos]
                for sch in span:
                    buf.append(sch)
                    brace_mask.append(False)
                has_token = True
                has_expansion = True
                i = end_pos
                continue
        if not in_single and not in_double and c in (" ", "\t", "\r", "\n"):
            if has_token:
                _emit_word()
            i += 1
            continue
        can_brace = not in_single and not in_double and not is_var_assign_lhs
        if not in_single and not in_double:
            if c == "=" and not saw_eq:
                saw_eq = True
                is_var_assign_lhs = (not lhs_quoted) and "".join(buf).rstrip("+").isidentifier()
                can_brace = False
            elif c in ("*", "?"):
                has_glob_or_brace = True
            elif c == "[":
                brk_pos = i + 1
                while brk_pos < n and raw_seg[brk_pos] not in (" ", "\t", "\r", "\n"):
                    if raw_seg[brk_pos] == "]":
                        has_glob_or_brace = True
                        break
                    brk_pos += 1
            elif c == "{" and can_brace and (i == 0 or raw_seg[i - 1] != "$"):
                b_pos = i + 1
                has_brace_sep = False
                while b_pos < n and raw_seg[b_pos] not in (" ", "\t", "\r", "\n"):
                    bc = raw_seg[b_pos]
                    if bc == "," or (bc == "." and b_pos + 1 < n and raw_seg[b_pos + 1] == "."):
                        has_brace_sep = True
                    elif bc == "}" and has_brace_sep:
                        has_glob_or_brace = True
                        break
                    b_pos += 1
        if not in_single and c in ("$", "`"):
            has_expansion = True
        buf.append(c)
        brace_mask.append(can_brace)
        has_token = True
        i += 1
    if has_token:
        _emit_word()
    return words


def _has_unquoted_heredoc(raw_seg: str) -> bool:
    """Return True if ``raw_seg`` contains an unquoted ``<<`` or ``<<<`` redirection operator."""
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
                i += 2 if i + 1 < n else 1
                continue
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
            i += 1
            continue
        if c == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if not in_single:
            exp = _advance_shell_expansion(raw_seg, i, in_double)
            if exp is not None:
                i = exp[0]
                continue
        if not in_single and not in_double and c == "<" and i + 1 < n and raw_seg[i + 1] == "<":
            return True
        i += 1
    return False


def _extract_cmd_substitutions(raw_seg: str, heredoc_mode: bool = False) -> tuple[list[str], bool]:
    """Extract unquoted/double-quoted ``$(...)`` and backtick command substitutions from ``raw_seg``."""
    subs: list[str] = []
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
                i += 2 if i + 1 < n else 1
                continue
            if c == "'":
                in_ansi_c = False
            i += 1
            continue
        if c == "\\" and not in_single:
            if not heredoc_mode or (i + 1 < n and raw_seg[i + 1] in ("$", "`", "\\")):
                escape = True
                i += 1
                continue
        if not heredoc_mode:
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
                i += 1
                continue
            if c == '"' and not in_single:
                in_double = not in_double
                i += 1
                continue
        if not in_single and not heredoc_mode and c == "$" and i + 1 < n and raw_seg[i + 1] == "{":
            end_pos, ok = _skip_param_exp_span(raw_seg, i, in_double)
            if not ok:
                return subs, True
            inner_param = raw_seg[i + 2 : end_pos - 1]
            p_subs, p_bad = _extract_cmd_substitutions(inner_param, heredoc_mode=in_double)
            if p_bad:
                return subs, True
            subs.extend(p_subs)
            i = end_pos
            continue
        if not in_single and c == "$" and i + 1 < n and raw_seg[i + 1] == "(":
            is_arith = i + 2 < n and raw_seg[i + 2] == "("
            end_pos, ok, saw_mid_pdepth_1 = _scan_cmd_sub_span(raw_seg, i)
            if not ok:
                return subs, True
            if is_arith and not saw_mid_pdepth_1:
                inner = raw_seg[i + 3 : end_pos - 2]
                nested, bad = _extract_cmd_substitutions(inner)
                if bad:
                    return subs, True
                subs.extend(nested)
            else:
                inner = raw_seg[i + 2 : end_pos - 1]
                if inner.strip():
                    subs.append(inner)
            i = end_pos
            continue
        if not in_single and c == "`":
            j = i + 1
            buf: list[str] = []
            closed = False
            while j < n:
                bc = raw_seg[j]
                if bc == "\\":
                    if j + 1 < n:
                        nxt = raw_seg[j + 1]
                        if nxt in ("$", "`", "\\") or (in_double and nxt == '"'):
                            buf.append(nxt)
                        else:
                            buf.append("\\" + nxt)
                        j += 2
                        continue
                    return subs, True
                if bc == "`":
                    closed = True
                    break
                buf.append(bc)
                j += 1
            if not closed:
                return subs, True
            inner_bt = "".join(buf)
            if inner_bt.strip():
                subs.append(inner_bt)
            i = j + 1
            continue
        i += 1
    return subs, False


def _expand_url_brace_candidates(candidate: str, max_items: int = 32, depth: int = 0) -> tuple[list[str], bool]:
    """Expand curl ``{a,b}`` URL alternation groups into candidate URLs cleanly."""
    if "{" not in candidate:
        return [candidate], False
    if depth > 4:
        return [], True
    n = len(candidate)
    i = 0
    while i < n:
        if candidate[i] == "{":
            bdepth = 1
            j = i + 1
            commas: list[int] = []
            while j < n and bdepth > 0:
                if candidate[j] == "{":
                    bdepth += 1
                elif candidate[j] == "}":
                    bdepth -= 1
                    if bdepth == 0:
                        break
                elif candidate[j] == "," and bdepth == 1:
                    commas.append(j)
                j += 1
            if bdepth == 0 and commas:
                prefix = candidate[:i]
                suffixes, suf_overflow = _expand_url_brace_candidates(candidate[j + 1 :], max_items, depth + 1)
                if suf_overflow:
                    return [], True
                starts = [i + 1] + [cp + 1 for cp in commas]
                ends = commas + [j]
                out: list[str] = []
                for a_s, a_e in zip(starts, ends):
                    mids, mid_overflow = _expand_url_brace_candidates(candidate[a_s:a_e], max_items, depth + 1)
                    if mid_overflow:
                        return [], True
                    for mid in mids:
                        for suf in suffixes:
                            out.append(prefix + mid + suf)
                            if len(out) > max_items:
                                return out, True
                return out, False
        i += 1
    return [candidate], False


def _curl_single_glob_host_matches_github(candidate: str) -> bool:
    """Return True if a single curl URL candidate with host globs matches ``api.github.com``."""
    after_scheme = candidate.split("://", 1)[1] if "://" in candidate else candidate
    authority = re.split(r"[/?#]", after_scheme, maxsplit=1)[0]
    host_glob = authority.rsplit("@", 1)[-1]
    ipv6_port_m = re.match(r"^(\[[0-9a-fA-F:%]+\]):[^/?#]+$", host_glob)
    if ipv6_port_m:
        host_glob = ipv6_port_m.group(1)
    elif not re.match(r"^\[[0-9a-fA-F:%]+\]$", host_glob):
        host_glob = re.sub(r":[^/?#]+$", "", host_glob)
    host_glob = host_glob.rstrip(".")
    if not host_glob:
        return False
    if "{" not in host_glob and "[" not in host_glob:
        return host_glob.lower() == "api.github.com"
    regex_parts: list[str] = ["^"]
    i = 0
    n = len(host_glob)
    while i < n:
        ch = host_glob[i]
        if ch == "{":
            close = host_glob.find("}", i + 1)
            if close < 0:
                return "github" in host_glob.lower()
            alts = host_glob[i + 1 : close].split(",")
            regex_parts.append("(?:" + "|".join(re.escape(a) for a in alts) + ")")
            i = close + 1
        elif ch == "[":
            close = host_glob.find("]", i + 1)
            if close < 0:
                return "github" in host_glob.lower()
            inner = host_glob[i + 1 : close]
            if ":" in inner:
                inner = inner.split(":", 1)[0]
            if not inner:
                return "github" in host_glob.lower()
            regex_parts.append("[" + inner + "]")
            i = close + 1
        else:
            regex_parts.append(re.escape(ch))
            i += 1
    regex_parts.append("$")
    try:
        return bool(re.match("".join(regex_parts), "api.github.com", re.IGNORECASE))
    except re.error:
        return "github" in host_glob.lower()


def _curl_glob_host_matches_github(candidate: str) -> bool:
    """Return True if a single curl URL candidate with ``{...}``/``[...]`` globs matches ``api.github.com`` or overflows."""
    if "{" not in candidate and "[" not in candidate:
        return False
    cands, overflow = _expand_url_brace_candidates(candidate)
    if overflow:
        return True
    return any(_curl_single_glob_host_matches_github(exp_c) for exp_c in cands)


def _has_github_api_host(tok: str, allow_glob: bool = True) -> bool:
    """Return True if ``tok`` references ``api.github.com`` (case-insensitive, glob/trailing-dot normalized)."""
    candidate = tok
    if tok.startswith("--") and "=" in tok:
        candidate = tok.split("=", 1)[1]
    if allow_glob and ("{" in candidate or "[" in candidate) and _curl_glob_host_matches_github(candidate):
        return True
    normalized = re.sub(r"[{}]", "", candidate) if allow_glob else candidate
    lower = normalized.lower()
    if "api.github.com" not in lower:
        return False
    if "://" in normalized:
        try:
            host = (urllib.parse.urlsplit(normalized).hostname or "").lower().rstrip(".")
        except ValueError:
            return ("github.com" in lower) or _curl_glob_host_matches_github(candidate)
        return host == "api.github.com"
    return bool(re.search(r"(?:^|[@/])api\.github\.com\.?(?:[:/]|$)", lower))


_MAX_URL_FILE_BYTES = 256 * 1024
