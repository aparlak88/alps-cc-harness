"""Declarative POSIX/Bash shell, virtual-cd, git, and GitHub API security parser.
Security boundary: hard OS/git enforcement is anchored by the installed git reference-transaction hook,
isolated process-only reading of .harness/secrets.env, and server-side branch protection / gh credentials;
this parser provides deterministic defense-in-depth across shell syntax, wrappers, git options, and inline scripts."""
from __future__ import annotations
from dataclasses import dataclass, field
import os, re, stat, urllib.parse  # noqa: E401
from pathlib import Path
from typing import Any, Mapping, Optional
MAX_SHELL_C_DEPTH, MAX_ENV_SPLIT_DEPTH, MAX_BRACE_EXPANSIONS, MAX_CONFIG_FILE_BYTES = 3, 3, 16, 65536; SHELL_BINARIES: frozenset[str] = frozenset(("sh", "bash", "zsh", "dash", "ksh", "ksh93", "mksh", "lksh", "oksh", "pdksh", "fish", "csh", "tcsh", "ash", "yash")); GIT_ENV_EXACT: frozenset[str] = frozenset(("GIT_CONFIG", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_EXTERNAL_DIFF", "GIT_SSH", "GIT_SSH_COMMAND", "GIT_PROXY_COMMAND", "GIT_ASKPASS", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR", "GIT_PAGER", "GIT_EXEC_PATH", "GIT_TEMPLATE_DIR", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_OBJECT_DIRECTORY", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "_HARNESS_REF_TX_BUFFERED", "_HARNESS_REF_TX_INPUT", "_ACH_REF_TX_BUFFERED", "_ACH_REF_TX_INPUT")); SHELL_HIJACK_ENV_EXACT: frozenset[str] = frozenset(("HOME", "XDG_CONFIG_HOME", "XDG_CONFIG_DIRS", "BASH_ENV", "ENV", "PS4", "PROMPT_COMMAND", "BASHOPTS", "SHELLOPTS", "FPATH", "ZDOTDIR", "CDPATH", "GLOBIGNORE", "PERL5OPT", "PYTHONINSPECT", "LD_PRELOAD", "DYLD_INSERT_LIBRARIES", "CURL_HOME", "WGETRC", "GH_CONFIG_DIR")); EXEC_WRAPPER_BINS: frozenset[str] = frozenset(("timeout", "gtimeout", "caffeinate", "arch", "xcrun", "stdbuf", "setsid", "ionice", "taskset", "chrt", "flock", "unbuffer", "doas", "chroot", "script", "npx", "bunx", "uvx", "uv", "npm", "pnpm", "yarn", "bun"))
PURE_READ_BINS: frozenset[str] = frozenset(("cat", "head", "tail", "less", "more", "nl", "od", "xxd", "hexdump", "strings", "base64", "shasum", "sha256sum", "md5", "awk", "jq", "grep", "egrep", "fgrep", "rg", "sort", "cut", "tac", "diff", "comm", "paste", "join", "tr", "rev", "fold", "fmt", "pr", "wc", "ls", "stat", "file", "du", "df", "readlink", "realpath", "find")); TREE_ARCHIVE_BINS: frozenset[str] = frozenset(("tar", "zip", "unzip", "gzip", "bzip2", "xz", "rsync", "scp")); XARGS_RESTRICTED_BINS: frozenset[str] = frozenset(("git", "gh", "curl", "wget", "adb", "xcrun", "simctl", "npm", "pnpm", "yarn", "bun", "uv", "pip", "pip3", "cargo", "dotnet", "python", "python3", "node", "ruby", "php", "lua", "rm", "mv", "cp", "unlink", "rmdir", "tee", "sed", "perl", "chmod", "chown", "chgrp", "ln", "dd", "truncate", "touch", "install", "patch", "vim", "vi", "nano", "ed", "ex", "find", "parallel", "sem", "expect", "osascript", "open", "harness.py", "harness_core.py", "env", "sudo", "nohup", "exec", "command", "nice", "time", "xargs", "eval", "source", ".", *SHELL_BINARIES, *EXEC_WRAPPER_BINS, *(PURE_READ_BINS - frozenset(("ls", "wc", "stat", "file", "basename", "dirname"))), *TREE_ARCHIVE_BINS))
NON_WRAPPER_BINS: frozenset[str] = frozenset(("echo", "printf", "which", "whereis", "whence", "type", "man", "help", "true", "false", ":", "test", "[", "[[", "expr", "basename", "dirname", "realpath", "readlink", "ls", "stat", "file", "wc", "cd", "pwd", "export", "declare", "typeset", "local", "readonly", "nameref", "unset", "set", "read", "trap", "alias", "unalias", "mapfile", "readarray", "let", "source", ".", "mkdir", "impeccable", "go", "swift", "gradle", "gradlew", "xcodebuild", "pytest", "py.test", "stamp-gate.sh", "harness-doctor.sh", "git", "gh", "curl", "wget", "adb", "simctl", "pip", "pip3", "cargo", "dotnet", "python", "python3", "node", "ruby", "rm", "mv", "cp", "unlink", "rmdir", "tee", "sed", "perl", "chmod", "chown", "chgrp", "ln", "dd", "truncate", "touch", "install", "patch", "vim", "vi", "nano", "ed", "ex", "find", "xargs", "harness.py", "harness_core.py", "env", "sudo", "nohup", "exec", "command", "nice", "time", "eval", *SHELL_BINARIES, *EXEC_WRAPPER_BINS, *PURE_READ_BINS, *TREE_ARCHIVE_BINS))
GIT_SENSITIVE_SECTIONS: frozenset[str] = frozenset(("core", "alias", "url", "include", "includeif", "pager", "remote", "branch", "push", "filter", "credential", "protocol", "gpg", "diff", "difftool", "merge", "mergetool", "submodule", "sequence")); GIT_DANGEROUS_EXACT: frozenset[str] = frozenset(("core.hookspath", "core.fsmonitor", "core.sshcommand", "core.gitproxy", "core.pager", "core.editor", "core.askpass", "core.alternaterefscommand", "include.path", "sequence.editor", "push.default", "protocol.allow", "diff.external", "gpg.program", "credential.helper")); GIT_DANGEROUS_SEC_VARS: dict[str, frozenset[str]] = {"protocol": frozenset(("allow",)), "credential": frozenset(("helper",)), "gpg": frozenset(("program",)), "filter": frozenset(("clean", "smudge", "process")), "diff": frozenset(("command", "textconv")), "difftool": frozenset(("cmd", "path")), "mergetool": frozenset(("cmd", "path")), "merge": frozenset(("driver",)), "submodule": frozenset(("update",)), "remote": frozenset(("uploadpack", "receivepack", "push", "mirror", "url", "fetch"))}; CURL_ARG_SHORT, CURL_NOARG_SHORT, WGET_ARG_SHORT = frozenset("ABCDEFHKmMoPQrRtTuUwWxXyYzd"), frozenset("sSLkiIvfgGNOJaln012346q"), frozenset("iUOPoatTwDe")
CURL_ARG_LONG: frozenset[str] = frozenset(("--request", "--data", "--data-raw", "--data-binary", "--data-ascii", "--data-urlencode", "--form", "--form-string", "--upload-file", "--config", "--user-agent", "--header", "--proxy", "--noproxy", "--output", "--user", "--referer", "--cookie", "--cookie-jar", "--quote", "--max-time", "--connect-timeout", "--retry", "--write-out", "--cacert", "--capath", "--cert", "--key", "--resolve", "--connect-to", "--interface", "--oauth2-bearer", "--variable", "--expand-url", "--expand-data", "--expand-request", "--expand-header", "--expand-config")); WGET_ARG_LONG: frozenset[str] = frozenset(("--method", "--post-data", "--post-file", "--body-data", "--body-file", "--input-file", "--config", "--execute", "--user-agent", "--header", "--referer", "--output-document", "--output-file", "--directory-prefix", "--tries", "--timeout", "--wait", "--exclude-domains", "--domains", "--accept", "--reject", "--load-cookies", "--save-cookies")); _ANSI_ESC_RE = re.compile(r"\\(x[0-9a-fA-F]{1,2}|[0-7]{1,3}|u[0-9a-fA-F]{1,4}|U[0-9a-fA-F]{1,8}|c.|.)"); _SIMPLE_ESC = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}; _REDIR_BASE_OPS: frozenset[str] = frozenset(("<", ">", ">>", ">|", "&>", "&>>", "<<", "<<-", "<<<", "<>", ">&", "<&"))
# Inline interpreter code that can create, replace or link a file. Anything matching turns quoted protected paths into write touches.
INLINE_WRITE_RE = re.compile(r"write|unlink|remove|rmtree|replace|rename|chmod|chown|truncate|copy|link|move|\bmv\b|\bcp\b|dump|save|put|touch|utime|mkdir|makedirs|sendfile|tofile|os\.open|fdopen|\bO_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)\b|['\"][wax+]{1,2}b?['\"]", re.IGNORECASE)
SED_WRITE_RE = re.compile(r"(?:^|[;\n{}])\s*(?:[0-9$,]+|/[^/\n]*/)?\s*!?\s*[wW]\s*([^\n;}]+)|s(.)(?:\\.|(?!\2).)*\2(?:\\.|(?!\2).)*\2[gpIiMme0-9]*w\s*([^\n;}]+)")
class ShellSecurityError(ValueError):
    """Raised when a shell, git, or HTTP API command violates deterministic security rules."""
@dataclass
class RedirectOp:
    op: str; target: str; fd: Optional[int] = None; has_dynamic: bool = False; csubs: tuple[str, ...] = ()  # noqa: E702
@dataclass
class FileTouch:
    op: str; raw_target: str; resolved_paths: tuple[Path, ...]; has_glob: bool = False; has_dynamic: bool = False  # noqa: E702
@dataclass
class ParsedSegment:
    argv: list[str]; raw_argv: list[str]; cwd: Path; candidate_cwds: tuple[Path, ...]  # noqa: E702
    effective_env: dict[str, str] = field(default_factory=dict); wrappers: list[str] = field(default_factory=list)  # noqa: E702
    redirects: list[RedirectOp] = field(default_factory=list); file_touches: list[FileTouch] = field(default_factory=list)  # noqa: E702
    arg_dynamic: list[bool] = field(default_factory=list)
    in_pipeline: bool = False; has_heredoc_stdin: bool = False; connector_before: str = ""  # noqa: E702
@dataclass
class GitInvocation:
    subcommand: str; subcommand_args: list[str]; global_configs: list[tuple[str, str]]; target_dirs: tuple[Path, ...]  # noqa: E702
    git_dir: Optional[str] = None; work_tree: Optional[str] = None  # noqa: E702
@dataclass
class ParsedCommand:
    raw_command: str; segments: list[ParsedSegment]; has_background: bool = False  # noqa: E702
@dataclass
class _Word:
    value: str; raw: str; has_ansi_c: bool = False; has_dynamic: bool = False  # noqa: E702
    has_unquoted_glob: bool = False; has_seq_brace: bool = False; has_comma_brace: bool = False  # noqa: E702
    quoted_any: bool = False; starts_unquoted_eq: bool = False  # noqa: E702
    cmd_subs: list[str] = field(default_factory=list); arith_exprs: list[str] = field(default_factory=list)  # noqa: E702
@dataclass
class _ArithTok:
    expr: str; cmd_subs: list[str] = field(default_factory=list)  # noqa: E702
@dataclass
class _OpTok:
    op: str
def _check_env_var_name(name: str, context_prefix: str = "", strict_ident: bool = False) -> None:
    lhs = name.split("+=", 1)[0].split("=", 1)[0].rstrip("+").strip(); clean = lhs.split("[", 1)[0].strip()
    if not clean: return
    if clean.startswith("BASH_FUNC_"): raise ShellSecurityError(f"Blocked '{name}' environment function injection")
    if "$" in lhs or "`" in lhs or (strict_ident and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", clean)): raise ShellSecurityError(f"Blocked dynamic or invalid variable name '{name}'")
    label = f"{context_prefix} {clean}".strip() if context_prefix else clean
    if clean in GIT_ENV_EXACT or clean.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")): raise ShellSecurityError(f"Blocked '{label}' (GIT_CONFIG / git environment override is forbidden)")
    if clean in SHELL_HIJACK_ENV_EXACT: raise ShellSecurityError(f"Blocked '{label}' environment hijack variable")
def _is_dangerous_git_config_key(raw_key: str) -> bool:
    key = raw_key.strip().lower()
    if not key or "." not in key: return False
    parts = key.split("."); sec, var = parts[0], parts[-1]; return (
        sec in ("alias", "pager", "includeif", "url") or key in GIT_DANGEROUS_EXACT or key.startswith("core.hookspath.")
        or var in GIT_DANGEROUS_SEC_VARS.get(sec, frozenset())
        or (sec == "branch" and len(parts) >= 3 and parts[1] in ("main", "master", "trunk"))
    )
def _match_opt(args: list[str], idx: int, shorts: tuple[str, ...], longs: tuple[str, ...]) -> Optional[tuple[str, str, int, bool]]:
    a = args[idx]
    for lf in longs:
        if a == lf:
            if idx + 1 >= len(args): raise ShellSecurityError(f"Blocked malformed '{lf}' missing value")
            return lf, args[idx + 1], idx + 2, False
        if a.startswith(lf + "="): return lf, a[len(lf) + 1 :], idx + 1, True
    for sf in shorts:
        if a == sf:
            if idx + 1 >= len(args): raise ShellSecurityError(f"Blocked malformed '{sf}' missing value")
            return sf, args[idx + 1], idx + 2, False
        if a.startswith(sf) and len(a) > len(sf) and not a.startswith("--"): return sf, a[len(sf) :], idx + 1, True
    return None
def _decode_ansi_c(body: str) -> str:
    if "\x00" in body: raise ShellSecurityError("Blocked NUL byte in command")
    def _rep(m: re.Match[str]) -> str:
        tok = m.group(1)
        if tok in _SIMPLE_ESC: return _SIMPLE_ESC[tok]
        if tok[0] in ("x", "u", "U"): code = int(tok[1:], 16)
        elif tok[0] in "01234567": code = int(tok, 8) & 0xFF
        elif tok[0] == "c" and len(tok) == 2: code = ord(tok[1]) & 0x1F
        else: return "\\" + tok
        if code == 0: raise ShellSecurityError("Blocked NUL byte in ANSI-C string")
        return chr(code)
    return _ANSI_ESC_RE.sub(_rep, body)
def _skip_lc(src: str, idx: int) -> int:
    while idx + 1 < len(src) and src[idx] == "\\" and src[idx + 1] == "\n": idx += 2
    return idx
def _scan_sq(src: str, idx: int) -> tuple[str, int]:
    end = src.find("'", idx)
    if end < 0: raise ShellSecurityError("Blocked malformed or unterminated single quote")
    return src[idx:end], end + 1
def _scan_ansi_sq(src: str, idx: int) -> tuple[str, int]:
    i, n, buf = idx, len(src), []
    while i < n:
        if src[i] == "'": return _decode_ansi_c("".join(buf)), i + 1
        if src[i] == "\\" and i + 1 >= n: break
        step = 2 if src[i] == "\\" else 1; buf.append(src[i : i + step]); i += step
    raise ShellSecurityError("Blocked malformed or unterminated ANSI-C quote")
def _scan_bt(src: str, idx: int, in_hdoc: bool = False) -> tuple[str, int]:
    i, n, buf = idx, len(src), []
    while i < n:
        if src[i] == "`": return "".join(buf), i + 1
        if src[i] == "\\" and i + 1 < n:
            if src[i + 1] != "\n": buf.append(src[i + 1] if src[i + 1] in ("$", "`", "\\") else src[i : i + 2])
            i += 2
        else: buf.append(src[i]); i += 1
    raise ShellSecurityError("Blocked malformed or unterminated command substitution" + (" in heredoc" if in_hdoc else ""))
def _scan_dollar_atom(src: str, dollar_idx: int, allow_sq_quotes: bool, in_dquote: bool, in_hdoc: bool, in_cmd_sub: bool) -> Optional[tuple[str, list[str], list[str], int, bool]]:
    n, nxt = len(src), _skip_lc(src, dollar_idx + 1)
    if nxt >= n: return None
    c = src[nxt]
    if c == "'" and allow_sq_quotes: lit, ni = _scan_ansi_sq(src, nxt + 1); return lit, [], [], ni, True
    if c == '"' and allow_sq_quotes: dv, ds, da, ni = _scan_dq(src, nxt + 1, in_hdoc=in_hdoc, in_cmd_sub=in_cmd_sub); return dv, ds, da, ni, False
    if c == "{": pv, ps, pa, ni = _scan_pbrace(src, nxt + 1, in_dquote=in_dquote); return "${" + pv + "}", ps, pa, ni, False
    if c == "(": ct, cs, ca, ni = _scan_dparen(src, nxt, in_hdoc=in_hdoc); return ct, cs, ca, ni, False
    return None
def _scan_pbrace(src: str, idx: int, in_dquote: bool) -> tuple[str, list[str], list[str], int]:
    i, n, subs, ariths, buf, colon_pos = idx, len(src), [], [], [], -1
    while i < n:
        i = _skip_lc(src, i)
        if i >= n: break
        ch = src[i]
        if ch == "}":
            inner = "".join(buf)
            if inner.startswith("!") and any(op_i in inner for op_i in ("=", "?")): raise ShellSecurityError("Blocked indirect parameter-expansion assignment '${!...=}'")
            m_asg = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)(?:\[[^\]]*\])?(?::?[=?])", inner)
            if m_asg: _check_env_var_name(m_asg.group(1), context_prefix="${...=}")
            if colon_pos >= 0 and inner[colon_pos + 1 :] and inner[colon_pos + 1] not in ("-", "=", "+", "?"): ariths.append(inner[colon_pos + 1 :])
            return inner, subs, ariths, i + 1
        if ch == ":" and colon_pos < 0: colon_pos = len(buf); buf.append(ch); i += 1
        elif ch == "\\":
            if i + 1 >= n: break
            buf.append(src[i + 1]); i += 2
        elif ch == "'" and not in_dquote: lit, i = _scan_sq(src, i + 1); buf.append(lit)
        elif ch == '"': dv, ds, da, i = _scan_dq(src, i + 1, in_cmd_sub=True); buf.append(dv); subs.extend(ds); ariths.extend(da)
        elif ch == "`": bc, i = _scan_bt(src, i + 1); subs.append(bc); buf.append("`_`")
        elif ch == "$":
            da_res = _scan_dollar_atom(src, i, allow_sq_quotes=(not in_dquote), in_dquote=in_dquote, in_hdoc=False, in_cmd_sub=False)
            if da_res: buf.append(da_res[0]); subs.extend(da_res[1]); ariths.extend(da_res[2]); i = da_res[3]
            else: buf.append(ch); i += 1
        else: buf.append(ch); i += 1
    raise ShellSecurityError("Blocked malformed or unterminated parameter expansion")
def _scan_dparen(src: str, open_idx: int, in_hdoc: bool = False) -> tuple[str, list[str], list[str], int]:
    n, nxt = len(src), _skip_lc(src, open_idx + 1)
    if nxt < n and src[nxt] == "(":
        try:
            in_b, s1, a1, end1 = _scan_csub_body(src, nxt + 1, in_hdoc=in_hdoc); aft = _skip_lc(src, end1)
            if aft < n and src[aft] == ")": return f"$(({in_b}))", s1, [*a1, in_b], aft + 1
        except ShellSecurityError: pass
    body, ns, na, end_idx = _scan_csub_body(src, open_idx + 1, in_hdoc=in_hdoc); return "$(_)", [*ns, body], na, end_idx
