# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _is_blocked_git_config_key(raw_key: str) -> bool:
    """Return True if git config key disables hooks, adds aliases, injects includes, or runs external commands."""
    key = raw_key.split("=", 1)[0].strip().lower()
    return (
        key.startswith("alias.")
        or key.startswith("pager.")
        or key == "core.hookspath"
        or key.startswith("core.hookspath.")
        or key == "push.default"
        or key
        in (
            "core.fsmonitor",
            "core.sshcommand",
            "core.gitproxy",
            "core.pager",
            "core.editor",
            "core.askpass",
            "core.alternaterefscommand",
            "diff.external",
            "sequence.editor",
            "credential.helper",
            "include.path",
            "protocol.allow",
            "protocol.ext.allow",
            "gpg.program",
        )
        or (key.startswith("includeif.") and key.endswith(".path"))
        or (key.startswith("credential.") and key.endswith(".helper"))
        or (key.startswith("filter.") and (key.endswith(".clean") or key.endswith(".smudge") or key.endswith(".process")))
        or (
            key.startswith("remote.")
            and (key.endswith(".uploadpack") or key.endswith(".receivepack") or key.endswith(".push") or key.endswith(".mirror"))
        )
        or (key.startswith("branch.") and key.endswith(".merge"))
        or (key.startswith("gpg.") and key.endswith(".program"))
        or (key.startswith("diff.") and (key.endswith(".textconv") or key.endswith(".command")))
        or (key.startswith("merge.") and key.endswith(".driver"))
        or ((key.startswith("difftool.") or key.startswith("mergetool.")) and (key.endswith(".cmd") or key.endswith(".path")))
        or (key.startswith("submodule.") and key.endswith(".update"))
    )


def _is_zsh_shinstdin_opt(raw_opt: str, enabled: bool) -> bool:
    """Return True if Zsh option name resolves to ``shinstdin`` enabled state."""
    norm = re.sub(r"[-_]", "", raw_opt.strip().lower())
    while norm.startswith("no") and len(norm) > 2:
        norm = norm[2:]
        enabled = not enabled
    return enabled and norm == "shinstdin"


