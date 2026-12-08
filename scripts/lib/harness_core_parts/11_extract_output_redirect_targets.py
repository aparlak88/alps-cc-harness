# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _extract_output_redirect_targets(raw_seg: str, cwds: Optional[list[Path]]) -> set[str]:
    """Return resolved realpaths of targets of unquoted output redirections (``>``, ``>>``, ``>|``, ``&>``, ``&>>``, ``>&file``)."""
    if ">" not in raw_seg:
        return set()
    targets: set[str] = set()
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
        if not in_single and not in_double and c == ">":
            if i + 1 < n and raw_seg[i + 1] == "(":
                i += 1
                continue
            op_len = 2 if raw_seg.startswith((">>", ">|", ">&"), i) else 1
            j = i + op_len
            while j < n and raw_seg[j] in (" ", "\t"):
                j += 1
            buf: list[str] = []
            ts = td = te = False
            while j < n:
                tc = raw_seg[j]
                if te:
                    buf.append(tc)
                    te = False
                    j += 1
                    continue
                if tc == "\\" and not ts:
                    te = True
                    j += 1
                    continue
                if not ts and not td and tc == "$" and j + 1 < n and raw_seg[j + 1] == "'":
                    decoded_t, j = _decode_ansi_c_chunk(raw_seg, j)
                    buf.append(decoded_t)
                    continue
                if not ts and not td and tc == "$" and j + 1 < n and raw_seg[j + 1] == '"':
                    td = True
                    j += 2
                    continue
                if tc == "'" and not td:
                    ts = not ts
                    j += 1
                    continue
                if tc == '"' and not ts:
                    td = not td
                    j += 1
                    continue
                if not ts:
                    t_exp = _advance_shell_expansion(raw_seg, j, td)
                    if t_exp is not None:
                        buf.append(raw_seg[j : t_exp[0]])
                        j = t_exp[0]
                        continue
                if not ts and not td and tc in (" ", "\t", "\r", "\n", "<", ">"):
                    break
                buf.append(tc)
                j += 1
            raw_target = "".join(buf)
            op = raw_seg[i : i + op_len]
            is_fd_dup = op.endswith("&") and (raw_target == "-" or raw_target.isdigit() or (i > 0 and raw_seg[i - 1].isdigit()))
            if raw_target and not is_fd_dup:
                if any(ch in raw_target for ch in ("$", "`", "*", "?", "[")):
                    targets.add("*")
                exp_p = os.path.expanduser(raw_target)
                paths = [Path(exp_p)] if os.path.isabs(exp_p) else [c / exp_p for c in (cwds or [Path(".")])]
                for p in paths:
                    try:
                        targets.add(os.path.realpath(str(p)))
                    except OSError:
                        targets.add(str(p))
            i = j
            continue
        i += 1
    return targets