def _scan_csub_body(src: str, idx: int, in_hdoc: bool = False) -> tuple[str, list[str], list[str], int]:
    i, n, p_depth, cmd_pos, prev_kw = idx, len(src), 0, True, ""; case_st: list[tuple[int, str]] = []; wbuf: list[str] = []; wquot, subs, ariths = False, [], []; err_m = "Blocked malformed or unterminated command substitution" + (" in heredoc" if in_hdoc else "")
    def _flush() -> None:
        nonlocal cmd_pos, prev_kw, wbuf, wquot
        if not wbuf and not wquot: return
        w, q, wbuf, wquot = "".join(wbuf), wquot, [], False
        if case_st and case_st[-1][0] == p_depth:
            cd, cst = case_st[-1]
            if cst == "WANT_WORD": case_st[-1], cmd_pos = (cd, "WANT_IN"), False; return
            if cst == "WANT_IN":
                if not q and w == "in": case_st[-1] = (cd, "PATTERN")
                cmd_pos = False; return
            if cst == "PATTERN":
                if not q and w == "esac": case_st.pop(); cmd_pos = False
                return
            if cst == "BODY" and cmd_pos and not q and w == "esac": case_st.pop(); cmd_pos, prev_kw = False, ""; return
        if not q:
            if prev_kw in ("repeat", "function") or (prev_kw == "time" and w == "-p"): prev_kw, cmd_pos = "", True; return
            prev_kw = ""
            if cmd_pos:
                if w == "case": case_st.append((p_depth, "WANT_WORD")); cmd_pos = False; return
                if w in ("if", "then", "elif", "else", "do", "while", "until", "!", "{", "coproc"): cmd_pos = True; return
                if w in ("time", "repeat", "function"): prev_kw, cmd_pos = w, True; return
        prev_kw, cmd_pos = "", False
    while i < n:
        i = _skip_lc(src, i)
        if i >= n: break
        ch = src[i]
        if ch in (" ", "\t", "\r", "\n"):
            _flush()
            if ch == "\n" and not (case_st and case_st[-1] == (p_depth, "PATTERN")): cmd_pos, prev_kw = True, ""
            i += 1
        elif ch == "#" and not wbuf and not wquot:
            nl = src.find("\n", i + 1)
            if nl < 0: break
            i = nl
        elif ch == "\\":
            if i + 1 >= n: raise ShellSecurityError(err_m)
            wquot = True; wbuf.append(src[i + 1]); i += 2
        elif ch == "'": wquot = True; lit, i = _scan_sq(src, i + 1); wbuf.append(lit)
        elif ch == '"': wquot = True; dv, ds, da, i = _scan_dq(src, i + 1, in_hdoc=in_hdoc, in_cmd_sub=True); wbuf.append(dv); subs.extend(ds); ariths.extend(da)
        elif ch == "`": wquot = True; bc, i = _scan_bt(src, i + 1, in_hdoc=in_hdoc); subs.append(bc); wbuf.append("`_`")
        elif ch == "$":
            da_res = _scan_dollar_atom(src, i, allow_sq_quotes=True, in_dquote=False, in_hdoc=in_hdoc, in_cmd_sub=True)
            if da_res: wquot = True; wbuf.append(da_res[0]); subs.extend(da_res[1]); ariths.extend(da_res[2]); i = da_res[3]
            else: wbuf.append(ch); i += 1
        elif ch == ";":
            _flush(); olen = 3 if src[i : i + 3] == ";;&" else (2 if src[i : i + 2] in (";;", ";&") else 1)
            if olen >= 2 and case_st and case_st[-1] == (p_depth, "BODY"): case_st[-1], cmd_pos = (p_depth, "PATTERN"), False
            else: cmd_pos = True
            prev_kw, i = "", i + olen
        elif ch in ("&", "|"):
            _flush(); step = 2 if (i + 1 < n and (src[i + 1] == ch or (ch == "|" and src[i + 1] == "&"))) else 1
            if not (case_st and case_st[-1] == (p_depth, "PATTERN")): cmd_pos = True
            prev_kw, i = "", i + step
        elif ch in ("<", ">"): _flush(); i += 2 if (i + 1 < n and src[i + 1] in ("<", ">", "&", "|")) else 1
        elif ch == "(":
            _flush()
            if not (case_st and case_st[-1] == (p_depth, "PATTERN")): p_depth, cmd_pos, prev_kw = p_depth + 1, True, ""
            i += 1
        elif ch == ")":
            _flush()
            if case_st and case_st[-1] == (p_depth, "PATTERN"): case_st[-1], cmd_pos, prev_kw, i = (p_depth, "BODY"), True, "", i + 1
            elif p_depth == 0: return src[idx:i], subs, ariths, i + 1
            else: p_depth, cmd_pos, prev_kw, i = p_depth - 1, False, "", i + 1
        else: wbuf.append(ch); i += 1
    raise ShellSecurityError(err_m)
def _scan_dq(src: str, idx: int, in_hdoc: bool = False, in_cmd_sub: bool = False) -> tuple[str, list[str], list[str], int]:
    i, n, buf, subs, ariths = idx, len(src), [], [], []; eof_e = ("Blocked malformed or unterminated command substitution" + (" in heredoc" if in_hdoc else "")) if in_cmd_sub else "Blocked malformed or unterminated double quote"
    while i < n:
        i = _skip_lc(src, i)
        if i >= n: break
        ch = src[i]
        if ch == '"': return "".join(buf), subs, ariths, i + 1
        if ch == "\\":
            if i + 1 >= n: raise ShellSecurityError(eof_e)
            buf.append(src[i + 1] if src[i + 1] in ('"', "\\", "$", "`") else "\\" + src[i + 1]); i += 2
        elif ch == "`": bc, i = _scan_bt(src, i + 1, in_hdoc=in_hdoc); subs.append(bc); buf.append("`_`")
        elif ch == "$":
            da_res = _scan_dollar_atom(src, i, allow_sq_quotes=False, in_dquote=True, in_hdoc=in_hdoc, in_cmd_sub=in_cmd_sub)
            if da_res: buf.append(da_res[0]); subs.extend(da_res[1]); ariths.extend(da_res[2]); i = da_res[3]
            else: buf.append(ch); i += 1
        else: buf.append(ch); i += 1
    raise ShellSecurityError(eof_e)
def _scan_heredoc_body(src: str, idx: int, delim: str, strip_tabs: bool, quoted_delim: bool) -> tuple[list[str], list[str], int]:
    i, n, chunks, found_end, after_idx = idx, len(src), [], False, len(src)
    while i <= n:
        nl = src.find("\n", i); line = src[i:] if nl < 0 else src[i:nl]
        if not quoted_delim and nl >= 0 and line.endswith("\\"):
            joined, cur = line[:-1], nl + 1
            while cur <= n:
                nl2 = src.find("\n", cur); seg2 = src[cur:] if nl2 < 0 else src[cur:nl2]
                if nl2 >= 0 and seg2.endswith("\\"): joined, cur = joined + seg2[:-1], nl2 + 1
                else: joined, nl = joined + seg2, nl2; break
            line = joined
        if (line.lstrip("\t") if strip_tabs else line) == delim: found_end, after_idx = True, (n if nl < 0 else nl + 1); break
        chunks.append(line + ("\n" if nl >= 0 else ""))
        if nl < 0: break
        i = nl + 1
    if not found_end: raise ShellSecurityError(f"Blocked unterminated heredoc (missing '{delim}')")
    subs, ariths = [], []
    if not quoted_delim:
        body = "".join(chunks); bi, bn = 0, len(body)
        while bi < bn:
            bi = _skip_lc(body, bi)
            if bi >= bn: break
            c = body[bi]
            if c == "\\": bi += 2
            elif c == "`": bc, bi = _scan_bt(body, bi + 1, in_hdoc=True); subs.append(bc)
            elif c == "$":
                da_res = _scan_dollar_atom(body, bi, allow_sq_quotes=False, in_dquote=False, in_hdoc=True, in_cmd_sub=False)
                if da_res: subs.extend(da_res[1]); ariths.extend(da_res[2]); bi = da_res[3]
                else: bi += 1
            else: bi += 1
    return subs, ariths, after_idx
def _scan_arith_command(src: str, idx: int) -> tuple[_ArithTok, int]:
    i, n, depth, buf, subs = idx, len(src), 0, [], []
    while i < n:
        i = _skip_lc(src, i)
        if i >= n: break
        ch = src[i]
        if ch == "\\" and i + 1 < n: buf.append(src[i : i + 2]); i += 2
        elif ch == "'": lit, i = _scan_sq(src, i + 1); buf.append(f"'{lit}'")
        elif ch == '"': dv, ds, _, i = _scan_dq(src, i + 1); buf.append(f'"{dv}"'); subs.extend(ds)
        elif ch == "`": bc, i = _scan_bt(src, i + 1); subs.append(bc); buf.append("0")
        elif ch == "$":
            da_res = _scan_dollar_atom(src, i, allow_sq_quotes=False, in_dquote=False, in_hdoc=False, in_cmd_sub=False)
            if da_res: subs.extend(da_res[1]); buf.append(da_res[0]); i = da_res[3]
            else: buf.append(ch); i += 1
        elif ch == "(": depth += 1; buf.append("("); i += 1
        elif ch == ")":
            if depth == 0:
                nc = _skip_lc(src, i + 1)
                if nc < n and src[nc] == ")": return _ArithTok(expr="".join(buf), cmd_subs=subs), nc + 1
                raise ShellSecurityError("Blocked malformed subshell or arithmetic '((' syntax")
            depth -= 1; buf.append(")"); i += 1
        else: buf.append(ch); i += 1
    raise ShellSecurityError("Blocked malformed or unterminated '((' arithmetic command")
def _expand_word_braces(word: _Word) -> list[_Word]:
    if word.has_seq_brace: raise ShellSecurityError("Blocked glob or brace expansion")
    if not word.has_comma_brace: return [word]
    m = re.search(r"\{([^{}]+)\}", word.value)
    if not m or "," not in m.group(1): return [word]
    parts = m.group(1).split(",")
    if len(parts) > MAX_BRACE_EXPANSIONS: raise ShellSecurityError("Blocked glob or brace expansion")
    expanded: list[_Word] = []
    for p in parts:
        sv = word.value[: m.start()] + p + word.value[m.end() :]; nw = _Word(value=sv, raw=sv, has_ansi_c=word.has_ansi_c, has_dynamic=word.has_dynamic, has_unquoted_glob=word.has_unquoted_glob, has_seq_brace=bool(re.search(r"\{[^{}]*\.\.[^{}]*\}", sv)), has_comma_brace=bool(re.search(r"\{[^{}]*,[^{}]*\}", sv)), quoted_any=word.quoted_any); expanded.extend(_expand_word_braces(nw))
        if len(expanded) > MAX_BRACE_EXPANSIONS: raise ShellSecurityError("Blocked glob or brace expansion")
    return expanded
def _tokenize_shell(src: str) -> tuple[list[Any], list[str], list[str]]:
    if "\x00" in src: raise ShellSecurityError("Blocked NUL byte in command")
    tokens, extra_subs, extra_ariths, pending_hdocs = [], [], [], []; expect_hdelim: Optional[bool] = None; arith_ok, expect_redir, i, n = True, False, 0, len(src)
    while i < n:
        i = _skip_lc(src, i)
        if i >= n: break
        ch = src[i]
        if ch in (" ", "\t", "\r"): i += 1; continue
        if ch == "\n":
            if expect_hdelim is not None: raise ShellSecurityError("Blocked malformed heredoc missing delimiter")
            tokens.append(_OpTok("\n")); arith_ok, expect_redir, i = True, False, i + 1
            while pending_hdocs: dv, qd, st = pending_hdocs.pop(0); hs, ha, i = _scan_heredoc_body(src, i, dv, st, qd); extra_subs.extend(hs); extra_ariths.extend(ha)
            continue
        if ch == "#":
            nl = src.find("\n", i + 1)
            if nl < 0: break
            i = nl; continue
        if ch in ("<", ">") and _skip_lc(src, i + 1) < n and src[_skip_lc(src, i + 1)] == "(": raise ShellSecurityError("Blocked process substitution in command position" if (arith_ok and not expect_redir) else "Blocked process substitution")
        if ch == "(" and not expect_redir:
            np = _skip_lc(src, i + 1)
            if np < n and src[np] == "(" and arith_ok: atok, i = _scan_arith_command(src, np + 1); tokens.append(atok); arith_ok = False
            else: tokens.append(_OpTok("(")); arith_ok, i = True, i + 1
            continue
        if ch == ")": tokens.append(_OpTok(")")); arith_ok, expect_redir, i = False, False, i + 1; continue
        if ch == ";":
            op, step = (";;&", 3) if src[i : i + 3] == ";;&" else ((src[i : i + 2], 2) if src[i : i + 2] in (";;", ";&") else (";", 1)); tokens.append(_OpTok(op)); arith_ok, expect_redir, i = True, False, i + step; continue
        if ch == "&":
            na = _skip_lc(src, i + 1)
            if na < n and src[na] == ">": na2 = _skip_lc(src, na + 1); rop, i = ("&>>", na2 + 1) if (na2 < n and src[na2] == ">") else ("&>", na + 1); tokens.append(_OpTok(rop)); expect_redir = True
            else: op, i = ("&&", na + 1) if (na < n and src[na] == "&") else ("&", i + 1); tokens.append(_OpTok(op)); arith_ok, expect_redir = True, False
            continue
        if ch == "|": no = _skip_lc(src, i + 1); op, i = ("||", no + 1) if (no < n and src[no] == "|") else (("|&", no + 1) if (no < n and src[no] == "&") else ("|", i + 1)); tokens.append(_OpTok(op)); arith_ok, expect_redir = True, False; continue
        m_fd = re.match(r"^(\d+)([<>])", src[i:])
        if ch in ("<", ">") or m_fd:
            fd_p = m_fd.group(1) if m_fd else ""; i += len(fd_p); c0 = src[i]; n1 = _skip_lc(src, i + 1); c1 = src[n1] if n1 < n else ""; n2 = _skip_lc(src, n1 + 1) if n1 < n else n; c2 = src[n2] if n2 < n else ""
            if c0 == "<" and c1 == "<" and c2 in ("<", "-"):
                rop, i = f"{fd_p}<<{c2}", n2 + 1
                if c2 == "-": expect_hdelim = True
            elif c0 == "<" and c1 == "<": rop, i, expect_hdelim = f"{fd_p}<<", n1 + 1, False
            elif (c0, c1) in ((">", ">"), (">", "|"), (">", "&"), ("<", "&"), ("<", ">")): rop, i = f"{fd_p}{c0}{c1}", n1 + 1
            else: rop, i = f"{fd_p}{c0}", i + 1
            tokens.append(_OpTok(rop)); expect_redir = True; continue
        w_start, starts_eq = i, (src[i] == "="); vparts, skel, w_subs, w_ariths = [], [], [], []; has_ac = has_dyn = q_any = False
        while i < n:
            i = _skip_lc(src, i)
            if i >= n or src[i] in (" ", "\t", "\r", "\n", ";", "&", "|", "(", ")", "<", ">"): break
            c = src[i]
            if c == "\\":
                if i + 1 >= n: raise ShellSecurityError("Blocked trailing backslash escape")
                q_any = True
                if src[i + 1] == "\r" and i + 2 < n and src[i + 2] == "\n": vparts.append("\r"); i += 2; break
                vparts.append(src[i + 1]); skel.append("Q"); i += 2
            elif c == "'": q_any = True; lit, i = _scan_sq(src, i + 1); vparts.append(lit); skel.append("Q")
            elif c == '"': q_any = True; dv, ds, da, i = _scan_dq(src, i + 1); has_dyn = has_dyn or bool(ds or da or re.search(r"\$[{A-Za-z_0-9@*#?$!-]", dv)); vparts.append(dv); skel.append("Q"); w_subs.extend(ds); w_ariths.extend(da)
            elif c == "`": has_dyn = True; bc, i = _scan_bt(src, i + 1); w_subs.append(bc); vparts.append("`_`"); skel.append("D")
            elif c == "$":
                nxt = _skip_lc(src, i + 1); da_res = _scan_dollar_atom(src, i, allow_sq_quotes=True, in_dquote=False, in_hdoc=False, in_cmd_sub=False)
                if da_res:
                    txt, ds, da, i, is_ac = da_res
                    if is_ac: has_ac = q_any = True; skel.append("Q")
                    elif nxt < n and src[nxt] == '"': q_any = True; skel.append("Q"); has_dyn = has_dyn or bool(ds or da or re.search(r"\$[{A-Za-z_0-9@*#?$!-]", txt))
                    else: has_dyn = True; skel.append("D")
                    vparts.append(txt); w_subs.extend(ds); w_ariths.extend(da)
                elif nxt < n and (src[nxt].isalnum() or src[nxt] in "_@*#?-$!"):
                    has_dyn, j = True, nxt + 1
                    if src[nxt].isalpha() or src[nxt] == "_":
                        while j < n and (src[j].isalnum() or src[j] == "_"): j += 1
                    vparts.append("$" + src[nxt:j]); skel.append("D"); i = j
                else: vparts.append(c); skel.append(c); i += 1
            else: vparts.append(c); skel.append(c); i += 1
        sk = "".join(skel); word = _Word(value="".join(vparts), raw=src[w_start:i], has_ansi_c=has_ac, has_dynamic=has_dyn, has_unquoted_glob=bool(re.search(r"[*?]|\[\^?[^\]]+\]", sk)), has_seq_brace=bool(re.search(r"\{[^{}]*\.\.[^{}]*\}", sk)), has_comma_brace=bool(re.search(r"\{[^{}]*,[^{}]*\}", sk)), quoted_any=q_any, starts_unquoted_eq=starts_eq, cmd_subs=w_subs, arith_exprs=w_ariths); tokens.append(word)
        if expect_hdelim is not None: pending_hdocs.append((word.value, word.quoted_any, expect_hdelim)); expect_hdelim, expect_redir = None, False
        elif expect_redir: expect_redir = False
        else: pw = tokens[-2] if (len(tokens) >= 2 and isinstance(tokens[-2], _Word) and not tokens[-2].quoted_any) else None; arith_ok = bool(not word.quoted_any and (word.value in ("!", "if", "then", "elif", "else", "while", "until", "do", "{", "time", "coproc") or (pw and pw.value in ("function", "repeat", "coproc")) or (word.value == "-p" and pw and pw.value == "time")))
    if expect_hdelim is not None or pending_hdocs: raise ShellSecurityError("Blocked unterminated heredoc")
    return tokens, extra_subs, extra_ariths