def _inspect_shell_invocation_detailed(tokens: list[str]) -> tuple[Optional[str], Optional[str], bool, bool, Optional[str]]:
    """Return ``(c_payload, script_operand, forces_stdin_flag, is_info_only, startup_flag)`` for shell invocations."""
    if not tokens:
        return None, None, False, False, None
    exe = os.path.basename(tokens[0])
    if exe not in _SHELL_C_EXES:
        return None, None, False, False, None
    i = 1
    n = len(tokens)
    is_info_only = False
    if exe == "fish":
        fish_payloads: list[str] = []
        fish_val_flags = ("-d", "--debug", "-o", "--debug-output", "-f", "--features", "-p", "--profile", "--profile-startup")
        fish_val_eq = ("--debug=", "--debug-output=", "--features=", "--profile=", "--profile-startup=")
        has_empty_payload = False
        saw_c = False
        script_op: Optional[str] = None
        while i < n:
            tok = tokens[i]
            if saw_c:
                if tok == "--":
                    i += 1
                    pos_cmd = tokens[i] if i < n else ""
                    if not pos_cmd.strip():
                        has_empty_payload = True
                    fish_payloads.append(pos_cmd)
                    saw_c = False
                    break
                if not tok.strip():
                    has_empty_payload = True
                fish_payloads.append(tok)
                saw_c = False
                i += 1
                continue
            if tok in ("--", "-"):
                if tok == "-":
                    script_op = "-"
                i += 1
                if i < n and script_op is None:
                    script_op = tokens[i]
                break
            if tok in ("--version", "--help"):
                is_info_only = True
                i += 1
                continue
            if tok.startswith(("--command=", "--init-command=")):
                val = tok.split("=", 1)[1]
                if not val.strip():
                    has_empty_payload = True
                fish_payloads.append(val)
                i += 1
                continue
            if tok in ("--command", "--init-command"):
                val = tokens[i + 1] if i + 1 < n else ""
                if not val.strip():
                    has_empty_payload = True
                fish_payloads.append(val)
                i += 2
                continue
            if tok in fish_val_flags:
                i += 2
                continue
            if tok.startswith(fish_val_eq):
                i += 1
                continue
            if tok.startswith("--"):
                i += 1
                continue
            if tok.startswith("-") and len(tok) > 1:
                flags = tok[1:]
                step = 1
                for pos, ch in enumerate(flags):
                    rem = flags[pos + 1 :]
                    if ch == "C":
                        if rem:
                            val = rem
                        else:
                            val = tokens[i + 1] if i + 1 < n else ""
                            step = 2
                        if not val.strip():
                            has_empty_payload = True
                        fish_payloads.append(val)
                        break
                    if ch == "c":
                        if rem:
                            if not rem.strip():
                                has_empty_payload = True
                            fish_payloads.append(rem)
                            break
                        saw_c = True
                    elif ch in ("d", "o", "f", "p"):
                        if not rem:
                            step = 2
                        break
                i += step
                continue
            script_op = tok
            break
        if saw_c and not fish_payloads:
            return "", None, False, False, None
        if has_empty_payload and not any(p.strip() for p in fish_payloads):
            return "", None, False, False, None
        if fish_payloads:
            return ("; ".join(p for p in fish_payloads if p.strip()) or ""), None, False, False, None
        return None, script_op, (script_op == "-"), is_info_only, None

    saw_c = False
    forces_stdin = False
    script_op = None
    startup_flag: Optional[str] = None
    inline_o_shell = exe in ("zsh", "ksh", "mksh", "ash")
    immediate_c_shell = exe in ("csh", "tcsh")
    while i < n:
        tok = tokens[i]
        if immediate_c_shell and saw_c:
            return tok, None, forces_stdin, False, startup_flag
        if tok in ("--", "-") or (exe == "zsh" and tok == "-b"):
            if tok == "-":
                forces_stdin = True
                script_op = "-"
            i += 1
            if saw_c:
                return (tokens[i] if i < n else ""), None, forces_stdin, False, startup_flag
            if i < n and script_op is None:
                script_op = tokens[i]
            return None, script_op, forces_stdin, is_info_only, startup_flag
        if tok in ("--version", "--help"):
            is_info_only = True
            i += 1
            continue
        if exe == "zsh" and tok.startswith("--") and _is_zsh_shinstdin_opt(tok[2:], True):
            forces_stdin = True
            i += 1
            continue
        if tok in ("--rcfile", "--init-file"):
            startup_flag = tok
            i += 2
            continue
        if tok.startswith(("--rcfile=", "--init-file=")):
            startup_flag = tok.split("=", 1)[0]
            i += 1
            continue
        if tok.startswith("--"):
            i += 1
            continue
        if tok.startswith(("+", "-")) and len(tok) > 1:
            is_minus = tok.startswith("-")
            flags = tok[1:]
            extra = 0
            stop_opts = False
            for pos, ch in enumerate(flags):
                if is_minus and ch == "c":
                    saw_c = True
                elif is_minus and ch == "s":
                    forces_stdin = True
                elif exe == "tcsh" and is_minus and ch == "t":
                    forces_stdin = True
                elif exe == "zsh" and is_minus and ch == "b":
                    stop_opts = True
                elif ch in ("o", "O"):
                    if inline_o_shell:
                        rem_opt = flags[pos + 1 :]
                        opt_name = rem_opt if rem_opt else (tokens[i + 1] if i + 1 < n else "")
                        if exe == "zsh" and ch == "o" and _is_zsh_shinstdin_opt(opt_name, is_minus):
                            forces_stdin = True
                        if pos == len(flags) - 1:
                            extra += 1
                        break
                    extra += 1
            i += 1 + extra
            if stop_opts:
                if saw_c:
                    return (tokens[i] if i < n else ""), None, forces_stdin, False, startup_flag
                if i < n and script_op is None:
                    script_op = tokens[i]
                return None, script_op, forces_stdin, is_info_only, startup_flag
            continue
        if saw_c:
            return tok, None, forces_stdin, False, startup_flag
        script_op = tok
        return None, script_op, forces_stdin, is_info_only, startup_flag
    if saw_c:
        return "", None, forces_stdin, False, startup_flag
    return None, script_op, forces_stdin, is_info_only, startup_flag


def _extract_shell_c_payload(tokens: list[str]) -> Optional[str]:
    """Return payload string for shell ``-c`` (and ``fish -C``/``--command``/``--init-command``) invocations."""
    return _inspect_shell_invocation_detailed(tokens)[0]