def _inspect_url_file(
    raw_path: str,
    cwds: Optional[list[Path]],
    in_piped_stdin: bool,
    raw_seg: str,
    written_targets: Optional[set[str]] = None,
    depth: int = 0,
    seen: Optional[set[str]] = None,
    is_curl_cfg: bool = False,
    cfg_state: Optional[dict[str, bool]] = None,
) -> tuple[bool, bool]:
    """Return ``(targets_github, uninspectable)`` safely with regular-file, size, and nested-config checks."""
    if (
        depth > 3
        or not raw_path
        or raw_path == "-"
        or "<(" in raw_path
        or in_piped_stdin
        or _has_unquoted_heredoc(raw_seg)
        or (written_targets and "*" in written_targets)
    ):
        return False, True
    expanded = os.path.expanduser(raw_path)
    candidates = [Path(expanded)] if os.path.isabs(expanded) else [c / expanded for c in (cwds or [Path(".")])]
    seen_set = seen if seen is not None else set()
    found_readable = False
    for cand in candidates:
        try:
            cand_real = os.path.realpath(str(cand))
        except OSError:
            cand_real = str(cand)
        if written_targets and cand_real in written_targets:
            return False, True
        if cand_real in seen_set:
            continue
        try:
            fd = os.open(str(cand), os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        except OSError:
            continue
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_URL_FILE_BYTES:
                return False, True
            chunks: list[bytes] = []
            total = 0
            while total <= _MAX_URL_FILE_BYTES:
                chunk = os.read(fd, min(65536, _MAX_URL_FILE_BYTES - total + 1))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            if total > _MAX_URL_FILE_BYTES:
                return False, True
            text = b"".join(chunks).decode("utf-8", errors="replace")
        except OSError:
            continue
        finally:
            os.close(fd)

        found_readable = True
        unesc_lines: list[str] = []
        for ln in text.splitlines():
            if ln.lstrip().startswith("#"):
                continue
            unesc_lines.append(
                re.sub(
                    r"'[^']*'|\"((?:[^\"\\]|\\.)*(?:\\(?=$))?)(?:\"|$)",
                    lambda m: m.group(0) if m.group(1) is None else ('"' + re.sub(r"\\(.|$)", r"\1", m.group(1)) + '"'),
                    ln,
                )
            )
        unescaped_text = "\n".join(unesc_lines)
        for scan_text in (text, unescaped_text):
            low = scan_text.lower()
            if "api.github.com" in low or "github.com" in low:
                return True, False
            for word in re.split(r"""[\s"']+""", scan_text):
                cleaned_word = re.sub(r"^-*(?:url|expand[-_]?url)\s*[:=]\s*", "", word, flags=re.IGNORECASE)
                if word and (_has_github_api_host(word) or (cleaned_word and _has_github_api_host(cleaned_word))):
                    return True, False
        if is_curl_cfg:
            next_seen = seen_set | {cand_real}
            for line in text.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                low_line = stripped.lower()
                raw_key = re.split(r"[\s=:]+", stripped, maxsplit=1)[0]
                dir_key = raw_key.lower().lstrip("-")
                norm_wkey = dir_key.replace("-", "").replace("_", "")
                if dir_key == "variable" or dir_key.startswith("expand-") or (norm_wkey.startswith("expand") and norm_wkey != "expand"):
                    return False, True
                curl_other_val_short = frozenset("AbcCDeEHmoPQrtUuwxyYz")
                if raw_key.startswith("-") and not raw_key.startswith("--") and len(raw_key) >= 2:
                    for pos, sc in enumerate(raw_key[1:]):
                        rem = raw_key[1 + pos + 1 :]
                        if sc in ("d", "F", "T"):
                            if cfg_state is not None:
                                cfg_state["has_write"] = True
                            break
                        elif sc == "X":
                            req_raw = rem
                            if not req_raw:
                                m_val = re.split(r"[\s=:]+", stripped, maxsplit=1)
                                req_raw = m_val[1] if len(m_val) > 1 else ""
                            req_m = req_raw.strip("\"' ").upper()
                            if cfg_state is not None and req_m and req_m not in ("GET", "HEAD"):
                                cfg_state["has_write"] = True
                            break
                        elif sc == "K":
                            cfg_arg = rem
                            if not cfg_arg:
                                m_val = re.split(r"[\s=:]+", stripped, maxsplit=1)
                                cfg_arg = m_val[1] if len(m_val) > 1 else ""
                            try:
                                cfg_parts = shlex.split(cfg_arg.strip())
                                cfg_val = cfg_parts[0] if cfg_parts else ""
                            except ValueError:
                                return False, True
                            if not cfg_val:
                                return False, True
                            nested_cwds = _dedup_paths(list(cwds or []) + [cand.parent])
                            sub_gh, sub_uninsp = _inspect_url_file(
                                cfg_val,
                                nested_cwds,
                                False,
                                "",
                                written_targets,
                                depth + 1,
                                next_seen,
                                is_curl_cfg=True,
                                cfg_state=cfg_state,
                            )
                            if sub_gh or sub_uninsp:
                                return sub_gh, sub_uninsp
                            break
                        elif sc in curl_other_val_short:
                            break
                if cfg_state is not None and not (raw_key.startswith("-") and not raw_key.startswith("--") and len(raw_key) >= 2):
                    if norm_wkey in (
                        "data",
                        "dataraw",
                        "databinary",
                        "dataascii",
                        "dataurlencode",
                        "form",
                        "formstring",
                        "json",
                        "uploadfile",
                        "expanddata",
                        "expanddataraw",
                        "expanddatabinary",
                        "expanddataascii",
                        "expanddataurlencode",
                        "expandjson",
                        "expandform",
                        "expandformstring",
                        "postdata",
                        "postfile",
                        "bodydata",
                        "bodyfile",
                        "input",
                        "inputfile",
                    ):
                        cfg_state["has_write"] = True
                        if norm_wkey in ("input", "inputfile"):
                            m_val = re.split(r"[\s=:]+", stripped, maxsplit=1)
                            if len(m_val) > 1 and m_val[1].strip():
                                try:
                                    inp_parts = shlex.split(m_val[1].strip())
                                    if inp_parts:
                                        cfg_state.setdefault("input_files", []).append(inp_parts[0])
                                except ValueError:
                                    return False, True
                    elif norm_wkey in ("request", "x", "method"):
                        m_val = re.split(r"[\s=:]+", stripped, maxsplit=1)
                        req_m = m_val[1].strip("\"' ").upper() if len(m_val) > 1 else ""
                        if req_m and req_m not in ("GET", "HEAD"):
                            cfg_state["has_write"] = True
                m = re.match(r"^(?:config|--config)\s*(?:=|:|\s)\s*(.+)$", stripped)
                if m:
                    nested_raw = m.group(1).strip()
                    try:
                        nested_parts = shlex.split(nested_raw)
                        nested_val = nested_parts[0] if nested_parts else ""
                    except ValueError:
                        return False, True
                    nested_cwds = _dedup_paths(list(cwds or []) + [cand.parent])
                    sub_gh, sub_uninsp = _inspect_url_file(
                        nested_val,
                        nested_cwds,
                        False,
                        "",
                        written_targets,
                        depth + 1,
                        next_seen,
                        is_curl_cfg=True,
                        cfg_state=cfg_state,
                    )
                    if sub_gh or sub_uninsp:
                        return sub_gh, sub_uninsp
    return False, (not found_readable)


_GUARDED_BRACE_CMDS = _SHELL_C_EXES | frozenset(
    (
        "source",
        ".",
        "eval",
        "trap",
        "alias",
        "export",
        "declare",
        "typeset",
        "readonly",
        "local",
        "let",
        "printf",
        "read",
        "xargs",
        "git",
        "gh",
        "curl",
        "wget",
        "cd",
        "pushd",
        "popd",
        "adb",
        "simctl",
        "xcrun",
        "npm",
        "pnpm",
        "yarn",
        "uv",
        "cargo",
        "dotnet",
        "env",
        "sudo",
        "nice",
        "time",
        "exec",
        "command",
        "builtin",
        "nohup",
    )
)


def _is_fd_or_stdin_script_path(raw_path: str) -> bool:
    """Return True if ``raw_path`` points to stdin or any ``/dev/fd/<N>`` / ``/proc/.../fd/<N>`` descriptor (or glob thereof)."""
    if raw_path == "-":
        return True
    norm = re.sub(r"^/+", "/", os.path.normpath(raw_path))
    if any(ch in norm for ch in ("*", "?", "[")) and (
        norm.startswith(("/dev/", "/proc/"))
        or any(
            fnmatch.fnmatchcase(c, norm)
            for c in ("/dev/stdin", "/dev/fd/0", "/dev/fd/3", "/proc/self/fd/0", "/proc/thread-self/fd/0", "/proc/1/fd/0")
        )
    ):
        return True
    return bool(
        norm == "/dev/stdin"
        or re.match(r"^/dev/fd/\d+$", norm)
        or re.match(r"^/proc/(?:self|thread-self|\d+)/fd/\d+$", norm)
    )