def _split_env_s(spec: str) -> list[_Word]:
    words, cur, in_sq, in_dq, has_tok, i, n = [], [], False, False, False, 0, len(spec); esc_map = {"f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "#": "#", "$": "$", "\\": "\\", '"': '"', "'": "'"}
    while i < n:
        ch = spec[i]
        if in_sq:
            if ch == "'": in_sq = False
            elif ch == "\\" and i + 1 < n and spec[i + 1] in ("'", "\\"): cur.append(spec[i + 1]); i += 1
            else: cur.append(ch)
            i += 1
        elif ch in (" ", "\t", "\n", "\r") and not in_dq:
            if has_tok: words.append(_Word(value="".join(cur), raw="".join(cur))); cur, has_tok = [], False
            i += 1
        elif ch == "#" and not in_dq and not has_tok: break
        elif ch == "'" and not in_dq: in_sq, has_tok, i = True, True, i + 1
        elif ch == '"': in_dq, has_tok, i = not in_dq, True, i + 1
        elif ch == "$": raise ShellSecurityError("Blocked dynamic expansion in command position (env -S)")
        elif ch == "\\":
            if i + 1 >= n: raise ShellSecurityError("Blocked unterminated escape in env -S")
            esc, i = spec[i + 1], i + 2
            if esc == "_":
                if in_dq: cur.append(" "); has_tok = True
                elif has_tok: words.append(_Word(value="".join(cur), raw="".join(cur))); cur, has_tok = [], False
            elif esc == "c": break
            elif esc in esc_map: cur.append(esc_map[esc]); has_tok = True
            else: raise ShellSecurityError(f"Blocked unsupported escape '\\{esc}' in env -S")
        else: cur.append(ch); has_tok, i = True, i + 1
    if in_sq or in_dq: raise ShellSecurityError("Blocked malformed or unterminated quote in env -S")
    if has_tok: words.append(_Word(value="".join(cur), raw="".join(cur)))
    return words
def _is_stdin_fd_path(raw_path: str) -> bool:
    c = re.sub(r"/+", "/", re.sub(r"\[([^\]])\]", r"\1", raw_path.strip())); return c in ("-", "/dev/stdin", "/dev/fd/0", "/proc/self/fd/0") or c.startswith(("/dev/fd/", "/proc/self/fd/")) or bool(re.match(r"^/proc/\d+/fd/", c))
def _extract_shell_c_commands(shell_bin: str, args: list[str], in_pipeline: bool, has_heredoc: bool) -> list[str]:
    if len(args) == 1 and args[0] in ("--version", "--help", "-V"): return []
    scripts, positional, has_c, stop_opts, idx = [], [], False, False, 0
    while idx < len(args):
        arg = args[idx]
        if stop_opts: positional.append(arg); idx += 1; continue
        if shell_bin == "fish":
            m = _match_opt(args, idx, ("-c", "-C"), ("--command", "--init-command"))
            if m: scripts.append(m[1]); idx = m[2]; continue
            ms = _match_opt(args, idx, ("-d", "-p"), ("--debug-level", "--profile"))
            if ms: idx = ms[2]; continue
            if arg == "--": stop_opts = True
            elif arg == "-s": raise ShellSecurityError("Blocked stdin script execution")
            elif not arg.startswith("-"): positional.append(arg)
            idx += 1; continue
        if shell_bin in ("csh", "tcsh"):
            if arg == "--": stop_opts = True
            elif arg.startswith("-") and "t" in arg[1:]: raise ShellSecurityError("Blocked stdin script execution (-t)")
            elif arg.startswith("-") and "c" in arg[1:]:
                if idx + 1 >= len(args): raise ShellSecurityError("Blocked shell -c with empty or missing command string")
                has_c = stop_opts = True; scripts.append(args[idx + 1]); idx += 2; continue
            elif not arg.startswith("-"): positional.append(arg)
            idx += 1; continue
        idx += 1
        if arg in ("--", "-"): stop_opts = True
        elif arg in ("--rcfile", "--init-file") or arg.startswith(("--rcfile=", "--init-file=")): raise ShellSecurityError("Blocked shell startup file flag")
        elif arg in ("--shinstdin", "--shin_stdin"): raise ShellSecurityError("Blocked stdin script execution")
        elif arg in ("--login", "--norc", "--noprofile", "--posix", "--restricted", "--verbose"): continue
        elif (arg.startswith("-") or arg.startswith("+")) and len(arg) > 1 and not arg.startswith("--"):
            sign, body = arg[0], arg[1:]
            if has_c and any(c in body for c in (" ", ";", "|", "&", "\n")): positional.append(arg); stop_opts = True; continue
            if body.startswith(("o", "O")) and len(body) > 1 and (len(body) >= 4 or not all(c in "cefiloOsuvxBCEHPTabhkmnprt" for c in body[1:])):
                oval = body[1:].lower().replace("_", "")
                if (sign == "-" and oval == "shinstdin") or (sign == "+" and oval == "noshinstdin"): raise ShellSecurityError("Blocked stdin script execution")
                continue
            if not all(c in "cefiloOsuvxBCEHPTabhkmnprt" for c in body):
                if has_c: positional.append(arg); stop_opts = True
                continue
            need_o, force_stop = [], False
            for cf in body:
                if cf == "s" and sign == "-": raise ShellSecurityError("Blocked stdin script execution (-s)")
                if cf == "c" and sign == "-": has_c = True
                elif cf == "b" and shell_bin == "zsh" and sign == "-": force_stop = True
                elif cf in ("o", "O"): need_o.append(sign)
            for sgn in need_o:
                if idx < len(args):
                    oval = args[idx].lower().replace("_", ""); idx += 1
                    if (sgn == "-" and oval == "shinstdin") or (sgn == "+" and oval == "noshinstdin"): raise ShellSecurityError("Blocked stdin script execution")
            if force_stop: stop_opts = True
        elif (arg.startswith("--") and has_c) or not arg.startswith("-"): positional.append(arg); stop_opts = True
    if has_c and not scripts:
        if not positional: raise ShellSecurityError("Blocked shell -c with empty or missing command string")
        scripts.append(positional[0])
    if any(not sc or not sc.strip() for sc in scripts): raise ShellSecurityError("Blocked shell -c with empty or missing command string")
    if not scripts and not has_c:
        if in_pipeline: raise ShellSecurityError(f"Blocked piped stdin execution to '{shell_bin}'")
        if not positional: raise ShellSecurityError(f"Blocked heredoc/here-string stdin execution to '{shell_bin}'" if has_heredoc else f"Blocked bare '{shell_bin}' interactive/stdin execution")
        if _is_stdin_fd_path(positional[0]): raise ShellSecurityError(f"Blocked stdin/fd script path '{positional[0]}'")
    return scripts
def _resolve_target_paths(raw_target: str, candidate_cwds: tuple[Path, ...]) -> tuple[Path, ...]:
    rt = raw_target
    if rt == "~" or rt.startswith("~/"): rt = str(Path.home()) + rt[1:]
    elif re.match(r"^~[A-Za-z0-9_.-]+(?:/|$)", rt): exp = os.path.expanduser(rt); rt = exp if not exp.startswith("~") else ("/nonexistent_home/" + rt[1:])
    out: list[Path] = []
    for base in candidate_cwds:
        p = Path(rt) if os.path.isabs(rt) else (base / rt); norm = Path(os.path.normpath(str(p)))
        if norm not in out: out.append(norm)
        try:
            real = p.resolve()
            if real not in out: out.append(real)
        except OSError: pass
    return tuple(out)
def _safe_exists(p: Path) -> bool:
    try: return p.exists()
    except OSError: return False
def _safe_is_dir(p: Path) -> bool:
    try: return p.is_dir()
    except OSError: return False
def _pfx_longs(full: str, min_l: int) -> tuple[str, ...]: return tuple(full[:k] for k in range(min_l, len(full) + 1))
def _is_safe_csub(cs: str) -> bool:
    try: toks, subs, ariths = _tokenize_shell(cs)
    except ShellSecurityError: return False
    if subs or ariths or not toks or any(not isinstance(t, _Word) or t.has_dynamic for t in toks): return False
    ws = [t.value for t in toks if isinstance(t, _Word)]
    if len(ws) >= 2 and ws[:2] == ["git", "ls-files"]: return all(a in ("--", "--cached", "-c") or not a.startswith("-") for a in ws[2:])
    if len(ws) >= 3 and ws[:3] == ["git", "diff", "--name-only"]: return all(not a.startswith("-") or a == "--" for a in ws[3:])
    if len(ws) >= 4 and ws[0] == "find" and not ws[1].startswith("-"):
        rest = ws[4:] if ws[2:4] == ["-type", "f"] else ws[2:]
        if len(rest) == 2 and rest[0] in ("-name", "-iname") and re.fullmatch(r"\*\.[A-Za-z0-9]+", rest[1]): return rest[1].rsplit(".", 1)[-1].lower() not in ("env", "json", "jsonl", "cfg", "conf", "ini", "pem", "key", "sh")
    return False
def _expand_dyn_read(raw: str, dyn: bool, sv: Optional[Mapping[str, str]], csubs: tuple[str, ...] = ()) -> tuple[str, bool]:
    if not dyn: return raw, False
    tainted_csub = bool(re.search(r"\$\(\([^)]*\)\)|\$\(_\)|`_`", raw)) and not (bool(csubs) and all(_is_safe_csub(c) for c in csubs)); out = re.sub(r"\$\(\([^)]*\)\)|\$\(_\)|`_`", ("**" if tainted_csub else "*.safe_csub"), raw); saw_taint_var = False
    def _lookup_plain(vn: str) -> str:
        nonlocal saw_taint_var
        if vn in ("_", "@", "*", "0") or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", vn): saw_taint_var = True; return "**"
        if sv and vn in sv and sv[vn] != "__DYNAMIC__": return sv[vn]
        if sv and sv.get(vn) == "__DYNAMIC__": saw_taint_var = True; return "**"
        return "*"
    def _rep_brace(m: re.Match[str]) -> str:
        nonlocal saw_taint_var; inner = m.group(1)
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", inner): return _lookup_plain(inner)
        m_def = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)(:?[-=+?])([^{}]*)", inner)
        if m_def and m_def.group(1) != "_":
            vn, op_c, rhs = m_def.group(1), m_def.group(2)[-1], m_def.group(3)
            if any(ch in rhs for ch in "$`{"): saw_taint_var = True; return "**"
            if op_c in ("-", "=", "+") and rhs and (any(tok in rhs.lower() for tok in (".harness", "secret", ".git", "hook", "husky", "agents.md")) or not (sv and vn in sv and sv[vn] != "__DYNAMIC__")):
                if any(ch in rhs for ch in "*?"): saw_taint_var = True
                return rhs
            return _lookup_plain(vn)
        saw_taint_var = True; return "**"
    out = re.sub(r"\$\{([^{}]*)\}", _rep_brace, out)
    if "${" in out: out, saw_taint_var = re.sub(r"\$\{.*\}", "**", out), True
    out = re.sub(r"\$([A-Za-z_][A-Za-z0-9_]*|\d+|[@*#?$!-])", lambda m: _lookup_plain(m.group(1)), out); segs = [x for x in out.replace("\\", "/").split("/") if x and x != "."]; pure_unset_wild = bool(segs) and all(s == "*" for s in segs) and not tainted_csub and not saw_taint_var; has_wild = saw_taint_var or (("*" in out or "?" in out) and out != "*.safe_csub"); return out, (has_wild and not pure_unset_wild)
def _extract_file_touches(argv: list[str], arg_dyn: list[bool], redirects: list[RedirectOp], candidate_cwds: tuple[Path, ...], shell_vars: Optional[Mapping[str, str]] = None, word_csubs: Optional[list[tuple[str, ...]]] = None) -> list[FileTouch]:
    touches: list[FileTouch] = []; seen: set[tuple[str, str]] = set()
    def _add(op: str, raw: str, dyn: bool = False, bases: Optional[tuple[Path, ...]] = None, csubs: tuple[str, ...] = ()) -> None:
        t, eff_d = _expand_dyn_read(raw.strip(), dyn, shell_vars, csubs) if op == "read" else (raw.strip(), dyn)
        if t and t not in ("-", "/dev/null", "/dev/stdout", "/dev/stderr", "/dev/zero", "/dev/tty", "*.safe_csub") and not re.fullmatch(r"&?\d+", t) and (op, t) not in seen: seen.add((op, t)); touches.append(FileTouch(op=op, raw_target=t, resolved_paths=_resolve_target_paths(t, bases or candidate_cwds), has_glob=bool(eff_d or re.search(r"[*?\[\]{}]", t)), has_dynamic=eff_d))
    for r in redirects:
        bop = r.op.lstrip("0123456789")
        if bop == ">>DEL<<": _add("delete", r.target, r.has_dynamic)
        elif bop in (">", ">>", ">|", "&>", "&>>", "<>"): _add("write", r.target, r.has_dynamic)
        elif bop in ("<", "<&") and not r.target.isdigit(): _add("read", r.target, r.has_dynamic, csubs=r.csubs)
    if not argv: return touches
    cmd, args = os.path.basename(argv[0]), argv[1:]; dyns = arg_dyn[1:] if len(arg_dyn) == len(argv) else [False] * len(args); csubs_l = word_csubs[1:] if (word_csubs and len(word_csubs) == len(argv)) else [()] * len(args); is_harness_inv = cmd in ("harness.py", "harness_core.py", "stamp-gate.sh", "harness-doctor.sh") or (cmd.startswith("python") and any(os.path.basename(a) in ("harness.py", "harness_core.py") for a in args if not a.startswith("-")))
    if is_harness_inv: return touches
    if cmd in ("rm", "unlink", "rmdir", "tee"):
        op_k, stop = ("write" if cmd == "tee" else "delete"), False
        for a, d in zip(args, dyns):
            if not stop and a == "--": stop = True
            elif stop or not a.startswith("-"): _add(op_k, a, d)
    elif cmd in ("chmod", "chown", "chgrp"):
        stop = saw_spec = False
        for a, d in zip(args, dyns):
            if not stop and a == "--": stop = True
            elif not stop and a.startswith("-") and not re.match(r"^-[rwxXstugo]+$", a): continue
            elif not saw_spec and not a.startswith("--reference="): saw_spec = True
            else: _add("write", a, d)
    elif cmd in ("cp", "mv", "install", "ln"):
        t_dir, pos, stop, idx = None, [], False, 0
        while idx < len(args):
            a, d = args[idx], dyns[idx]
            if not stop and a == "--": stop, idx = True, idx + 1; continue
            if not stop:
                mt = _match_opt(args, idx, ("-t",), ("--target-directory",))
                if mt: t_dir, idx = (mt[1], d), mt[2]; continue
                ms = _match_opt(args, idx, ("-S",), ("--suffix",))
                if ms: idx = ms[2]; continue
                if a.startswith("-") and not a.startswith("--"):
                    if "t" in a[1:]: rest = a[1:].split("t", 1)[1]; t_dir = (rest, d) if rest else ((args[idx + 1], dyns[idx + 1]) if idx + 1 < len(args) else None); idx += 1 if rest else 2; continue
                    if a.endswith("S") and idx + 1 < len(args): idx += 2; continue
                if a.startswith("-"): idx += 1; continue
            pos.append((a, d)); idx += 1
        src_op = "delete" if cmd == "mv" else "read"; srcs = pos if t_dir is not None else (pos[:-1] if len(pos) >= 2 else []); dst_pair = t_dir if t_dir is not None else (pos[-1] if len(pos) >= 2 else None)
        for sp_p, sp_d in srcs: _add(src_op, sp_p, sp_d)
        if dst_pair is not None:
            _add("write", dst_pair[0], dst_pair[1]); dst_paths = _resolve_target_paths(dst_pair[0], candidate_cwds)
            if cmd == "ln":
                link_parents = tuple(p if _safe_is_dir(p) else p.parent for p in dst_paths) or candidate_cwds
                for sp_p, sp_d in srcs: _add("read", sp_p, sp_d, bases=link_parents); _add("write", sp_p, sp_d, bases=link_parents)
            else:
                for dp in dst_paths:
                    if _safe_is_dir(dp):
                        for sp_p, sp_d in srcs:
                            bn = os.path.basename(sp_p.rstrip("/"))
                            if bn and bn not in (".", ".."): _add("write", str(dp / bn), dst_pair[1] or sp_d)
    elif cmd in ("sed", "perl"):
        inp = any(a in ("-i", "--in-place") or a.startswith(("-i", "--in-place=")) for a in args) if cmd == "sed" else any(a.startswith("-") and not a.startswith("--") and "i" in a[1:] for a in args); pos_s, has_e, idx, sed_scripts = [], (cmd == "perl" and any(a in ("-e", "-E") for a in args)), 0, []
        while idx < len(args):
            a, d = args[idx], dyns[idx]; idx += 1
            if cmd == "sed" and a == "-i" and idx < len(args) and (args[idx] == "" or args[idx].startswith(".")): idx += 1
            elif a in ("-e", "-E", "-f", "-M", "-I") and idx < len(args):
                if cmd == "sed" and a == "-e": sed_scripts.append(args[idx])
                has_e, idx = True, idx + 1
            elif a.startswith("--expression=") and cmd == "sed": sed_scripts.append(a.split("=", 1)[1]); has_e = True
            elif not a.startswith("-"): pos_s.append((a, d))
        for p, d in (pos_s if has_e else pos_s[1:]): _add("write" if inp else "read", p, d)
        if cmd == "sed":  # sed 'w file' / 's/x/y/w file' write to a file named inside the script
            for scr in sed_scripts + ([pos_s[0][0]] if (pos_s and not has_e) else []):
                for m in SED_WRITE_RE.finditer(scr): _add("write", (m.group(1) or m.group(3) or "").strip(), False)
    elif cmd == "dd":
        for a, d in zip(args, dyns):
            if a.startswith(("of=", "if=")): _add("write" if a.startswith("of=") else "read", a[3:], d)
    elif cmd in ("truncate", "touch"):
        stop = skip = False
        for a, d in zip(args, dyns):
            if skip: skip = False
            elif not stop and a == "--": stop = True
            elif not stop and a in ("-s", "-r", "-d", "-t"): skip = True
            elif stop or not a.startswith("-"): _add("write", a, d)
    elif cmd in ("python", "python3", "node", "nodejs", "ruby", "php", "lua") or re.match(r"^python3\.\d+$", cmd):
        eflags = ("c",) if cmd.startswith("python") else (("e", "p") if cmd.startswith("node") else (("r",) if cmd == "php" else ("e", "E")))
        for idx, a in enumerate(args):
            if (a in ("--eval", "--print") or any(a == f"-{ef}" or (a.startswith("-") and not a.startswith("--") and a.endswith(ef)) for ef in eflags)) and idx + 1 < len(args):
                code = args[idx + 1]; wh = bool(INLINE_WRITE_RE.search(code))
                for m in re.finditer(r"""['"]([^'"]*(?:\.harness(?:/[^'"]*)?|secrets\.env|AGENTS\.md|\.git/(?:refs|packed-refs|HEAD|hooks|config)[^'"]*|\.gitconfig))['"]""", code, re.IGNORECASE): _add("write" if wh else "read", m.group(1), False)
    if cmd in ("awk", "gawk", "mawk", "nawk"):  # awk 'print > "file"' writes from inside the program text
        ai, progs = 0, []
        while ai < len(args):
            if args[ai] in ("-F", "-v", "-f", "-i", "-l") and ai + 1 < len(args): ai += 2; continue
            if args[ai].startswith("-") and args[ai] != "-": ai += 1; continue
            progs.append(args[ai]); break
        for prog in progs:
            for m in re.finditer(r">>?\s*\(?\s*\"([^\"]+)\"", prog): _add("write", m.group(1), False)
    if cmd == "perl":
        for idx, a in enumerate(args):
            if a in ("-e", "-E") and idx + 1 < len(args):
                code = args[idx + 1]; wh = bool(re.search(r"unlink|rename|chmod|truncate|>\s*", code, re.IGNORECASE) or INLINE_WRITE_RE.search(code))
                for m in re.finditer(r"""['"]([^'"]*(?:\.harness(?:/[^'"]*)?|secrets\.env|AGENTS\.md|\.git/(?:refs|packed-refs|HEAD|hooks|config)[^'"]*|\.gitconfig))['"]""", code, re.IGNORECASE): _add("write" if wh else "read", m.group(1), False)
    if cmd not in ("git", "gh", "echo", "printf", "true", "false", ":"):
        out_shorts = ("-o", "-O", "-C", "-d") if cmd in ("tar", "unzip", "patch") else ("-o", "-O"); out_longs = ("--output", "--output-document", "--output-file", "--out", "--directory-prefix", "--target-directory", *(("--directory",) if cmd in ("tar", "patch") else ())); oi = 0
        while oi < len(args):
            if args[oi] == "--": break
            mo = _match_opt(args, oi, out_shorts, out_longs)
            if mo: _add("write", mo[1], dyns[oi] if mo[3] else (dyns[oi + 1] if oi + 1 < len(dyns) else False)); oi = mo[2]; continue
            oi += 1
    if cmd in TREE_ARCHIVE_BINS:
        stop_t, ti = False, 0; is_tar_ext = cmd == "tar" and bool(args) and (any(x in args for x in ("-x", "--extract", "--get")) or (not args[0].startswith("--") and "x" in args[0]))
        if is_tar_ext: _add("write", ".", False)
        while ti < len(args):
            a, d = args[ti], dyns[ti]
            if not stop_t and a == "--": stop_t, ti = True, ti + 1; continue
            if not stop_t and cmd == "tar" and ti == 0 and not a.startswith("-"): ti += 2 if ("f" in a and ti + 1 < len(args)) else 1; continue
            if not stop_t and a in ("-f", "--file", "-C", "--directory") and ti + 1 < len(args):
                if a in ("-C", "--directory") and (is_tar_ext or cmd == "unzip"): _add("write", args[ti + 1], dyns[ti + 1])
                ti += 2; continue
            if stop_t or not a.startswith("-"): _add("read", a.split(":", 1)[-1] if (cmd in ("rsync", "scp") and ":" in a and not a.startswith(("./", "/"))) else a, d)
            ti += 1
    if cmd in SHELL_BINARIES:
        has_c_fl = False; si, stop_sh = 0, False
        while si < len(args):
            sa, sd, scs = args[si], dyns[si], csubs_l[si]
            if not stop_sh and sa in ("--", "-"): stop_sh, si = True, si + 1; continue
            if not stop_sh and sa in ("--rcfile", "--init-file") and si + 1 < len(args): _add("read", args[si + 1], dyns[si + 1], csubs=csubs_l[si + 1]); si += 2; continue
            if not stop_sh and sa.startswith(("--rcfile=", "--init-file=")): _add("read", sa.split("=", 1)[1], sd, csubs=scs); si += 1; continue
            if not stop_sh and sa in ("-o", "+o", "-O", "+O") and si + 1 < len(args): si += 2; continue
            if not stop_sh and (sa == "-c" or (sa.startswith("-") and not sa.startswith("--") and "c" in sa[1:])): has_c_fl = True; break
            if not stop_sh and sa.startswith(("-", "+")) and not sa.startswith("--") and len(sa) > 1: si += 1 + sum(1 for ch in sa[1:] if ch in ("o", "O")); continue
            if not stop_sh and sa.startswith("--"): si += 1; continue
            if not has_c_fl: _add("read", sa, sd, csubs=scs)
            break
        return touches
    if cmd in ("source", "."):
        for a, d, scs in zip(args, dyns, csubs_l):
            if a == "--": continue
            _add("read", a, d, csubs=scs); break
        return touches
    def _repo_top(p: Path) -> Path:
        cur = p
        while cur.parent != cur:
            if _safe_exists(cur / ".git"): return cur
            cur = cur.parent
        return p
    repo_tops = tuple(dict.fromkeys(_repo_top(cw) for cw in candidate_cwds)); g_bases = list(candidate_cwds); is_git_noidx_diff = False; is_git_ugrep = cmd == "git" and "grep" in args and (any(a.startswith("--") and len(a) >= 5 and "--no-index".startswith(a.split("=", 1)[0]) for a in args) or (any(a == "-u" or (a.startswith("--") and len(a) >= 4 and "--untracked".startswith(a)) for a in args) and any(a.startswith("--") and len(a) >= 6 and "--no-exclude-standard".startswith(a) for a in args)))
    if cmd == "git" and ("diff" in args or is_git_ugrep):
        gi_i, stop_gb = 0, ("diff" if "diff" in args else "grep")
        while gi_i < len(args) and args[gi_i] != stop_gb:
            mc_g = _match_opt(args, gi_i, ("-C",), _pfx_longs("--work-tree", 3))
            if mc_g: g_bases = [Path(os.path.normpath(str(Path(mc_g[1]) if os.path.isabs(mc_g[1]) else (b / mc_g[1])))) for b in g_bases]; gi_i = mc_g[2]; continue
            gi_i += 1
        if "diff" in args:
            di = args.index("diff") + 1; gd_a, gd_d, gd_c = args[di:], dyns[di:], csubs_l[di:]
            if "--" in gd_a: dd_i = gd_a.index("--") + 1; gd_pos = [_expand_dyn_read(a, d, shell_vars, scs)[0] for a, d, scs in zip(gd_a[dd_i:], gd_d[dd_i:], gd_c[dd_i:])]
            else: gd_pos = [_expand_dyn_read(a, d, shell_vars, scs)[0] for a, d, scs in zip(gd_a, gd_d, gd_c) if not a.startswith("-")]
            base_out = any(not any(str(gb) == str(rt) or str(gb).startswith(str(rt).rstrip(os.sep) + os.sep) for rt in repo_tops) for gb in g_bases); path_out = ("--" not in gd_a or len(gd_pos) >= 2) and len(gd_pos) >= 2 and any(not any(str(rp) == str(rt) or str(rp).startswith(str(rt).rstrip(os.sep) + os.sep) for rt in repo_tops) for dp in gd_pos for rp in _resolve_target_paths(dp, tuple(g_bases))); is_git_noidx_diff = any(a.startswith("--") and len(a) >= 5 and "--no-index".startswith(a) for a in gd_a if a != "--") or base_out or path_out
    if cmd in ("grep", "egrep", "fgrep", "rg", "diff") or is_git_ugrep or is_git_noidx_diff:
        eff_gb = tuple(g_bases) if cmd == "git" else candidate_cwds; is_rec = (cmd == "git") or (cmd == "diff" and any(a in ("-r", "--recursive") or (a.startswith("-") and not a.startswith("--") and "r" in a[1:]) for a in args)) or (cmd in ("grep", "egrep", "fgrep") and any(a in ("-r", "-R", "--recursive", "--dereference-recursive") or (a.startswith("-") and not a.startswith("--") and any(c in a[1:] for c in "rR")) for a in args)) or (cmd == "rg" and any(a in ("--hidden", "-.", "--no-ignore", "--no-ignore-vcs") or (a.startswith("-") and not a.startswith("--") and "u" in a[1:]) for a in args)); excl_h = any(a.rstrip("/") in ("--exclude-dir=.harness", "--exclude=.harness") or a.startswith("--glob=!.harness") or (a in ("--exclude-dir", "--exclude") and i_g + 1 < len(args) and args[i_g + 1].rstrip("/") == ".harness") for i_g, a in enumerate(args)); st_i = (args.index("diff") + 1 if is_git_noidx_diff else (args.index("grep") + 1 if cmd == "git" else 0)); sub_a, sub_d, sub_c = args[st_i:], dyns[st_i:], csubs_l[st_i:]; g_pos = [(a, d, scs) for i_g, (a, d, scs) in enumerate(zip(sub_a, sub_d, sub_c)) if a != "--" and not (a.startswith("-") and ("--" not in sub_a or i_g < sub_a.index("--"))) and not (cmd != "git" and i_g > 0 and sub_a[i_g - 1] in ("-e", "-f", "-m", "-A", "-B", "-C", "-g", "--glob", "--exclude", "--exclude-dir", "--include"))]
        t_pairs = g_pos if (cmd == "diff" or is_git_noidx_diff) else (g_pos[1:] if len(g_pos) >= 2 else [(".", False, ())])
        for tp, td, tcs in (t_pairs or [(".", False, ())]):
            eff_tp, still_d = _expand_dyn_read(tp, td, shell_vars, tcs)
            if eff_tp == "*.safe_csub": continue
            if eff_tp not in (".", "./", ".."): _add("read", eff_tp, still_d, bases=eff_gb)
            rps_t = _resolve_target_paths(eff_tp, eff_gb)
            if any(".harness" in [x.lower() for x in rp.parts[-4:]] for rp in rps_t): _add("read", ".harness/secrets.env", False); continue
            if is_rec and not excl_h:
                if still_d: _add("read", ".harness/secrets.env", False); continue
                _add("read", eff_tp, False, bases=eff_gb)
                for rp in rps_t:
                    is_cwd_anc = any(str(cw) == str(rp) or str(cw).startswith(str(rp).rstrip(os.sep) + os.sep) for cw in eff_gb)
                    if eff_tp in (".", "./", "..") or is_cwd_anc or _safe_exists(rp / ".harness") or rp.name.lower() == ".harness": _add("read", ".harness/secrets.env", False)
    if cmd not in ("echo", "printf", "true", "false", ":", "cd", "command", "which", "whereis", "whence", "type", "alias", "trap", "source", ".", "export", "declare", "typeset", "local", "readonly", "unset", "set", *SHELL_BINARIES):
        git_read_ok = cmd == "git" and not any(x in args for x in ("diff", "grep", "archive", "bundle", "apply", "am", "hash-object", "cat-file", "blame", "--no-index"))
        if not git_read_ok:
            is_pure_r = cmd in PURE_READ_BINS or (cmd == "git" and any(x in args for x in ("diff", "grep", "cat-file", "blame", "hash-object")))
            for a, d, scs in zip(args, dyns, csubs_l):
                if a.startswith(("--exclude=", "--exclude-dir=", "--glob=!")): continue
                cand = (a.split("=", 1)[1] if (a.startswith("-") and "=" in a) else ("" if a.startswith("-") else a)).lstrip("@").strip()
                if not cand or cand.startswith(("http://", "https://")): continue
                eff_cand, eff_d = _expand_dyn_read(cand, d, shell_vars, scs)
                if eff_cand == "*.safe_csub": continue
                rps = _resolve_target_paths(eff_cand, candidate_cwds); low_tail = [eff_cand.lower(), *("/".join(p.parts[-4:]).lower() for p in rps)]; has_wild = eff_d or any(ch in eff_cand for ch in "*?[")
                if has_wild or any(any(tok in s for tok in (".harness", "secrets.env", ".git/", "/.git", ".gitconfig", "git/config", "/hooks", "husky", "agents.md")) for s in low_tail):
                    _add("read", cand, d, csubs=scs)
                    if not is_pure_r and cmd not in ("rm", "unlink", "rmdir", "mv", "cp", "install", "ln", "curl", "wget", "gh"): _add("write", cand, d)
    return touches