def _decode_ansi_c_chunk(s: str, start_idx: int) -> tuple[str, int]:
    """Decode a Bash ``$'...'`` ANSI-C literal starting at ``start_idx``; return ``(decoded, next_idx)``."""
    out: list[str] = []
    i = start_idx + 2
    n = len(s)
    simple_esc = {
        "a": "\a",
        "b": "\b",
        "e": "\x1b",
        "E": "\x1b",
        "f": "\f",
        "n": "\n",
        "r": "\r",
        "t": "\t",
        "v": "\v",
        "\\": "\\",
        "'": "'",
        '"': '"',
        "?": "?",
    }
    while i < n:
        c = s[i]
        if c == "'":
            return "".join(out), i + 1
        if c == "\\":
            i += 1
            if i >= n:
                return "".join(out), n
            ec = s[i]
            if ec in simple_esc:
                out.append(simple_esc[ec])
                i += 1
            elif ec == "x":
                j = i + 1
                while j < n and j < i + 3 and s[j] in "0123456789abcdefABCDEF":
                    j += 1
                if j > i + 1:
                    out.append(chr(int(s[i + 1 : j], 16)))
                    i = j
                else:
                    out.append("\\x")
                    i += 1
            elif ec in "01234567":
                j = i
                while j < n and j < i + 3 and s[j] in "01234567":
                    j += 1
                out.append(chr(int(s[i:j], 8) % 256))
                i = j
            elif ec in ("u", "U"):
                max_d = 4 if ec == "u" else 8
                j = i + 1
                while j < n and j < i + 1 + max_d and s[j] in "0123456789abcdefABCDEF":
                    j += 1
                if j > i + 1:
                    val = int(s[i + 1 : j], 16)
                    if val <= 0x10FFFF:
                        out.append(chr(val))
                    i = j
                else:
                    out.append("\\" + ec)
                    i += 1
            elif ec == "c":
                if i + 1 < n:
                    ctrl_ch = s[i + 1]
                    if ctrl_ch == "\\" and i + 2 < n and s[i + 2] == "\\":
                        i += 3
                        out.append(chr(ord("\\") & 0x1F))
                    else:
                        i += 2
                        out.append(chr(127 if ctrl_ch == "?" else (ord(ctrl_ch.upper()) & 0x1F)))
                else:
                    return "".join(out), n
            else:
                out.append("\\" + ec)
                i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out), n


def _expand_word_braces(word: str, brace_mask: list[bool], max_items: int = 32, depth: int = 0) -> tuple[list[str], bool]:
    """Expand bounded static unquoted Bash brace expressions; return ``(expanded_words, too_complex)``."""
    if depth > 4:
        return [word], True
    n = len(word)
    k = 0
    while k < n:
        if word[k] == "{" and brace_mask[k]:
            bdepth = 1
            j = k + 1
            commas: list[int] = []
            while j < n and bdepth > 0:
                if brace_mask[j]:
                    if word[j] == "{":
                        bdepth += 1
                    elif word[j] == "}":
                        bdepth -= 1
                        if bdepth == 0:
                            break
                    elif word[j] == "," and bdepth == 1:
                        commas.append(j)
                j += 1
            if bdepth != 0:
                k += 1
                continue
            alt_slices: Optional[list[tuple[int, int]]] = None
            seq_items: Optional[list[str]] = None
            if commas:
                starts = [k + 1] + [cp + 1 for cp in commas]
                ends = commas + [j]
                alt_slices = list(zip(starts, ends))
            else:
                inner = word[k + 1 : j]
                m_seq = re.match(r"^(?:(-?\d+)\.\.(-?\d+)|([A-Za-z])\.\.([A-Za-z]))$", inner)
                if m_seq and all(brace_mask[p] for p in range(k + 1, j)):
                    if m_seq.group(1) is not None:
                        s_i, e_i = int(m_seq.group(1)), int(m_seq.group(2))
                        step = 1 if e_i >= s_i else -1
                        if abs(e_i - s_i) + 1 > max_items:
                            return [word], True
                        seq_items = [str(v) for v in range(s_i, e_i + step, step)]
                    else:
                        s_c, e_c = ord(m_seq.group(3)), ord(m_seq.group(4))
                        step = 1 if e_c >= s_c else -1
                        if abs(e_c - s_c) + 1 > max_items:
                            return [word], True
                        seq_items = [chr(v) for v in range(s_c, e_c + step, step)]
                elif ".." in inner:
                    return [word], True
            if alt_slices is not None or seq_items is not None:
                prefix = word[:k]
                suf_expanded, suf_complex = _expand_word_braces(word[j + 1 :], brace_mask[j + 1 :], max_items, depth + 1)
                if suf_complex:
                    return [word], True
                mid_items: list[str] = []
                if alt_slices is not None:
                    for a_s, a_e in alt_slices:
                        sub_ex, sub_cx = _expand_word_braces(word[a_s:a_e], brace_mask[a_s:a_e], max_items, depth + 1)
                        if sub_cx:
                            return [word], True
                        mid_items.extend(sub_ex)
                        if len(mid_items) > max_items:
                            return [word], True
                else:
                    mid_items = seq_items or []
                out: list[str] = []
                for m_item in mid_items:
                    for suf in suf_expanded:
                        out.append(prefix + m_item + suf)
                        if len(out) > max_items:
                            return [word], True
                return out, False
        k += 1
    return [word], False