def _check_xargs(argv: list[str], arg_dyn: list[bool]) -> None:
    repl_toks, idx = set(), 1; v_longs = ("--max-args", "--max-lines", "--max-chars", "--max-procs", "--arg-file", "--delimiter", "--eof", "--process-slot-var")
    while idx < len(argv):
        a = argv[idx]
        if a == "--": idx += 1; break
        if not a.startswith("-") or a == "-": break
        m_ij = _match_opt(argv, idx, ("-I", "-J"), ())
        if m_ij: repl_toks.add(m_ij[1]); idx = m_ij[2]; continue
        if a.startswith("--replace="): repl_toks.add(a.split("=", 1)[1] or "{}"); idx += 1; continue
        if a in ("--replace", "-i") or (a.startswith("-i") and len(a) > 2): repl_toks.add(a[2:] if len(a) > 2 and a.startswith("-i") else "{}"); idx += 1; continue
        mv = _match_opt(argv, idx, ("-n", "-L", "-s", "-P", "-E", "-a", "-d", "-R", "-S"), v_longs)
        if mv: idx = mv[2]; continue
        idx += 2 if (not a.startswith("--") and len(a) > 1 and a[-1] in "nLsPEadRS" and all(c in "0tprx" for c in a[1:-1])) else 1
    if idx < len(argv):
        t_cmd, t_dyn = argv[idx], (arg_dyn[idx] if idx < len(arg_dyn) else False); t_base = os.path.basename(t_cmd)
        if t_dyn or t_cmd in repl_toks or "{}" in t_cmd: raise ShellSecurityError("Blocked 'xargs' with dynamic target command")
        if t_base in XARGS_RESTRICTED_BINS: raise ShellSecurityError(f"Blocked 'xargs' targeting restricted command '{t_base}'")
_SIMPLE_WRAP_SPECS: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], str, int]] = {
    "timeout": (("-k", "-s"), ("--kill-after", "--signal"), ("-v", "--verbose", "--foreground", "--preserve-status"), "v", 1),
    "gtimeout": (("-k", "-s"), ("--kill-after", "--signal"), ("-v", "--verbose", "--foreground", "--preserve-status"), "v", 1),
    "caffeinate": (("-t", "-w"), (), (), "dimsu", 0), "stdbuf": (("-i", "-o", "-e"), ("--input", "--output", "--error"), (), "", 0),
    "setsid": ((), (), ("--ctty", "--fork", "--wait"), "cfw", 0), "unbuffer": ((), (), ("-p",), "p", 0),
    "ionice": (("-c", "-n", "-p"), ("--class", "--classdata", "--pid"), ("-t", "--ignore", "-u"), "tu", 0),
    "chrt": (("-T", "-P", "-D"), ("--sched-runtime", "--sched-period", "--sched-deadline"), ("--all-tasks", "--batch", "--deadline", "--fifo", "--idle", "--other", "--pid", "--rr", "--reset-on-fork", "--verbose"), "abdfimoprRv", 2),
}
def _unwrap_exec_spec(base: str, wlist: list[_Word], eff_env: dict[str, str], cur_cwd: Path, cwd_ovr: Optional[Path]) -> Optional[tuple[list[_Word], Optional[Path], Optional[str], list[RedirectOp]]]:
    s_args, idx, redirs = [w.value for w in wlist], 1, []
    def _c_opts(v_s: tuple[str, ...], v_l: tuple[str, ...], fl_l: tuple[str, ...], fl_c: str) -> int:
        i = 1
        while i < len(wlist):
            v = s_args[i]
            if v == "--": return i + 1
            m = _match_opt(s_args, i, v_s, v_l)
            if m: i = m[2]; continue
            if v in fl_l or (v.startswith("-") and not v.startswith("--") and len(v) > 1 and all(c in fl_c for c in v[1:])): i += 1; continue
            break
        return i
    if base in _SIMPLE_WRAP_SPECS:
        vs, vl, fl, fc, mode = _SIMPLE_WRAP_SPECS[base]; idx = _c_opts(vs, vl, fl, fc)
        if base == "setsid" and any(x in ("-f", "--fork") or (x.startswith("-") and not x.startswith("--") and "f" in x[1:] and all(c in "cfw" for c in x[1:])) for x in s_args[1:idx]): raise ShellSecurityError("Blocked background detachment via 'setsid -f/--fork'")
        if mode == 1: return (wlist[idx + 1 :], cwd_ovr, None, redirs) if idx < len(wlist) else None
        if mode == 2 and idx < len(wlist) and s_args[idx].lstrip("+-").isdigit(): idx += 1
        return (wlist[idx:], cwd_ovr, None, redirs) if (mode == 0 or idx < len(wlist)) else None
    if base == "taskset": has_c = any(x in ("-c", "--cpu-list") or x.startswith(("-c", "--cpu-list=")) for x in s_args[1:]); idx = _c_opts(("-c",), ("--cpu-list",), ("-a", "--all-tasks", "-p", "--pid"), "ap") + (0 if has_c else 1); return (wlist[idx:], cwd_ovr, None, redirs) if idx < len(wlist) else None
    if base == "arch":
        while idx < len(wlist):
            v = s_args[idx]
            if v == "--": idx += 1; break
            if v in ("-32", "-64", "-arm64", "-arm64e", "-x86_64", "-x86_64h", "-i386", "-c"):
                if v == "-c": eff_env.clear()
                idx += 1; continue
            md = _match_opt(s_args, idx, ("-d", "-e", "-arch"), ())
            if not md: break
            if md[0] == "-d": eff_env.pop(md[1], None)
            elif md[0] == "-e": k, _, val = md[1].partition("="); _check_env_var_name(k); eff_env[k] = val
            idx = md[2]
        return (wlist[idx:], cwd_ovr, None, redirs) if idx < len(wlist) else None
    if base == "xcrun":
        if any(x in ("-f", "--find", "--show-sdk-path", "--show-sdk-version", "--show-sdk-build-version", "--show-sdk-platform-path", "--show-sdk-platform-version", "--version", "-h", "--help") for x in s_args[1:] if x != "--"): return None
        idx = _c_opts(("-sdk", "-toolchain"), ("--sdk", "--toolchain"), ("-k", "--kill-cache", "-n", "--no-cache", "-l", "--log", "-v", "--verbose", "-r", "--run"), "knlvr"); return (wlist[idx:], cwd_ovr, None, redirs) if idx < len(wlist) else None
    if base == "doas":
        sh_m = any(x.startswith("-") and not x.startswith("--") and "s" in x[1:] and all(c in "nsL" for c in x[1:]) for x in s_args[1:]); idx = _c_opts(("-u", "-C", "-a"), (), (), "nsL"); rem = wlist[idx:]
        if sh_m and not rem: raise ShellSecurityError("Blocked interactive 'doas -s' shell execution")
        return ([], cwd_ovr, " ".join(x.value for x in rem), redirs) if sh_m else (rem, cwd_ovr, None, redirs)
    if base == "chroot":
        skip_cd = "--skip-chdir" in s_args[1:]; idx = _c_opts((), ("--userspec", "--groups"), ("--skip-chdir",), "")
        if idx >= len(wlist) or idx + 1 >= len(wlist): raise ShellSecurityError("Blocked malformed or interactive 'chroot' execution")
        if wlist[idx].has_dynamic: raise ShellSecurityError("Blocked dynamic directory override in chroot")
        nr = wlist[idx].value; return (wlist[idx + 1 :], (cwd_ovr if skip_cd else (Path(nr) if os.path.isabs(nr) else (cur_cwd / nr))), None, redirs)
    if base == "flock":
        while idx < len(wlist):
            if s_args[idx] == "--": idx += 1; break
            mc = _match_opt(s_args, idx, ("-c",), ("--command",))
            if mc: return ([], cwd_ovr, mc[1], redirs)
            mf = _match_opt(s_args, idx, ("-w", "-E"), ("--timeout", "--wait", "--conflict-exit-code"))
            if mf: idx = mf[2]; continue
            if s_args[idx] in ("--shared", "--exclusive", "--unlock", "--nonblock", "--nb", "--no-fork", "--close", "--verbose") or (s_args[idx].startswith("-") and not s_args[idx].startswith("--") and len(s_args[idx]) > 1 and all(c in "sxeunFov" for c in s_args[idx][1:])): idx += 1; continue
            break
        if idx < len(wlist):
            if not s_args[idx].isdigit(): redirs.append(RedirectOp(op=">", target=s_args[idx], has_dynamic=wlist[idx].has_dynamic))
            idx += 1
        mc2 = _match_opt(s_args, idx, ("-c",), ("--command",)) if idx < len(wlist) else None; return ([], cwd_ovr, mc2[1], redirs) if mc2 else (wlist[idx:], cwd_ovr, None, redirs)
    if base == "script":
        sh_cmd: Optional[str] = None
        while idx < len(wlist):
            if s_args[idx] == "--": idx += 1; break
            mc = _match_opt(s_args, idx, ("-c",), ("--command",))
            if mc: sh_cmd, idx = mc[1], mc[2]; continue
            ms = _match_opt(s_args, idx, ("-t", "-O", "-o", "-I", "-B", "-T"), ("--output-limit", "--log-out", "--log-in", "--log-io", "--log-timing", "--timing"))
            if ms:
                if ms[0] not in ("-t", "--output-limit"): redirs.append(RedirectOp(op=">", target=ms[1]))
                idx = ms[2]; continue
            if s_args[idx] in ("--append", "--return", "--flush", "--force", "--quiet") or (s_args[idx].startswith("-") and not s_args[idx].startswith("--") and len(s_args[idx]) > 1 and all(c in "adefkpqrF" for c in s_args[idx][1:])): idx += 1; continue
            break
        rem = wlist[idx:]
        if rem: redirs.append(RedirectOp(op=">", target=rem[0].value, has_dynamic=rem[0].has_dynamic))
        if sh_cmd is not None: return ([], cwd_ovr, sh_cmd, redirs)
        if len(rem) >= 2: return (rem[1:], cwd_ovr, None, redirs)
        raise ShellSecurityError("Blocked interactive 'script' shell session")
    if base in ("npx", "bunx", "uvx"):
        while idx < len(wlist):
            if s_args[idx] == "--": idx += 1; break
            mc = _match_opt(s_args, idx, ("-c",), ("--call",))
            if mc: return ([], cwd_ovr, mc[1], redirs)
            mp = _match_opt(s_args, idx, ("-p", "-w"), ("--package", "--with", "--python", "--directory", "--from"))
            if mp:
                if mp[0] == "--directory": cwd_ovr = Path(mp[1]) if os.path.isabs(mp[1]) else (cur_cwd / mp[1])
                idx = mp[2]; continue
            if s_args[idx].startswith("-"): idx += 1; continue
            break
        return (wlist[idx:], cwd_ovr, None, redirs) if idx < len(wlist) else None
    if base == "uv":
        new_c = cwd_ovr
        while idx < len(wlist):
            md = _match_opt(s_args, idx, (), ("--directory", "--project"))
            if md: new_c, idx = (Path(md[1]) if os.path.isabs(md[1]) else (cur_cwd / md[1])), md[2]; continue
            if s_args[idx].startswith("-"): idx += 1; continue
            break
        if idx < len(wlist) and s_args[idx] == "tool" and idx + 1 < len(wlist) and s_args[idx + 1] == "run": idx += 2
        elif idx < len(wlist) and s_args[idx] == "run": idx += 1
        else: return None
        while idx < len(wlist):
            if s_args[idx] == "--": idx += 1; break
            mu = _match_opt(s_args, idx, ("-p", "-w"), ("--python", "--with", "--with-requirements", "--env-file", "--directory", "--project", "--package"))
            if mu:
                if mu[0] in ("--directory", "--project"): new_c = Path(mu[1]) if os.path.isabs(mu[1]) else (cur_cwd / mu[1])
                idx = mu[2]; continue
            if s_args[idx].startswith("-"): idx += 1; continue
            break
        return (wlist[idx:], new_c, None, redirs) if idx < len(wlist) else None
    if base in ("npm", "pnpm", "yarn", "bun"):
        new_c, sh_mode = cwd_ovr, False
        while idx < len(wlist):
            md = _match_opt(s_args, idx, ("-C", "-F", "-w"), ("--prefix", "--dir", "--cwd", "--filter", "--workspace", "--userconfig", "--registry", "--loglevel", "--config"))
            if md:
                if md[0] in ("-C", "--prefix", "--dir", "--cwd"): new_c = Path(md[1]) if os.path.isabs(md[1]) else (cur_cwd / md[1])
                idx = md[2]; continue
            if s_args[idx] in ("-c", "--shell-mode"): sh_mode = True; idx += 1; continue
            if s_args[idx].startswith("-"): idx += 1; continue
            break
        sub_r = s_args[idx] if idx < len(wlist) else ""
        if base == "yarn" and sub_r == "workspace" and idx + 2 < len(wlist): idx += 2; sub_r = s_args[idx]
        elif base == "yarn" and sub_r == "workspaces" and idx + 1 < len(wlist) and s_args[idx + 1] == "foreach":
            idx += 2
            while idx < len(wlist):
                if s_args[idx] == "--": idx += 1; break
                mf = _match_opt(s_args, idx, (), ("--from", "--include", "--exclude", "--jobs"))
                if mf: idx = mf[2]; continue
                if s_args[idx].startswith("-"): idx += 1; continue
                break
            return (wlist[idx:], new_c, None, redirs) if idx < len(wlist) else None
        if base == "npm" and sub_r == "explore":
            idx += 1
            while idx < len(wlist) and s_args[idx].startswith("-"): me = _match_opt(s_args, idx, ("-w",), ("--workspace", "--shell")); idx = me[2] if me else (idx + 1)
            if idx < len(wlist): idx += 1
            if idx < len(wlist) and s_args[idx] == "--": idx += 1
            return ([], new_c, " ".join(w.value for w in wlist[idx:]), redirs) if idx < len(wlist) else None
        is_exec_sub = (base in ("npm", "pnpm", "yarn") and sub_r == "exec") or (base in ("pnpm", "yarn") and sub_r == "dlx") or (base == "yarn" and sub_r == "node") or (base in ("bun", "npm") and sub_r == "x") or (base == "bun" and sub_r == "run" and idx + 1 < len(wlist) and os.path.basename(s_args[idx + 1]) in XARGS_RESTRICTED_BINS)
        if not is_exec_sub: return None
        idx += 1
        while idx < len(wlist):
            if s_args[idx] == "--": idx += 1; break
            if base == "pnpm" and s_args[idx] in ("-c", "--shell-mode"): sh_mode = True; idx += 1; continue
            mc = _match_opt(s_args, idx, ("-c",), ("--call", "--shell-mode"))
            if mc: return ([], new_c, mc[1], redirs)
            mp = _match_opt(s_args, idx, ("-p", "-F", "-w"), ("--package", "--prefix", "--dir", "--cwd", "--filter", "--workspace"))
            if mp: idx = mp[2]; continue
            if s_args[idx].startswith("-"): idx += 1; continue
            break
        if idx >= len(wlist): return None
        return ([], new_c, " ".join(w.value for w in wlist[idx:]), redirs) if sh_mode else (wlist[idx:], new_c, None, redirs)
    return None
def _unwrap_command_words(words: list[_Word], cur_env: dict[str, str], cur_cwd: Path) -> tuple[list[_Word], list[str], dict[str, str], Optional[Path], Optional[str], list[RedirectOp]]:
    wlist, wrappers, eff_env, cwd_ovr, splits, extra_redirs = list(words), [], dict(cur_env), None, 0, []
    while wlist:
        w0 = wlist[0]
        if w0.has_ansi_c: raise ShellSecurityError("Blocked ANSI-C quoting in command position")
        if w0.has_dynamic: raise ShellSecurityError("Blocked dynamic expansion in command position")
        if w0.has_unquoted_glob or w0.has_seq_brace: raise ShellSecurityError("Blocked glob or brace expansion in command position")
        cmd_val = w0.value[1:] if (w0.starts_unquoted_eq and len(w0.value) > 1) else w0.value
        if cmd_val != w0.value: wlist[0] = _Word(value=cmd_val, raw=w0.raw, quoted_any=w0.quoted_any)
        base = os.path.basename(cmd_val)
        if base in ("noglob", "nocorrect", "coproc") or cmd_val == "-": wrappers.append(base or "-"); wlist = wlist[1:]
        elif base == "repeat" and len(wlist) >= 3 and wlist[1].value.isdigit(): wrappers.append("repeat"); wlist = wlist[2:]
        elif base in ("builtin", "nohup"): wrappers.append(base); wlist = wlist[2:] if (len(wlist) >= 2 and wlist[1].value == "--") else wlist[1:]
        elif base in EXEC_WRAPPER_BINS:
            ew = _unwrap_exec_spec(base, wlist, eff_env, cur_cwd, cwd_ovr)
            if ew is None: break
            nw, cwd_ovr, sh_s, rds = ew; wrappers.append(base); extra_redirs.extend(rds)
            if sh_s is not None: return [], wrappers, eff_env, cwd_ovr, sh_s, extra_redirs
            wlist = nw
        elif base == "command":
            idx, lookup = 1, False
            while idx < len(wlist) and wlist[idx].value.startswith("-"):
                v = wlist[idx].value; idx += 1
                if v == "--": break
                lookup = lookup or any(c in ("v", "V") for c in v[1:])
            if lookup: break
            wrappers.append("command"); wlist = wlist[idx:]
        elif base in ("exec", "time", "nice"):
            idx = 1
            if base == "time" and cmd_val == "time" and not w0.quoted_any:
                if idx < len(wlist) and ((not wlist[idx].quoted_any and wlist[idx].value == "-p") or wlist[idx].value == "--"): idx += 1
            else:
                while idx < len(wlist):
                    v = wlist[idx].value
                    if v == "--": idx += 1; break
                    if ((base == "exec" and v in ("-a", "-ca", "-la")) or (base == "time" and v in ("-o", "--output", "-f", "--format", "-ao")) or (base == "nice" and v in ("-n", "--adjustment"))) and idx + 1 < len(wlist): idx += 2
                    elif base == "exec" and v in ("-c", "-l", "-cl", "-lc"):
                        if "c" in v: eff_env.clear()
                        idx += 1
                    elif (base == "time" and (v.startswith(("--output=", "--format=")) or v in ("-p", "-v", "-q", "-a"))) or (base == "nice" and (v.startswith("--adjustment=") or re.fullmatch(r"-(?:n)?[+-]?\d+", v))): idx += 1
                    else: break
            if base == "exec" and idx >= len(wlist): break
            wrappers.append(base); wlist = wlist[idx:]
        elif base == "sudo":
            idx, sh_mode = 1, False; vf = ("-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-D", "--chdir", "-C", "-T", "-U", "--other-user")
            while idx < len(wlist):
                v = wlist[idx].value
                if v == "--": idx += 1; break
                if "=" in v and not v.startswith("-"): k, val = v.split("=", 1); _check_env_var_name(k); eff_env[k], idx = val, idx + 1
                elif v in vf and idx + 1 < len(wlist):
                    if v in ("-D", "--chdir"):
                        if wlist[idx + 1].has_dynamic: raise ShellSecurityError("Blocked dynamic directory override in sudo")
                        pa = wlist[idx + 1].value; cwd_ovr = Path(pa) if os.path.isabs(pa) else (cur_cwd / pa)
                    idx += 2
                elif v.startswith(("--user=", "--group=", "--host=", "--prompt=", "--chdir=", "--other-user=")): idx += 1
                elif v.startswith("-") and not v.startswith("--") and len(v) > 1: sh_mode = sh_mode or ("s" in v[1:] or "i" in v[1:]); idx += 2 if (v[-1] in "ughpDCTU" and idx + 1 < len(wlist)) else 1
                else: break
            wrappers.append("sudo"); rem = wlist[idx:]
            while rem and "=" in rem[0].value and not rem[0].value.startswith("-"): k, val = rem[0].value.split("=", 1); _check_env_var_name(k); eff_env[k], rem = val, rem[1:]
            if sh_mode and rem: return [], wrappers, eff_env, cwd_ovr, " ".join(x.value for x in rem), extra_redirs
            wlist = rem
        elif base == "env":
            idx, extra_front, s_args = 1, [], [w.value for w in wlist]
            def _add_s(sv: str, is_d: bool) -> None:
                nonlocal splits; splits += 1
                if splits > MAX_ENV_SPLIT_DEPTH: raise ShellSecurityError(f"Blocked env -S exceeding max recursive split-string depth ({MAX_ENV_SPLIT_DEPTH})")
                if is_d: raise ShellSecurityError("Blocked dynamic expansion in command position (env -S)")
                extra_front.extend(_split_env_s(sv))
            while idx < len(wlist):
                w, v = wlist[idx], wlist[idx].value
                if v == "--": idx += 1; break
                if v in ("-", "-i", "--ignore-environment"): eff_env.clear(); idx += 1; continue
                if v in ("-0", "--null", "-v", "--debug", "--ignore-signal", "--block-signal", "--default-signal") or v.startswith(("--ignore-signal=", "--block-signal=", "--default-signal=")): idx += 1; continue
                mu = _match_opt(s_args, idx, ("-u",), ("--unset",))
                if mu: eff_env.pop(mu[1], None); idx = mu[2]; continue
                mp = _match_opt(s_args, idx, ("-P", "-a"), ("--altpath", "--argv0"))
                if mp: idx = mp[2]; continue
                mc = _match_opt(s_args, idx, ("-C",), ("--chdir",))
                if mc:
                    if w.has_dynamic or (not mc[3] and wlist[idx + 1].has_dynamic): raise ShellSecurityError("Blocked dynamic directory override in env -C")
                    cwd_ovr, idx = (Path(mc[1]) if os.path.isabs(mc[1]) else (cur_cwd / mc[1])), mc[2]; continue
                ms = _match_opt(s_args, idx, ("-S",), ("--split-string",))
                if ms: _add_s(ms[1], w.has_dynamic or (not ms[3] and wlist[idx + 1].has_dynamic)); idx = ms[2]; continue
                if v.startswith("-") and not v.startswith("--") and len(v) > 1 and "=" not in v:
                    rest, consumed = v[1:], False
                    for pc, ce in enumerate(rest):
                        tail = rest[pc + 1 :]
                        if ce == "i": eff_env.clear()
                        elif ce == "u": eff_env.pop(tail if tail else (wlist[idx + 1].value if idx + 1 < len(wlist) else ""), None); idx += 0 if tail else 1; consumed = True; break
                        elif ce == "S":
                            if tail: _add_s(tail, w.has_dynamic)
                            elif idx + 1 < len(wlist): _add_s(wlist[idx + 1].value, wlist[idx + 1].has_dynamic); idx += 1
                            consumed = True; break
                    if consumed or all(c in "iv0" for c in rest): idx += 1; continue
                break
            comb = extra_front + wlist[idx:]
            if extra_front and comb and comb[0].value.startswith("-"): wlist = [_Word(value="env", raw="env"), *comb]; continue
            j = 0
            while j < len(comb) and "=" in comb[j].value: k, val = comb[j].value.split("=", 1); _check_env_var_name(k); eff_env[k], j = val, j + 1
            wrappers.append("env"); wlist = comb[j:]
        else: break
    return wlist, wrappers, eff_env, cwd_ovr, None, extra_redirs
def _normalize_api_path(raw_path: str) -> str:
    parts: list[str] = []
    for seg in urllib.parse.unquote(raw_path).strip().split("/"):
        if seg == "..":
            if parts: parts.pop()
        elif seg and seg != ".": parts.append(seg.lower())
    return "/" + "/".join(parts)
def _is_github_mutation_path(norm_path: str) -> bool:
    if norm_path == "/graphql" or norm_path.startswith("/graphql/"): return True
    m = re.match(r"^/repos/[^/]+/[^/]+/(.+)$", norm_path)
    if not m: return False
    t = m.group(1); return any(t == p or t.startswith(p + "/") for p in ("pulls", "merges", "merge-upstream", "contents")) or t.startswith("git/refs")
def _url_targets_github_mutation(raw_url: str, globbing_on: bool = True) -> bool:
    urls = [re.sub(r"\[([A-Za-z0-9])-\1\]", r"\1", raw_url)] if globbing_on else [raw_url]; exploded = False
    while globbing_on:
        nxt_b, changed = [], False
        for item in urls:
            m = re.search(r"\{([^{}]*)\}", item)
            if not m: nxt_b.append(item); continue
            changed = True
            for a in m.group(1).split(","):
                nxt_b.append(item[: m.start()] + a + item[m.end() :])
                if len(nxt_b) > 32: exploded = True; break
            if exploded: break
        urls = nxt_b
        if not changed or exploded: break
    if exploded and "github" in raw_url.lower(): return True
    for u in urls:
        try: p = urllib.parse.urlsplit(u if "://" in u else f"https://{u}")
        except ValueError: continue
        netloc = p.netloc.rsplit("@", 1)[-1]; host = (netloc if "]" in netloc else netloc.split(":", 1)[0]).rstrip(".").lower()
        if globbing_on: host = re.sub(r"\[([a-z0-9])-\1\]", r"\1", host)
        if host == "api.github.com" and _is_github_mutation_path(_normalize_api_path(p.path)): return True
    return False
def parse_gh_invocation(argv: list[str], arg_dyn: Optional[list[bool]] = None) -> dict[str, Any]:
    """Classify gh CLI commands and enforce gh alias / gh api write bypass blocks."""
    args, dyns = argv[1:], (arg_dyn[1:] if (arg_dyn and len(arg_dyn) == len(argv)) else [False] * (len(argv) - 1)); idx, repo_ovr = 0, ""
    while idx < len(args) and args[idx].startswith("-"):
        mr = _match_opt(args, idx, ("-R",), ("--repo",))
        if mr: repo_ovr, idx = mr[1], mr[2]; continue
        mh = _match_opt(args, idx, (), ("--hostname",)); idx = mh[2] if mh else (idx + 1)
    if idx >= len(args): return {"kind": "other"}
    sub, rest, rest_dyn = args[idx], args[idx + 1 :], dyns[idx + 1 :]
    if sub == "alias" and rest and rest[0] in ("set", "import"): raise ShellSecurityError("Blocked 'gh alias' modification")
    if sub == "pr":
        j, action, head_ovr, base_ovr = 0, "", "", ""
        while j < len(rest):
            mr = _match_opt(rest, j, ("-R",), ("--repo",))
            if mr: repo_ovr, j = mr[1], mr[2]; continue
            mh = _match_opt(rest, j, ("-H",), ("--head",))
            if mh: head_ovr, j = mh[1], mh[2]; continue
            mb = _match_opt(rest, j, ("-B",), ("--base",))
            if mb: base_ovr, j = mb[1], mb[2]; continue
            ms = _match_opt(rest, j, ("-t", "-b", "-F", "-l", "-a", "-r", "-m", "-p", "-T"), ("--title", "--body", "--body-file", "--label", "--assignee", "--reviewer", "--milestone", "--project", "--template", "--recover"))
            if ms: j = ms[2]; continue
            if not rest[j].startswith("-") and not action: action = rest[j]
            j += 1
        kind = f"pr_{action}" if action in ("create", "merge") else "pr_other"; return {"kind": kind, "repo": repo_ovr, "head": head_ovr, "base": base_ovr}
    if sub != "api": return {"kind": "other"}
    method, has_body, fields, endpoint, ep_dyn, stop, k = None, False, [], None, False, False, 0
    while k < len(rest):
        a, d = rest[k], rest_dyn[k]
        if not stop and a == "--": stop, k = True, k + 1; continue
        if not stop:
            mm = _match_opt(rest, k, ("-X",), ("--method",))
            if mm: method, k = mm[1].upper(), mm[2]; continue
            mf = _match_opt(rest, k, ("-f", "-F"), ("--field", "--raw-field"))
            if mf: has_body, k = True, mf[2]; fields.append((mf[1], d if mf[3] else rest_dyn[k - 1])); continue
            mi = _match_opt(rest, k, (), ("--input",))
            if mi: has_body, k = True, mi[2]; continue
            ms = _match_opt(rest, k, ("-H", "-q", "-t"), ("--header", "--jq", "--template", "--hostname", "--cache"))
            if ms: k = ms[2]; continue
            if a.startswith("--"): k += 1; continue
            if a.startswith("-") and len(a) > 1:
                body, k = a[1:], k + 1
                for pc, cg in enumerate(body):
                    tail = body[pc + 1 :]
                    if cg == "X": method, k = (tail if tail else (rest[k] if k < len(rest) else "")).upper(), k + (0 if tail else 1); break
                    if cg in ("f", "F"): has_body = True; fields.append((tail, d) if tail else ((rest[k], rest_dyn[k]) if k < len(rest) else ("", False))); k += 0 if tail else 1; break
                    if cg in ("H", "q", "t"): k += 0 if tail else 1; break
                continue
        if endpoint is None: endpoint, ep_dyn = a, d
        k += 1
    eff_m, norm_ep = method or ("POST" if has_body else "GET"), _normalize_api_path(endpoint or "")
    if norm_ep == "/graphql" or norm_ep.startswith("/graphql/"):
        if eff_m in ("GET", "HEAD") and not fields: return {"kind": "api_read"}
        qv = [(fv.split("=", 1)[1], fd) for fv, fd in fields if fv.startswith("query=")]
        if not qv or any(fd or q.startswith("@") or "mutation" in q.lower() for q, fd in qv): raise ShellSecurityError("Blocked 'gh api graphql' mutation or dynamic query")
        return {"kind": "api_read"}
    if eff_m not in ("GET", "HEAD"):
        if ep_dyn or not endpoint: raise ShellSecurityError("Blocked 'gh api' write request to dynamic endpoint")
        if _is_github_mutation_path(norm_ep): raise ShellSecurityError(f"Blocked 'gh api' write request to '{norm_ep}'")
    return {"kind": "api_read"}
def _unquote_cfg_val(raw_v: str) -> str:
    if not raw_v: return ""
    if raw_v.startswith('"'):
        buf, i, em = [], 1, {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"'}
        while i < len(raw_v) and raw_v[i] != '"':
            if raw_v[i] == "\\":
                if i + 1 < len(raw_v): buf.append(em.get(raw_v[i + 1], raw_v[i + 1]))
                i += 2
            else: buf.append(raw_v[i]); i += 1
        return "".join(buf)
    return raw_v[1:-1] if (raw_v.startswith("'") and raw_v.endswith("'") and len(raw_v) >= 2) else raw_v.split()[0]
def _read_checked_cfg(path: Path, prior_written: set[Path], label: str) -> str:
    try: st = os.stat(path)
    except OSError as exc: raise ShellSecurityError(f"Blocked uninspectable '{label}'") from exc
    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_CONFIG_FILE_BYTES or path.resolve() in prior_written or Path(os.path.normpath(str(path))) in prior_written: raise ShellSecurityError(f"Blocked uninspectable '{label}'")
    try: return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc: raise ShellSecurityError(f"Blocked uninspectable '{label}'") from exc
def _parse_curl_cfg(cfg_path: Path, curl_cwd: Path, prior_written: set[Path], depth: int = 0) -> list[tuple[str, bool]]:
    if depth > 4: raise ShellSecurityError("Blocked uninspectable 'curl --config' exceeding max nesting")
    tokens: list[tuple[str, bool]] = []
    for raw_line in _read_checked_cfg(cfg_path, prior_written, "curl --config").splitlines():
        s = raw_line.lstrip(" \t")
        if not s or s.startswith("#"): continue
        if s.startswith("-"):
            i, n = 0, len(s)
            while i < n:
                while i < n and s[i] in (" ", "\t"): i += 1
                if i >= n: break
                if s[i] == '"':
                    tokens.append((_unquote_cfg_val(s[i:]), True)); i += 1
                    while i < n and s[i] != '"': i += 2 if s[i] == "\\" else 1
                    i += 1
                elif s[i] == "'": eq = s.find("'", i + 1); tokens.append((s[i + 1 :] if eq < 0 else s[i + 1 : eq], True)); i = n if eq < 0 else eq + 1
                else:
                    j = i
                    while j < n and s[j] not in (" ", "\t"): j += 1
                    tokens.append((s[i:j], True)); i = j
        else:
            m = re.match(r"^([A-Za-z0-9_-]+)(?:[ \t]*[=:][ \t]*|[ \t]+)(.*)$", s)
            if not m: tokens.append(("--" + s.strip(), True)); continue
            opt_n, val = m.group(1).lower(), _unquote_cfg_val(m.group(2).strip())
            if opt_n == "variable" or opt_n.startswith("expand-"): raise ShellSecurityError("Blocked uninspectable 'curl --config' variable expansion")
            if opt_n in ("config", "k"): tokens.extend(_parse_curl_cfg(Path(val) if os.path.isabs(val) else (curl_cwd / val), curl_cwd, prior_written, depth + 1))
            else: tokens.extend(((f"--{opt_n}", True), (val, True)))
    return tokens
def _validate_curl(argv: list[str], curl_cwd: Path, prior_written: set[Path], in_pipeline: bool) -> None:
    stream: list[tuple[str, bool]] = [(a, False) for a in argv[1:]]; idx, stop, glob_on, get_f, exp_m, has_d, has_u = 0, False, True, False, None, False, False; vars_map, urls = {}, []
    def _check_op() -> None:
        eff = "PUT" if has_u else (exp_m or ("GET" if get_f else ("POST" if has_d else "GET")))
        for u, fcfg in urls:
            if _url_targets_github_mutation(u, globbing_on=glob_on):
                if fcfg: raise ShellSecurityError("Blocked 'curl' config file targeting GitHub API")
                if eff not in ("GET", "HEAD"): raise ShellSecurityError("Blocked 'curl' write request to GitHub API")
    def _exp_v(s: str) -> str: return re.sub(r"\{\{([A-Za-z0-9_]+)\}\}", lambda m: vars_map.get(m.group(1), m.group(0)), s)
    while idx < len(stream):
        tok, fcfg = stream[idx]; idx += 1
        if not stop and tok in ("--next", "-:"): _check_op(); get_f, exp_m, has_d, has_u, urls = False, None, False, False, []
        elif not stop and tok == "--": stop = True
        elif stop or not tok.startswith("-") or tok == "-": urls.append((tok, fcfg))
        elif tok.startswith("--"):
            opt, has_eq, val = tok.partition("=")
            if opt == "--expand-config": raise ShellSecurityError("Blocked uninspectable 'curl --expand-config'")
            if opt in ("--globoff", "--no-globoff"): glob_on = (opt == "--no-globoff")
            elif opt in ("--get", "--no-get"): get_f = (opt == "--get")
            elif opt in ("--url", "--expand-url"):
                if not has_eq and idx < len(stream): val, ucfg = stream[idx]; idx += 1
                else: ucfg = fcfg
                urls.append((_exp_v(val) if opt == "--expand-url" else val, fcfg or ucfg))
            elif opt in CURL_ARG_LONG:
                if not has_eq:
                    if idx >= len(stream): break
                    val, _ = stream[idx]; idx += 1
                if opt == "--variable" and "=" in val: vk, vv = val.split("=", 1); vars_map[vk] = vv
                elif opt in ("--request", "--expand-request"): exp_m = (_exp_v(val) if opt == "--expand-request" else val).upper()
                elif opt in ("--data", "--data-raw", "--data-binary", "--data-ascii", "--data-urlencode", "--form", "--form-string", "--expand-data"): has_d = True
                elif opt == "--upload-file": has_u = True
                elif opt == "--config":
                    if val == "-" or _is_stdin_fd_path(val) or in_pipeline: raise ShellSecurityError("Blocked uninspectable 'curl --config' from stdin")
                    stream[idx:idx] = _parse_curl_cfg(Path(val) if os.path.isabs(val) else (curl_cwd / val), curl_cwd, prior_written)
        else:
            body = tok[1:]
            for pos, cc in enumerate(body):
                if cc == "g": glob_on = False
                elif cc == "G": get_f = True
                elif cc in CURL_NOARG_SHORT: continue
                elif cc in CURL_ARG_SHORT:
                    tail = body[pos + 1 :]; av = tail if tail else (stream[idx][0] if idx < len(stream) else ""); idx += 0 if tail or idx >= len(stream) else 1
                    if cc == "X": exp_m = av.upper()
                    elif cc in ("d", "F"): has_d = True
                    elif cc == "T": has_u = True
                    elif cc == "K":
                        if av == "-" or _is_stdin_fd_path(av): raise ShellSecurityError("Blocked uninspectable 'curl --config' from stdin")
                        stream[idx:idx] = _parse_curl_cfg(Path(av) if os.path.isabs(av) else (curl_cwd / av), curl_cwd, prior_written)
                    break
                else: break
    _check_op()
def _validate_wget(argv: list[str], wget_cwd: Path, prior_written: set[Path]) -> None:
    args, is_write, urls, input_files, stop, idx = argv[1:], False, [], [], False, 0
    def _apply_kv(key: str, val: str) -> None:
        nonlocal is_write; nk = key.strip().lower().replace("_", "").replace("-", ""); v = _unquote_cfg_val(val.strip()) if val.strip()[:1] in ('"', "'") else val.strip()
        if nk in ("postdata", "postfile", "bodydata", "bodyfile") or (nk in ("method", "request") and v.upper() not in ("GET", "HEAD", "")): is_write = True
        elif nk in ("input", "inputfile") and v: input_files.append(v)
    while idx < len(args):
        a = args[idx]; idx += 1
        if not stop and a == "--": stop = True
        elif stop or not a.startswith("-") or a == "-": urls.append(a)
        elif a.startswith("--"):
            opt, has_eq, val = a.partition("=")
            if opt in WGET_ARG_LONG:
                if not has_eq and idx < len(args): val, idx = args[idx], idx + 1
                if opt in ("--post-data", "--post-file", "--body-data", "--body-file"): is_write = True
                elif opt == "--method": is_write = val.upper() not in ("GET", "HEAD")
                elif opt == "--input-file": input_files.append(val)
                elif opt == "--config":
                    for rln in _read_checked_cfg(Path(val) if os.path.isabs(val) else (wget_cwd / val), prior_written, "wget --config").splitlines():
                        m = re.match(r"^\s*([A-Za-z0-9_-]+)[ \t]*[=:][ \t]*(.*)$", rln)
                        if m and not rln.lstrip().startswith("#"): _apply_kv(m.group(1), m.group(2))
                elif opt == "--execute" and "=" in val: _apply_kv(*val.split("=", 1))
        else:
            body = a[1:]
            for pc, cw in enumerate(body):
                if cw in WGET_ARG_SHORT:
                    tail = body[pc + 1 :]; av = tail if tail else (args[idx] if idx < len(args) else ""); idx += 0 if tail or idx >= len(args) else 1
                    if cw == "i": input_files.append(av)
                    elif cw == "e" and "=" in av: _apply_kv(*av.split("=", 1))
                    break
    for inf in input_files:
        for ru in _read_checked_cfg(Path(inf) if os.path.isabs(inf) else (wget_cwd / inf), prior_written, "wget --input-file").splitlines():
            if is_write and ru.strip() and not ru.strip().startswith("#") and _url_targets_github_mutation(ru.strip(), globbing_on=False):
                raise ShellSecurityError("Blocked 'wget' input file targeting GitHub API")
    if is_write and any(_url_targets_github_mutation(u, globbing_on=False) for u in urls): raise ShellSecurityError("Blocked 'wget' write request to GitHub API")
def parse_git_invocation(seg: ParsedSegment) -> Optional[GitInvocation]:
    """Parse git global options (-C, --git-dir, --work-tree, -c, --config-env) and validate git config/clone safety."""
    if not seg.argv or os.path.basename(seg.argv[0]) != "git": return None
    args = seg.argv[1:]; c_dirs, configs, idx, subcommand, sub_args = [], [], 0, "", []; git_dir, work_tree = seg.effective_env.get("GIT_DIR"), seg.effective_env.get("GIT_WORK_TREE")
    if git_dir == "__DYNAMIC__": raise ShellSecurityError("Blocked dynamic --git-dir / GIT_DIR override")
    while idx < len(args):
        a = args[idx]; a_dyn = seg.arg_dynamic[idx + 1] if (idx + 1 < len(seg.arg_dynamic)) else False
        if a == "--":
            if idx + 1 < len(args): subcommand, sub_args = args[idx + 1], args[idx + 2 :]
            break
        a_opt = a.split("=", 1)[0]
        if a_opt.startswith("--") and len(a_opt) >= 3 and "--exec-path".startswith(a_opt): raise ShellSecurityError("Blocked 'git --exec-path'")
        mc = _match_opt(args, idx, ("-C",), ())
        if mc:
            if a_dyn if mc[3] else (seg.arg_dynamic[idx + 2] if idx + 2 < len(seg.arg_dynamic) else False): raise ShellSecurityError("Blocked dynamic 'git -C' directory override")
            c_dirs.append(mc[1]); idx = mc[2]; continue
        mcfg = _match_opt(args, idx, ("-c",), ())
        if mcfg:
            k, v = mcfg[1].split("=", 1) if "=" in mcfg[1] else (mcfg[1], "true")
            if _is_dangerous_git_config_key(k): raise ShellSecurityError(f"Blocked 'git -c {k.strip().lower()}'")
            configs.append((k.strip(), v)); idx = mcfg[2]; continue
        mce = _match_opt(args, idx, (), _pfx_longs("--config-env", 3))
        if mce:
            k = mce[1].split("=", 1)[0].strip().lower()
            if _is_dangerous_git_config_key(k): raise ShellSecurityError(f"Blocked 'git --config-env={k}'")
            idx = mce[2]; continue
        mgd = _match_opt(args, idx, (), _pfx_longs("--git-dir", 3))
        if mgd:
            if a_dyn if mgd[3] else (seg.arg_dynamic[idx + 2] if idx + 2 < len(seg.arg_dynamic) else False): raise ShellSecurityError("Blocked dynamic --git-dir override")
            git_dir, idx = mgd[1], mgd[2]; continue
        mwt = _match_opt(args, idx, (), _pfx_longs("--work-tree", 3))
        if mwt: work_tree, idx = mwt[1], mwt[2]; continue
        mskip = _match_opt(args, idx, (), ("--namespace", "--super-prefix", "--attr-source"))
        if mskip: idx = mskip[2]; continue
        if a.startswith("-"): idx += 1; continue
        subcommand, sub_args = a, args[idx + 1 :]; break
    for sa in sub_args:
        if sa == "--": break
        sa_opt = sa.split("=", 1)[0]
        if sa_opt.startswith("--") and len(sa_opt) >= 3 and "--upload-pack".startswith(sa_opt) and (subcommand in ("clone", "ls-remote", "fetch-pack", "archive", "fetch", "pull") or len(sa_opt) >= 5): raise ShellSecurityError("Blocked 'git --upload-pack'")
        if sa_opt.startswith("--") and len(sa_opt) >= 3 and (("--receive-pack".startswith(sa_opt) and (subcommand in ("push", "send-pack") or len(sa_opt) >= 5)) or ("--exec".startswith(sa_opt) and (subcommand in ("push", "send-pack") or sa_opt == "--exec"))): raise ShellSecurityError("Blocked 'git --receive-pack'")
    if subcommand == "clone":
        ci = 0
        while ci < len(sub_args) and sub_args[ci] != "--":
            ca = sub_args[ci]; ca_opt = ca.split("=", 1)[0]
            if ca == "-u" or (ca_opt.startswith("--") and len(ca_opt) >= 3 and "--upload-pack".startswith(ca_opt)): raise ShellSecurityError("Blocked 'git clone -u'")
            m_cl = _match_opt(sub_args, ci, ("-c",), _pfx_longs("--config", 3))
            if m_cl:
                ck = m_cl[1].split("=", 1)[0].strip().lower()
                if _is_dangerous_git_config_key(ck): raise ShellSecurityError(f"Blocked '{'git clone --config' if m_cl[0] == '--config' else 'git clone -c'} {ck}'")
                ci = m_cl[2]; continue
            if ca.startswith("-") and not ca.startswith("--") and len(ca) > 1:
                if "u" in ca[1:]: raise ShellSecurityError("Blocked 'git clone -u'")
                if "c" in ca[1:]:
                    tail = ca[1:].split("c", 1)[1]; rkv = tail if tail else (sub_args[ci + 1] if ci + 1 < len(sub_args) else ""); ci += 1 if tail else 2; ck = rkv.split("=", 1)[0].strip().lower()
                    if _is_dangerous_git_config_key(ck): raise ShellSecurityError(f"Blocked 'git clone -c {ck}'")
                    continue
            ci += 1
    elif subcommand == "config": _validate_git_config_subcommand(sub_args)
    elif subcommand == "branch":
        del_f = rem_f = stop_b = False; pos_b: list[str] = []
        for ba in sub_args:
            if not stop_b and ba == "--": stop_b = True
            elif not stop_b and ba in ("--delete", "-d", "-D"): del_f = True
            elif not stop_b and ba in ("--remotes", "-r"): rem_f = True
            elif not stop_b and ba.startswith("-") and not ba.startswith("--"): del_f, rem_f = del_f or ("d" in ba[1:] or "D" in ba[1:]), rem_f or ("r" in ba[1:])
            elif stop_b or not ba.startswith("-"): pos_b.append(ba)
        if del_f and rem_f and any(p.lower().split("/", 1)[-1] in ("main", "master", "trunk") for p in pos_b): raise ShellSecurityError("Blocked 'git branch -dr' on protected remote-tracking ref")
    elif subcommand == "update-ref":
        if "--stdin" in sub_args: raise ShellSecurityError("Blocked 'git update-ref --stdin'")
        pos_u, ui, stop_u = [], 0, False
        while ui < len(sub_args):
            ua = sub_args[ui]
            if not stop_u and ua == "--": stop_u, ui = True, ui + 1; continue
            if not stop_u:
                mm = _match_opt(sub_args, ui, ("-m",), ())
                if mm: ui = mm[2]; continue
                if ua.startswith("-"): ui += 1; continue
            pos_u.append(ua); ui += 1
        u0 = pos_u[0].lower() if pos_u else ""
        if u0 and (u0 in ("head", "refs/heads/main", "refs/heads/master", "refs/heads/trunk", "main", "master", "trunk") or re.match(r"^(?:refs/)?remotes/[^/]+/(?:main|master|trunk)$", u0)): raise ShellSecurityError(f"Blocked '{'git update-ref -d' if '-d' in sub_args else 'git update-ref'}' on protected ref '{pos_u[0]}'")
    target_dirs: list[Path] = []
    for base_c in seg.candidate_cwds:
        eff = base_c
        for cp in c_dirs: eff = Path(cp) if os.path.isabs(cp) else (eff / cp)
        if git_dir: gp = Path(git_dir) if os.path.isabs(git_dir) else (eff / git_dir); eff = gp.parent if gp.name == ".git" else gp
        nd = Path(os.path.normpath(str(eff)))
        if nd not in target_dirs: target_dirs.append(nd)
    return GitInvocation(subcommand=subcommand, subcommand_args=sub_args, global_configs=configs, target_dirs=tuple(target_dirs) or (seg.cwd,), git_dir=git_dir, work_tree=work_tree)
def _validate_git_config_subcommand(sub_args: list[str]) -> None:
    arg_opts = ("-f", "--file", "--blob", "--type", "-t", "--default", "--comment", "--value"); is_read = is_write = is_rename = stop = False; pos, idx = [], 0
    while idx < len(sub_args):
        a = sub_args[idx]
        if not stop and a == "--": stop, idx = True, idx + 1; continue
        if not stop:
            ma = _match_opt(sub_args, idx, ("-f", "-t"), arg_opts)
            if ma: idx = ma[2]; continue
            if a in ("--get", "--get-all", "--get-regexp", "--get-urlmatch", "-l", "--list"): is_read = True
            elif a == "--rename-section": is_rename = True
            elif a in ("--add", "--replace-all", "--unset", "--unset-all", "--remove-section"): is_write = True
            elif not a.startswith("-"): pos.append(a)
            idx += 1; continue
        pos.append(a); idx += 1
    if pos and pos[0] in ("get", "list"): return
    if pos and pos[0] == "rename-section": is_rename, pos = True, pos[1:]
    if is_rename:
        if any(s.strip().lower().split(".", 1)[0] in GIT_SENSITIVE_SECTIONS for s in pos[:2]): raise ShellSecurityError("Blocked 'git config rename-section' on protected section")
        return
    if pos and pos[0] in ("set", "unset"):
        rem, clean_p, ri = pos[1:], [], 0
        while ri < len(rem):
            if rem[ri] in arg_opts and ri + 1 < len(rem): ri += 2
            elif rem[ri].startswith("-"): ri += 1
            else: clean_p.append(rem[ri]); ri += 1
        if clean_p and _is_dangerous_git_config_key(clean_p[0]): raise ShellSecurityError(f"Blocked 'git config' {pos[0]} on '{clean_p[0]}'")
        return
    if not (is_read and not is_write) and ((is_write and pos) or len(pos) >= 2) and _is_dangerous_git_config_key(pos[0]): raise ShellSecurityError(f"Blocked 'git config' mutation on '{pos[0]}'")
def extract_install_packages(argv: list[str], default_cwd: Optional[Path] = None) -> tuple[list[str], Path]:
    """Extract newly installed package names and target project directory for Context7 verification."""
    base_dir = Path(default_cwd) if default_cwd is not None else Path.cwd()
    if not argv: return [], base_dir
    cmd, args, target_dir = os.path.basename(argv[0]), argv[1:], base_dir
    def _clean_js(s: str) -> str:
        s = s.strip()
        if not s or s.startswith(("-", ".", "/", "file:", "link:", "workspace:")) or (s.startswith("@") and "/" not in s): return ""
        at = s.find("@", s.find("/") + 1) if s.startswith("@") else s.find("@"); return s[:at] if at > 0 else s
    py_skip = ("-r", "--requirement", "-c", "--constraint", "-i", "--index-url", "--extra-index-url"); specs: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = {
        "npm": (("-C",), ("--prefix", "--dir", "--cwd"), (), ("install", "i", "add", "in", "ins", "inst", "insta", "instal")),
        "pnpm": (("-C",), ("--prefix", "--dir", "--cwd"), (), ("add", "install", "i")), "yarn": (("-C",), ("--prefix", "--dir", "--cwd"), (), ("add", "install", "i")),
        "uv": ((), ("--directory", "--project"), py_skip, ("add",)), "pip": ((), ("--directory", "--project"), py_skip, ("install",)), "pip3": ((), ("--directory", "--project"), py_skip, ("install",)),
        "cargo": ((), ("--manifest-path",), ("-F", "--features", "--rename", "--git", "--branch", "--tag", "--rev", "--path"), ("add",)),
    }
    if cmd in specs:
        d_s, d_l, skip_o, subs = specs[cmd]; sub_seen, active, pkgs, idx = False, False, [], 0
        while idx < len(args):
            md = _match_opt(args, idx, d_s, d_l)
            if md: dp = Path(md[1]) if os.path.isabs(md[1]) else (base_dir / md[1]); target_dir, idx = (dp.parent if (cmd == "cargo" and dp.name.endswith(".toml")) else dp), md[2]; continue
            ms = _match_opt(args, idx, tuple(x for x in skip_o if len(x) == 2), tuple(x for x in skip_o if x.startswith("--")))
            if ms: idx = ms[2]; continue
            a = args[idx]; idx += 1
            if a.startswith("-"): continue
            if not sub_seen:
                sub_seen = True
                if cmd == "uv" and a == "pip" and idx < len(args) and args[idx] == "install": active, idx = True, idx + 1
                else: active = a in subs
            elif active:
                c = _clean_js(a) if cmd in ("npm", "pnpm", "yarn") else (a.split("@", 1)[0].strip() if cmd == "cargo" else ("" if a.startswith((".", "/")) else re.split(r"[<>=!~\[\s@]", a, maxsplit=1)[0].strip()))
                if c: pkgs.append(c)
        return pkgs, target_dir
    if cmd == "dotnet":
        pos_dn, idx = [], 0
        while idx < len(args):
            mp = _match_opt(args, idx, ("-v", "-s", "-f"), ("--version", "--source", "--framework", "--package-directory", "--project"))
            if mp:
                if mp[0] == "--project": pp = Path(mp[1]) if os.path.isabs(mp[1]) else (base_dir / mp[1]); target_dir = pp.parent if pp.suffix else pp
                idx = mp[2]; continue
            if not args[idx].startswith("-"): pos_dn.append(args[idx])
            idx += 1
        if len(pos_dn) >= 3 and ((pos_dn[0] == "add" and pos_dn[1] == "package") or (pos_dn[0] == "package" and pos_dn[1] == "add")): return [pos_dn[2]], target_dir
        if len(pos_dn) >= 4 and pos_dn[0] == "add" and pos_dn[2] == "package": return [pos_dn[3]], target_dir
    return [], target_dir
def _apply_cd(args: list[str], arg_dyn: list[bool], cur_cwd: Path, prev_cwd: Path, wrapped: bool) -> tuple[Path, Path, bool]:
    physical, ambiguous, stop, pos = False, wrapped, False, []
    for idx, a in enumerate(args):
        if idx < len(arg_dyn) and arg_dyn[idx]: raise ShellSecurityError("Blocked dynamic directory target in 'cd'")
        if not stop and a == "--": stop = True
        elif not stop and a == "-": pos.append("-"); stop = True
        elif not stop and a.startswith("-"):
            for ch in a[1:]:
                if ch in ("P", "L"): physical = (ch == "P")
                else: ambiguous = True
        else: pos.append(a)
    if len(pos) > 1: raise ShellSecurityError("Blocked malformed 'cd' command with extra positional arguments")
    if pos and any(ch in pos[0] for ch in "*?["): raise ShellSecurityError("Blocked glob directory target in 'cd'")
    if not pos or pos[0] == "~": return Path.home(), cur_cwd, ambiguous
    if pos[0].startswith("~/"): return Path.home() / pos[0][2:], cur_cwd, ambiguous
    if pos[0] == "-": return prev_cwd, cur_cwd, ambiguous
    joined = pos[0] if os.path.isabs(pos[0]) else os.path.join(str(cur_cwd), pos[0]); return (Path(os.path.realpath(joined)) if physical else Path(os.path.normpath(joined))), cur_cwd, ambiguous
def _check_inline_interpreter_exec(cb: str, args: list[str], in_pipe: bool = False, has_hdoc: bool = False, redirs: Optional[list[RedirectOp]] = None) -> None:
    if cb in ("awk", "gawk", "mawk", "nawk"):
        progs: list[str] = []; idx, saw_f = 0, False
        while idx < len(args):
            a = args[idx]
            if a == "--": progs.extend(args[idx + 1 : idx + 2]); break
            mf = _match_opt(args, idx, ("-f", "-F", "-v"), ("--file", "--field-separator", "--assign"))
            if mf: saw_f, idx = saw_f or (mf[0] in ("-f", "--file")), mf[2]; continue
            me = _match_opt(args, idx, ("-e",), ("--source",))
            if me: progs.append(me[1]); idx = me[2]; continue
            if a.startswith("-"): idx += 1; continue
            if not saw_f and not progs: progs.append(a)
            break
        if any(re.search(r"\bsystem\s*\(|\|\s*getline\b|\|\&\s*['\"]|print(?:f)?\b[^;\n]*\|", p) for p in progs):
            raise ShellSecurityError(f"Blocked external command execution inside '{cb}' script")
        return
    if cb in ("python", "python3", "node", "nodejs", "ruby", "perl", "php", "lua") or re.match(r"^python3\.\d+$", cb):
        eflags = ("c",) if cb.startswith("python") else (("e", "p") if cb.startswith("node") else (("r",) if cb == "php" else ("e", "E"))); saw_inline = saw_mod = saw_script = False; idx = 0
        while idx < len(args):
            a = args[idx]
            if a == "--":
                if idx + 1 < len(args):
                    if args[idx + 1] == "-" or _is_stdin_fd_path(args[idx + 1]): raise ShellSecurityError(f"Blocked stdin script execution to '{cb}'")
                    saw_script = True
                break
            if cb.startswith("python") and (a == "-m" or (a.startswith("-") and not a.startswith("--") and "m" in a[1:])): saw_mod = True; break
            if cb.startswith("python") and a in ("-W", "-X", "--check-hash-based-pycs") and idx + 1 < len(args): idx += 2; continue
            if (a in ("--eval", "--print") or any(a == f"-{ef}" or (a.startswith("-") and not a.startswith("--") and a.endswith(ef)) for ef in eflags)) and idx + 1 < len(args):
                saw_inline = True; code = args[idx + 1]
                if cb.startswith("python") and re.search(r"\b(?:subprocess|pty|posix|ctypes|importlib|os\s*\.\s*(?:system|popen\w*|spawn\w*|exec\w*)|from\s+os\s+import\b[^;\n]*\b(?:system|popen\w*|spawn\w*|exec\w*)|import\s+[^;\n]*\bos\s+as\b)|(?<!\.)\b(?:exec|eval|__import__)\s*\(", code): raise ShellSecurityError("Blocked subprocess/system/dynamic execution inside 'python -c'")
                if cb.startswith("node") and re.search(r"\b(?:child_process|execSync|execFileSync|spawnSync|execFile|spawn|import\s*\(|process\.(?:binding|mainModule|dlopen)|Function\s*\()|\brequire\s*\([^)]*(?:child_process|\+|\[|\$|`)", code): raise ShellSecurityError("Blocked child_process/dynamic require execution inside 'node -e'")
                if cb in ("perl", "ruby", "php", "lua") and (re.search(r"\b(?:system|exec|popen|spawn|shell_exec|passthru|proc_open|syscall|eval|os\.execute|io\.popen|Kernel\.system|Kernel\.exec|Open3)\b|\bqx\b|%x\b|open\s*\([^)]*\||\|[^)]*open", code) or "`" in code): raise ShellSecurityError(f"Blocked external command execution inside '{cb}' inline script")
                idx += 2; continue
            if a == "-" or _is_stdin_fd_path(a):
                if not saw_script and not saw_mod and not saw_inline: raise ShellSecurityError(f"Blocked stdin script execution to '{cb}'")
                break
            if a.startswith("-"): idx += 1; continue
            saw_script = True; break
        has_in_redir = any(r.op.lstrip("0123456789") in ("<", "<<", "<<-", "<<<") for r in (redirs or ()))
        if not saw_inline and not saw_mod and not saw_script and (in_pipe or has_hdoc or has_in_redir): raise ShellSecurityError(f"Blocked piped/heredoc stdin script execution to '{cb}'")
def analyze_shell_command(
    command: str, base_cwd: Path, base_env: Optional[Mapping[str, str]] = None,
    _shell_depth: int = 0, _parent_shell: str = "bash", _inherited_heredoc: bool = False,
    _prior_written: Optional[set[Path]] = None, _inherited_taint: bool = False,
) -> ParsedCommand:
    """Parse and recursively validate a full shell command string with virtual cd and security parity."""
    if _shell_depth > MAX_SHELL_C_DEPTH: raise ShellSecurityError(f"Blocked shell -c wrapper exceeding max recursion depth ({MAX_SHELL_C_DEPTH})")
    init_cwd = Path(os.path.realpath(str(base_cwd))) if _safe_exists(Path(base_cwd)) else Path(os.path.normpath(str(base_cwd))); tokens, extra_subs, extra_ariths = _tokenize_shell(command); segments: list[ParsedSegment] = []; prior_written = set() if _prior_written is None else _prior_written; taint = _inherited_taint or bool(re.search(r"\[[^\]]*(?:\$\(|`)", command)); has_bg = any(isinstance(t, _OpTok) and t.op == "&" for t in tokens) or any(isinstance(tokens[k], _OpTok) and tokens[k].op == "|&" and (_parent_shell in ("ksh", "ksh93", "mksh", "lksh", "oksh", "pdksh") or k + 1 >= len(tokens) or (isinstance(tokens[k + 1], _OpTok) and tokens[k + 1].op in (";", "\n", ")"))) for k in range(len(tokens)))
    def _chk_arith(expr: str) -> None:
        if taint and re.search(r"[A-Za-z_@$]", expr): raise ShellSecurityError("Blocked dangerous arithmetic evaluation with deferred command substitution")
    def _recurse(sub_cmd: str, cwd_r: Path, env_r: Mapping[str, str], depth_delta: int = 0, sh_name: str = _parent_shell, hdoc: bool = False) -> None:
        nonlocal has_bg; sub_p = analyze_shell_command(sub_cmd, cwd_r, base_env=env_r, _shell_depth=_shell_depth + depth_delta, _parent_shell=sh_name, _inherited_heredoc=hdoc, _prior_written=prior_written, _inherited_taint=taint); segments.extend(sub_p.segments); has_bg = has_bg or sub_p.has_background
    for sub_s in extra_subs: _recurse(sub_s, init_cwd, base_env or {})
    for ar_e in extra_ariths: _chk_arith(ar_e)
    cur_cwd, prev_cwd, cand_cwds = init_cwd, init_cwd, (init_cwd,); exported_env: dict[str, str] = dict(base_env or {}); shell_vars: dict[str, str] = {"PWD": str(init_cwd), **exported_env}; allexport, exec_hdoc = False, _inherited_heredoc; subshell_stack: list[tuple[Path, Path, tuple[Path, ...], dict[str, str], bool]] = []; brace_piped_stack, dead_stack = [], []; pending_cond, cond_false, skip_cd, in_pipeline, cur_conn, prev_cmd = "", False, False, False, "", ""; cur_words: list[_Word] = []; cur_redirs: list[RedirectOp] = []; idx = 0
    while idx <= len(tokens):
        tok = tokens[idx] if idx < len(tokens) else _OpTok(";"); idx += 1
        if isinstance(tok, _ArithTok):
            for cs in tok.cmd_subs: _recurse(cs, cur_cwd, exported_env)
            s_ex = tok.expr.strip()
            if s_ex and (_parent_shell in ("sh", "dash") or any(x in s_ex for x in (";", "2>&1", ">/dev/", "</dev/")) or re.search(r"(?:^|[;|&\s])[A-Za-z_][A-Za-z0-9_.-]*\s+[A-Za-z0-9_./-]{2,}", s_ex)):
                _recurse(tok.expr, cur_cwd, exported_env)
            else: _chk_arith(tok.expr)
            continue
        if isinstance(tok, _Word):
            for cs in tok.cmd_subs: _recurse(cs, cur_cwd, exported_env)
            for ae in tok.arith_exprs: _chk_arith(ae)
            if not cur_words and not tok.quoted_any:
                kw = tok.value
                if kw in ("!", "esac"): continue
                if kw in ("if", "elif", "while", "until"): pending_cond, cond_false = kw, False; continue
                if kw in ("then", "do"): dead_stack.append(cond_false if pending_cond in ("if", "elif", "while") else False); pending_cond = ""; continue
                if kw == "else":
                    if dead_stack: dead_stack[-1] = not dead_stack[-1]
                    continue
                if kw in ("fi", "done"):
                    if dead_stack: dead_stack.pop()
                    continue
                if kw == "{": brace_piped_stack.append(in_pipeline); continue
                if kw == "}":
                    if brace_piped_stack: brace_piped_stack.pop()
                    continue
                if kw == "coproc":
                    has_bg = True
                    if idx + 1 < len(tokens) and isinstance(tokens[idx], _Word) and ((isinstance(tokens[idx + 1], _Word) and not tokens[idx + 1].quoted_any and tokens[idx + 1].value == "{") or isinstance(tokens[idx + 1], _ArithTok) or (isinstance(tokens[idx + 1], _OpTok) and tokens[idx + 1].op == "(")): idx += 1
                    continue
                if kw == "for" and idx < len(tokens) and isinstance(tokens[idx], _Word):
                    f_var = tokens[idx].value; _check_env_var_name(f_var, context_prefix="for"); idx += 1; saw_in, f_items = False, []
                    while idx < len(tokens):
                        tf = tokens[idx]; idx += 1
                        if isinstance(tf, _OpTok) and tf.op in (";", "\n"): break
                        if isinstance(tf, _Word):
                            for cs in tf.cmd_subs: _recurse(cs, cur_cwd, exported_env)
                            if not saw_in and not tf.quoted_any and tf.value == "in": saw_in = True
                            elif saw_in: f_items.append("__DYNAMIC__" if tf.has_dynamic else tf.value)
                    if f_items: bad_fi = next((it for it in f_items if it == "__DYNAMIC__" or ".harness" in it or "secret" in it or it.startswith(".")), ""); shell_vars[f_var] = bad_fi or f_items[0]
                    continue
                if kw == "case":
                    while idx < len(tokens):
                        tc = tokens[idx]; idx += 1
                        if isinstance(tc, _Word) and not tc.quoted_any and tc.value == "in": break
                    while idx < len(tokens):
                        if isinstance(tokens[idx], _OpTok) and tokens[idx].op == ")": idx += 1; break
                        idx += 1
                    continue
                if kw == "function" and idx < len(tokens) and isinstance(tokens[idx], _Word):
                    idx += 1
                    if idx + 1 < len(tokens) and isinstance(tokens[idx], _OpTok) and tokens[idx].op == "(" and isinstance(tokens[idx + 1], _OpTok) and tokens[idx + 1].op == ")": idx += 2
                    continue
                if idx + 1 < len(tokens) and isinstance(tokens[idx], _OpTok) and tokens[idx].op == "(" and isinstance(tokens[idx + 1], _OpTok) and tokens[idx + 1].op == ")": idx += 2; continue
            cur_words.extend(_expand_word_braces(tok)); continue
        op = tok.op
        if op in _REDIR_BASE_OPS or (op[0].isdigit() and op.lstrip("0123456789") in _REDIR_BASE_OPS):
            mn = re.match(r"^(\d+)(.+)$", op); fd_v, cop = (int(mn.group(1)), mn.group(2)) if mn else (None, op); t_str, t_dyn, t_cs = "", False, ()
            if idx < len(tokens) and isinstance(tokens[idx], _Word):
                tw = tokens[idx]; idx += 1
                for cs in tw.cmd_subs: _recurse(cs, cur_cwd, exported_env)
                for ae in tw.arith_exprs: _chk_arith(ae)
                t_str, t_dyn, t_cs = tw.value, tw.has_dynamic, tuple(tw.cmd_subs)
            cur_redirs.append(RedirectOp(op=cop, target=t_str, fd=fd_v, has_dynamic=t_dyn, csubs=t_cs)); continue
        if op in (";;", ";&", ";;&") and not cur_words and not cur_redirs:
            while idx < len(tokens):
                if isinstance(tokens[idx], _OpTok) and tokens[idx].op == ")": idx += 1; break
                if isinstance(tokens[idx], _Word) and not tokens[idx].quoted_any and tokens[idx].value == "esac": break
                idx += 1
            continue
        if cur_words or cur_redirs:
            next_pipe = op in ("|", "|&"); seg_piped = in_pipeline or any(brace_piped_stack); seg_hdoc = exec_hdoc or any(r.op in ("<<", "<<-", "<<<") for r in cur_redirs); a_idx, cmd_env = 0, dict(exported_env)
            while a_idx < len(cur_words):
                ma = re.match(r"^([A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?)(\+?=)(.*)$", cur_words[a_idx].value)
                if not ma: break
                vn, aop, av = ma.group(1), ma.group(2), ma.group(3); _check_env_var_name(vn); taint = taint or ("$(" in av or "`" in av or "$(" in cur_words[a_idx].raw); bv = vn.split("[", 1)[0]; is_arr_o = (av == "" and a_idx + 1 == len(cur_words) and op == "("); cmd_env[bv] = "__DYNAMIC__" if (cur_words[a_idx].has_dynamic or is_arr_o) else (cmd_env.get(bv, "") + av if aop == "+=" else av); a_idx += 1
            rem = cur_words[a_idx:]
            if not rem:
                for ka, va in cmd_env.items():
                    shell_vars[ka] = va
                    if allexport or ka in exported_env: exported_env[ka] = va
                if cur_redirs:
                    ft = _extract_file_touches([], [], cur_redirs, cand_cwds, shell_vars=shell_vars)
                    for t in ft:
                        if t.op in ("write", "delete"): prior_written.update(t.resolved_paths)
                    segments.append(ParsedSegment(argv=[], raw_argv=[], cwd=cur_cwd, candidate_cwds=cand_cwds, effective_env=dict(exported_env), redirects=list(cur_redirs), file_touches=ft, in_pipeline=seg_piped, has_heredoc_stdin=seg_hdoc, connector_before=cur_conn))
            else:
                raw_argv = [w.value for w in rem]; unwrapped, wrappers, eff_env, wrap_cwd, sudo_sh, wrap_redirs = _unwrap_command_words(rem, cmd_env, cur_cwd); all_redirs = [*cur_redirs, *wrap_redirs]
                if sudo_sh is not None:
                    if wrap_redirs:
                        ft_w = _extract_file_touches([], [], wrap_redirs, (wrap_cwd,) if wrap_cwd is not None else cand_cwds, shell_vars=shell_vars)
                        for t in ft_w:
                            if t.op in ("write", "delete"): prior_written.update(t.resolved_paths)
                        segments.append(ParsedSegment(argv=[], raw_argv=[], cwd=wrap_cwd or cur_cwd, candidate_cwds=((wrap_cwd,) if wrap_cwd is not None else cand_cwds), effective_env=eff_env, redirects=wrap_redirs, file_touches=ft_w, in_pipeline=seg_piped, has_heredoc_stdin=seg_hdoc, connector_before=cur_conn))
                    _recurse(sudo_sh, wrap_cwd or cur_cwd, eff_env, depth_delta=1, sh_name="bash")
                elif not unwrapped:
                    if "exec" in wrappers and any(r.op in ("<<", "<<-", "<<<") for r in all_redirs): exec_hdoc = True
                else:
                    if "coproc" in wrappers: has_bg = True
                    u_argv, u_dyn, u_csubs = [w.value for w in unwrapped], [w.has_dynamic for w in unwrapped], [tuple(w.cmd_subs) for w in unwrapped]; has_sh_meta0 = any(ch in u_argv[0] for ch in ("\t", "\n", ";", "|", "&", "`")) or "$(" in u_argv[0]
                    if len(u_argv[0].strip()) > 1 and (has_sh_meta0 or (" " in u_argv[0] and (bool(wrappers) or not u_argv[0].startswith(("/", "./", "../"))))): raise ShellSecurityError(f"Blocked shell command string in executable position: '{u_argv[0]}'")
                    cb = os.path.basename(u_argv[0])
                    if pending_cond in ("if", "elif", "while") and cb == "false": cond_false = True
                    prev_cmd = cb
                    if cb == "eval": raise ShellSecurityError("Blocked 'eval'")
                    if cb in ("parallel", "sem", "expect", "osascript", "su", "runuser", "watch", "ssh", "tmux", "screen", "at", "batch", "crontab", "launchctl", "sg", "newgrp", "pkexec", "systemd-run", "entr", "watchexec", "nodemon", "byobu", "hyperfine", "zellij", "dtach", "abduco", "disown", "bg"): raise ShellSecurityError(f"Blocked '{cb}' shell/remote/background execution wrapper")
                    _check_inline_interpreter_exec(cb, u_argv[1:], in_pipe=seg_piped, has_hdoc=seg_hdoc, redirs=all_redirs)
                    if cb == "let" and (taint or any("[" in a or "$(" in a for a in u_argv[1:])): raise ShellSecurityError("Blocked dangerous 'let' arithmetic evaluation")
                    if cb == "nameref": raise ShellSecurityError("Blocked 'nameref' variable aliasing")
                    if cb in ("declare", "typeset", "local", "export", "readonly"):
                        if any(a == "--nameref" or (a.startswith("-") and not a.startswith("--") and "n" in a[1:]) for a in u_argv[1:]): raise ShellSecurityError(f"Blocked '{cb} -n' nameref variable aliasing")
                        int_f = any(a.startswith("-") and not a.startswith("--") and "i" in a[1:] for a in u_argv[1:]); arr_f = any(a.startswith("-") and not a.startswith("--") and ("a" in a[1:] or "A" in a[1:]) for a in u_argv[1:])
                        for a, d_a in zip(u_argv[1:], u_dyn[1:]):
                            if a.startswith("-"): continue
                            vp, eq_s, valp = a.partition("=")
                            if d_a and not eq_s: raise ShellSecurityError(f"Blocked dynamic variable name '{a}' in '{cb}'")
                            _check_env_var_name(vp, context_prefix=cb if cb in ("declare", "typeset") else "", strict_ident=True); cv = vp.rstrip("+").split("[", 1)[0]
                            if eq_s:
                                taint = taint or ("$(" in valp or "`" in valp)
                                if int_f and (taint or "[" in valp): raise ShellSecurityError("Blocked dangerous 'declare -i' arithmetic evaluation")
                                shell_vars[cv] = "__DYNAMIC__" if (d_a or arr_f or (valp == "" and op == "(")) else valp
                                if cb == "export" or allexport: exported_env[cv] = shell_vars[cv]
                            elif arr_f: shell_vars[cv] = "__DYNAMIC__"
                            elif cb == "export" and cv in shell_vars: exported_env[cv] = shell_vars[cv]
                    elif cb == "unset":
                        for a in u_argv[1:]:
                            if not a.startswith("-"): exported_env.pop(a, None); shell_vars.pop(a, None)
                    elif cb == "set":
                        for a in u_argv[1:]:
                            if a.startswith("-") and not a.startswith("--") and "a" in a[1:]: allexport = True
                            elif a.startswith("+") and "a" in a[1:]: allexport = False
                        allexport = allexport or ("-o" in u_argv and "allexport" in u_argv)
                    elif cb in ("printf", "read"):
                        t_pairs_v: list[tuple[str, bool]] = []
                        if cb == "printf":
                            for pi, (pa, pd) in enumerate(zip(u_argv[1:], u_dyn[1:]), 1):
                                if pa == "--": break
                                if pa == "-v" and pi + 1 < len(u_argv): t_pairs_v.append((u_argv[pi + 1], u_dyn[pi + 1]))
                                elif pa.startswith("-v") and len(pa) > 2: t_pairs_v.append((pa[2:], pd))
                        else:
                            ri_r, r_stop = 1, False
                            while ri_r < len(u_argv):
                                ra, rd = u_argv[ri_r], u_dyn[ri_r]
                                if not r_stop and ra == "--": r_stop, ri_r = True, ri_r + 1; continue
                                if not r_stop and ra.startswith("-") and len(ra) > 1:
                                    rbody, radv = ra[1:], 1
                                    for rci, rch in enumerate(rbody):
                                        if rch in "dinNptu": radv = 1 if rci + 1 < len(rbody) else 2; break
                                        if rch == "a":
                                            av_n = (rbody[rci + 1 :], rd) if rci + 1 < len(rbody) else ((u_argv[ri_r + 1], u_dyn[ri_r + 1]) if ri_r + 1 < len(u_argv) else ("", False))
                                            if av_n[0]: t_pairs_v.append(av_n)
                                            radv = 1 if rci + 1 < len(rbody) else 2; break
                                    ri_r += radv; continue
                                t_pairs_v.append((ra, rd)); ri_r += 1
                        for tv, td in t_pairs_v:
                            if td: raise ShellSecurityError(f"Blocked dynamic variable name '{tv}' in '{cb}'")
                            _check_env_var_name(tv, strict_ident=True); cv_t = tv.split("[", 1)[0]; shell_vars[cv_t] = "__DYNAMIC__"
                            if allexport or cv_t in exported_env: exported_env[cv_t] = "__DYNAMIC__"
                    elif cb == "trap" and u_argv[1:] and u_argv[1] not in ("-p", "-l", "--help", "-", ""): raise ShellSecurityError("Blocked 'trap' handler registration")
                    elif cb == "shopt" and any(a in ("dotglob", "extglob", "globstar", "expand_aliases") for a in u_argv[1:]): raise ShellSecurityError("Blocked dangerous 'shopt' shell option mutation")
                    elif cb == "alias" and any("=" in a and not a.startswith("-") for a in u_argv[1:]): raise ShellSecurityError("Blocked 'alias' definition")
                    elif cb in ("mapfile", "readarray") and any(a == "-C" or (a.startswith("-") and not a.startswith("--") and "C" in a[1:]) for a in u_argv[1:]): raise ShellSecurityError("Blocked 'mapfile -C' callback execution")
                    elif cb in ("source", "."):
                        if seg_piped: raise ShellSecurityError("Blocked piped stdin execution to 'source'")
                        st_t = [a for a in u_argv[1:] if a != "--"]
                        if st_t and _is_stdin_fd_path(st_t[0]): raise ShellSecurityError("Blocked heredoc/here-string to source: reading dynamic commands from stdin/fd")
                        if seg_hdoc: raise ShellSecurityError("Blocked heredoc/here-string stdin execution to 'source'")
                    elif cb == "xargs": _check_xargs(u_argv, u_dyn)
                    elif cb == "find":
                        f_args, f_dyn = u_argv[1:], u_dyn[1:]; f_starts, fi = [], 0
                        while fi < len(f_args) and not f_args[fi].startswith("-") and f_args[fi] not in ("!", "(", ")"): f_starts.append(f_args[fi]); fi += 1
                        f_starts = f_starts or ["."]; f_pats = [f_args[j + 1] for j in range(fi, len(f_args) - 1) if f_args[j] in ("-name", "-iname", "-path", "-ipath", "-wholename")]
                        while fi < len(f_args):
                            fa = f_args[fi]
                            if fa == "-delete":
                                for sp_s in f_starts:
                                    all_redirs.append(RedirectOp(op=">>DEL<<", target=sp_s))
                                    for np in f_pats: all_redirs.append(RedirectOp(op=">>DEL<<", target=f"{sp_s.rstrip('/')}/{np}"))
                                fi += 1
                            elif fa in ("-fprint", "-fprint0", "-fls") and fi + 1 < len(f_args): all_redirs.append(RedirectOp(op=">", target=f_args[fi + 1])); fi += 2
                            elif fa == "-fprintf" and fi + 2 < len(f_args): all_redirs.append(RedirectOp(op=">", target=f_args[fi + 1])); fi += 3
                            elif fa in ("-exec", "-execdir", "-ok", "-okdir"):
                                end_i = next((k for k in range(fi + 1, len(f_args)) if f_args[k] in (";", "+")), -1)
                                if end_i < 0 or end_i == fi + 1: raise ShellSecurityError("Blocked malformed 'find -exec' missing command or terminator")
                                in_toks, in_dyns = f_args[fi + 1 : end_i], f_dyn[fi + 1 : end_i]
                                if in_dyns[0] or "{}" in in_toks[0]: raise ShellSecurityError("Blocked 'find -exec' with dynamic target command")
                                is_shw = any(f_args[j] == "-maxdepth" and j + 1 < len(f_args) and f_args[j + 1] in ("0", "1") for j in range(len(f_args))); reps = ([f"{s.rstrip('/')}/{p}" for s in f_starts for p in f_pats] + [f"{s.rstrip('/')}/.**/{p}" if s != "." else f".**/{p}" for s in f_starts for p in f_pats] + [f"*/{p}" for p in f_pats]) if f_pats else ([*([] if is_shw else [f"{s.rstrip('/')}/.**/*" if s != "." else ".**/*" for s in f_starts]), *(f"{s.rstrip('/')}/.*" if s != "." else ".*" for s in f_starts), *(f"{s.rstrip('/')}/*" if s != "." else "*" for s in f_starts), *f_starts]); exp_args: list[str] = []
                                for tok in in_toks:
                                    if "{}" in tok: exp_args.extend(tok.replace("{}", r) for r in reps)
                                    else: exp_args.append(tok)
                                sub_sh = " ".join("'" + x.replace("'", "'\"'\"'") + "'" for x in exp_args); base_d = wrap_cwd or cur_cwd
                                for r_dir in (tuple((Path(s) if os.path.isabs(s) else (base_d / s)) for s in f_starts) if fa in ("-execdir", "-okdir") else (base_d,)): _recurse(sub_sh, r_dir, eff_env, depth_delta=1)
                                fi = end_i + 1
                            else: fi += 1
                    elif cb in SHELL_BINARIES:
                        for sc in _extract_shell_c_commands(cb, u_argv[1:], in_pipeline=seg_piped, has_heredoc=seg_hdoc): _recurse(sc, wrap_cwd or cur_cwd, eff_env, depth_delta=1, sh_name=cb, hdoc=seg_hdoc)
                    elif cb == "brew" and (not u_argv[1:] or u_argv[1] in ("install", "reinstall", "upgrade", "uninstall", "remove", "list", "ls", "info", "search", "leaves", "deps", "outdated", "doctor", "config", "--version", "--prefix", "--cellar")): pass
                    elif cb == "brew" and (u_argv[1] in ("sh", "ruby", "irb", "exec") or u_argv[1:3] == ["bundle", "exec"]): raise ShellSecurityError(f"Blocked 'brew {u_argv[1]}' command execution wrapper")
                    elif cb not in NON_WRAPPER_BINS and re.match(r"^[A-Za-z0-9_.-]+$", cb):
                        u_tail = u_argv[1:]; has_in_fd = seg_piped or seg_hdoc or any(r.op.lstrip("0123456789") in ("<", "<<", "<<-", "<<<", "<&") for r in all_redirs)
                        for i_pa, pa in enumerate(u_tail):
                            raw_v = pa.split("=", 1)[1] if (pa.startswith("-") and "=" in pa) else (pa[2:] if (pa.startswith("-") and not pa.startswith("--") and len(pa) > 2 and any(c in pa[2:] for c in " \t\n;|&()$`<>")) else ("" if pa.startswith("-") else pa))
                            if not raw_v: continue
                            rbn = os.path.basename(raw_v)
                            if not raw_v.startswith("-") and rbn in ("git", "gh", "curl", "wget", "rm", "mv", "cp", "cat", "source", "harness.py", "harness_core.py", *SHELL_BINARIES) and (i_pa + 1 < len(u_tail) or rbn in ("harness.py", "harness_core.py") or (rbn in SHELL_BINARIES and has_in_fd)): raise ShellSecurityError(f"Blocked unrecognized wrapper '{cb}' targeting restricted binary '{rbn}'")
                            if any(ch in raw_v for ch in (" ", "\t", "\n", ";", "|", "&", "(", ")", "`", "$", "<", ">")):
                                try: _recurse(raw_v, wrap_cwd or cur_cwd, eff_env, depth_delta=1)
                                except ShellSecurityError:
                                    if any(ch in raw_v for ch in (";", "|", "&", "(", ")", "`", "$", "<", ">", "\n")) or re.search(r"\b(?:git|gh|curl|wget|rm|mv|cp|cat|sh|bash|zsh|python\d*|node|perl|ruby|eval|exec|source)\b|\.harness|secrets\.env|\.git", raw_v):
                                        raise
                    eff_cwd = Path(os.path.normpath(str(wrap_cwd))) if wrap_cwd is not None else cur_cwd; eff_cands = (eff_cwd,) if wrap_cwd is not None else cand_cwds; ft = _extract_file_touches(u_argv, u_dyn, all_redirs, eff_cands, shell_vars=shell_vars, word_csubs=u_csubs)
                    if cb == "gh": parse_gh_invocation(u_argv, u_dyn)
                    elif cb == "curl": _validate_curl(u_argv, eff_cwd, prior_written, in_pipeline=seg_piped)
                    elif cb == "wget": _validate_wget(u_argv, eff_cwd, prior_written)
                    seg_obj = ParsedSegment(argv=u_argv, raw_argv=raw_argv, cwd=eff_cwd, candidate_cwds=eff_cands, effective_env=eff_env, wrappers=wrappers, redirects=all_redirs, file_touches=ft, arg_dynamic=u_dyn, in_pipeline=seg_piped, has_heredoc_stdin=seg_hdoc, connector_before=cur_conn); gi = parse_git_invocation(seg_obj); segments.append(seg_obj)
                    if gi is not None:
                        gsa, gsub = gi.subcommand_args, gi.subcommand
                        if gsub in ("filter-branch", "for-each-repo", "send-email", "p4", "cvsimport", "svn", "archimport", "quiltimport"): raise ShellSecurityError(f"Blocked 'git {gsub}' external command execution")
                        if gsub == "grep" and any((a.startswith("-") and not a.startswith("--") and "O" in a[1:]) or (a.startswith("--") and len(a.split("=", 1)[0]) >= 3 and "--open-files-in-pager".startswith(a.split("=", 1)[0])) for a in gsa if a != "--"): raise ShellSecurityError("Blocked 'git grep --open-files-in-pager' external command execution")
                        if gsub in ("rebase", "difftool", "mergetool"):
                            ri, l_ex = 0, (_pfx_longs("--exec", 3) if gsub == "rebase" else _pfx_longs("--extcmd", 3))
                            while ri < len(gsa):
                                ga = gsa[ri]
                                if ga == "--": break
                                mx = _match_opt(gsa, ri, ("-x",), l_ex)
                                if mx: _recurse(mx[1], gi.target_dirs[0], eff_env, depth_delta=1); ri = mx[2]; continue
                                if ga.startswith("-") and not ga.startswith("--") and len(ga) > 2 and "x" in ga[1:]:
                                    gbody, adv = ga[1:], 1
                                    for gci, gch in enumerate(gbody):
                                        if gch in ("s", "X", "C", "t", "O"): adv = 1 if gci + 1 < len(gbody) else 2; break
                                        if gch == "x": xv = gbody[gci + 1 :] if gci + 1 < len(gbody) else (gsa[ri + 1] if ri + 1 < len(gsa) else ""); _recurse(xv, gi.target_dirs[0], eff_env, depth_delta=1); adv = 1 if gci + 1 < len(gbody) else 2; break
                                    ri += adv; continue
                                ri += 1
                        elif gsub == "submodule" and "foreach" in gsa:
                            fi_s = gsa.index("foreach") + 1
                            while fi_s < len(gsa) and gsa[fi_s] in ("-q", "--quiet", "--recursive", "--"):
                                fi_s += 1
                                if gsa[fi_s - 1] == "--": break
                            if fi_s < len(gsa): _recurse(" ".join(gsa[fi_s:]), gi.target_dirs[0], eff_env, depth_delta=1)
                        elif gsub == "bisect" and "run" in gsa:
                            bi_s = gsa.index("run") + 1
                            if bi_s < len(gsa): _recurse(" ".join("'" + x.replace("'", "'\"'\"'") + "'" for x in gsa[bi_s:]), gi.target_dirs[0], eff_env, depth_delta=1)
                    for t in ft:
                        if t.op in ("write", "delete"): prior_written.update(t.resolved_paths)
                    if cb == "cd" and not (any(dead_stack) or skip_cd or seg_piped or next_pipe or op == "&" or any(w in ("env", "nohup", "sudo", *EXEC_WRAPPER_BINS) for w in wrappers)):
                        nc, np, amb = _apply_cd(u_argv[1:], u_dyn[1:], cur_cwd, prev_cwd, wrapped=(bool(wrappers) or cur_conn == "||"))
                        if amb: cand_cwds = tuple([*cand_cwds, *([nc] if nc not in cand_cwds else [])]); shell_vars["PWD"] = "__DYNAMIC__"
                        else: cur_cwd, prev_cwd, cand_cwds = nc, np, (nc,); shell_vars["PWD"] = str(cur_cwd)
            cur_words, cur_redirs = [], []
            if (op == "||" and prev_cmd == "true") or (op == "&&" and prev_cmd == "false"): skip_cd = True
            elif op in (";", "\n", "&"): skip_cd = False
            in_pipeline, cur_conn = next_pipe, op
        if op == "(":
            subshell_stack.append((cur_cwd, prev_cwd, cand_cwds, dict(exported_env), exec_hdoc)); dp, kp = 1, idx
            while kp < len(tokens) and dp > 0:
                if isinstance(tokens[kp], _OpTok) and tokens[kp].op in ("(", ")"): dp += 1 if tokens[kp].op == "(" else -1
                kp += 1
            while kp < len(tokens) and isinstance(tokens[kp], _OpTok):
                rs = tokens[kp].op.lstrip("0123456789")
                if rs in ("<<<", "<<", "<<-"): exec_hdoc = True
                if rs in _REDIR_BASE_OPS: kp += 2
                else: break
        elif op == ")":
            if subshell_stack: cur_cwd, prev_cwd, cand_cwds, exported_env, exec_hdoc = subshell_stack.pop()
        elif op in ("|", "|&"): in_pipeline, cur_conn = True, op
        elif op in (";", "\n", "&&", "||", "&"):
            if op in (";", "\n", "&"): in_pipeline = False
            cur_conn = op
    if re.search(r"\}\s*(?:\d+)?<<<?", command):
        for seg in segments:
            if seg.argv and os.path.basename(seg.argv[0]) in (*SHELL_BINARIES, "source", "."):
                cb = os.path.basename(seg.argv[0])
                if cb in SHELL_BINARIES: _extract_shell_c_commands(cb, seg.argv[1:], in_pipeline=seg.in_pipeline, has_heredoc=True)
                elif len(seg.argv) >= 2 and _is_stdin_fd_path(seg.argv[1]): raise ShellSecurityError("Blocked heredoc/here-string to source: reading dynamic commands from stdin/fd")
    if re.search(r"\|\s*[\{\(]", command):
        for seg in segments:
            if seg.argv and os.path.basename(seg.argv[0]) in SHELL_BINARIES and not seg.argv[1:]: raise ShellSecurityError(f"Blocked piped stdin execution to '{os.path.basename(seg.argv[0])}'")
    return ParsedCommand(raw_command=command, segments=segments, has_background=has_bg)
def iter_command_segments_with_cwd(command: str, base_cwd: Path) -> list[tuple[list[str], Path]]:
    """Return [(argv, resolved_cwd), ...] for each parsed command segment."""
    return [(seg.argv, seg.cwd) for seg in analyze_shell_command(command, base_cwd).segments if seg.argv]
