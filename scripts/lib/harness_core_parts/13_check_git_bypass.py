# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _check_git_bypass(tokens: list[str]) -> Optional[str]:
    """Detect ``git -c``, ``--config-env``, ``--exec-path``, and ``git config`` bypass vectors."""
    i = 1
    n = len(tokens)
    subcmd = ""
    subcmd_idx = -1
    two_arg_global = ("-C", "--work-tree", "--git-dir", "--namespace", "--super-prefix", "--attr-source")
    eq_global = ("-C", "--work-tree=", "--git-dir=", "--namespace=", "--super-prefix=", "--attr-source=")
    while i < n:
        tok = tokens[i]
        if tok == "--":
            break
        if tok == "--exec-path" or tok.startswith("--exec-path="):
            return "Blocked 'git --exec-path' binary path override."
        if tok in ("--upload-pack", "--receive-pack", "--exec") or tok.startswith(("--upload-pack=", "--receive-pack=", "--exec=")):
            return f"Blocked 'git {tok.split('=', 1)[0]}' external command execution override."
        if tok == "-c":
            kv = tokens[i + 1] if i + 1 < n else ""
            key = kv.split("=", 1)[0].strip().lower()
            if _is_blocked_git_config_key(kv):
                return f"Blocked 'git -c {key}' config override."
            i += 2
            continue
        if tok.startswith("-c") and len(tok) > 2:
            kv = tok[2:]
            key = kv.split("=", 1)[0].strip().lower()
            if _is_blocked_git_config_key(kv):
                return f"Blocked 'git -c {key}' config override."
            i += 1
            continue
        if tok == "--config-env":
            kv = tokens[i + 1] if i + 1 < n else ""
            key = kv.split("=", 1)[0].strip().lower()
            if _is_blocked_git_config_key(kv):
                return f"Blocked 'git --config-env={key}' config override."
            i += 2
            continue
        if tok.startswith("--config-env="):
            kv = tok[len("--config-env=") :]
            key = kv.split("=", 1)[0].strip().lower()
            if _is_blocked_git_config_key(kv):
                return f"Blocked 'git --config-env={key}' config override."
            i += 1
            continue
        if tok in two_arg_global:
            i += 2
            continue
        if tok.startswith(eq_global):
            i += 1
            continue
        if tok.startswith("-"):
            i += 1
            continue
        subcmd = tok
        subcmd_idx = i
        break

    if subcmd == "config" and subcmd_idx >= 0:
        read_flags = frozenset(
            ("--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l", "--get-color", "--get-colorbool")
        )
        write_flags = frozenset(("--unset", "--unset-all", "--replace-all", "--add"))
        val_flags = frozenset(("--file", "-f", "--blob", "--type", "-t", "--default", "--comment", "--value"))
        has_read_flag = False
        has_write_flag = False
        is_rename_section = False
        pos_args: list[str] = []
        j = subcmd_idx + 1
        saw_dd = False
        while j < n:
            rtok = tokens[j]
            if not saw_dd and rtok == "--":
                saw_dd = True
                j += 1
                continue
            if not saw_dd and rtok == "--rename-section":
                is_rename_section = True
                j += 1
                continue
            if not saw_dd and rtok in read_flags:
                has_read_flag = True
                j += 1
                continue
            if not saw_dd and rtok in write_flags:
                has_write_flag = True
                j += 1
                continue
            if not saw_dd and rtok in val_flags:
                j += 2
                continue
            if not saw_dd and rtok.startswith("-"):
                j += 1
                continue
            pos_args.append(rtok)
            j += 1
        if not has_read_flag and pos_args:
            if pos_args[0] == "rename-section":
                is_rename_section = True
                pos_args = pos_args[1:]
            elif pos_args[0] in ("get", "list"):
                has_read_flag = True
            elif pos_args[0] in ("set", "unset"):
                has_write_flag = True
                pos_args = pos_args[1:]
            if is_rename_section:
                protected_sections = (
                    "core",
                    "alias",
                    "include",
                    "includeif",
                    "diff",
                    "difftool",
                    "merge",
                    "mergetool",
                    "filter",
                    "credential",
                    "pager",
                    "sequence",
                    "protocol",
                    "remote",
                    "gpg",
                    "push",
                    "branch",
                )
                for s_arg in pos_args:
                    sec = s_arg.split(".", 1)[0].strip().lower()
                    if sec in protected_sections:
                        return f"Blocked 'git config rename-section' touching protected section '{sec}'."
            elif not has_read_flag and pos_args:
                if _is_blocked_git_config_key(pos_args[0]) and (
                    has_write_flag or len(pos_args) >= 2 or "=" in pos_args[0]
                ):
                    return "Blocked 'git config' modifying or unsetting core.hooksPath, alias.*, or include.path."
    elif subcmd == "branch" and subcmd_idx >= 0:
        b_args = tokens[subcmd_idx + 1 :]
        has_delete = False
        has_remote = False
        b_pos: list[str] = []
        for btok in b_args:
            if btok == "--":
                b_pos.extend(b_args[b_args.index(btok) + 1 :])
                break
            if btok in ("--delete", "--remotes"):
                has_delete = has_delete or btok == "--delete"
                has_remote = has_remote or btok == "--remotes"
            elif btok.startswith("-") and not btok.startswith("--"):
                if "d" in btok[1:] or "D" in btok[1:]:
                    has_delete = True
                if "r" in btok[1:]:
                    has_remote = True
            elif not btok.startswith("-"):
                b_pos.append(btok)
        if has_delete and has_remote:
            for ref in b_pos:
                ref_tail = ref.rsplit("/", 1)[-1]
                if ref_tail in ("main", "master"):
                    return f"Blocked 'git branch -dr {ref}' deletion of protected remote-tracking ref."
    elif subcmd == "update-ref" and subcmd_idx >= 0:
        u_args = tokens[subcmd_idx + 1 :]
        has_del = any(t == "-d" or (t.startswith("-") and not t.startswith("--") and "d" in t[1:]) for t in u_args)
        u_pos: list[str] = []
        ui = 0
        un = len(u_args)
        while ui < un:
            ua = u_args[ui]
            if ua == "--":
                u_pos.extend(u_args[ui + 1 :])
                break
            if ua == "--stdin":
                return "Blocked 'git update-ref --stdin' batch reference mutation."
            if ua == "-m":
                ui += 2
                continue
            if ua.startswith("-"):
                ui += 1
                continue
            u_pos.append(ua)
            ui += 1
        for uarg in u_pos:
            if re.match(r"^(?:refs/remotes/[^/]+|refs/heads)/(?:main|master)$", uarg) or uarg in ("HEAD", "@"):
                if has_del and re.match(r"^refs/remotes/[^/]+/(?:main|master)$", uarg):
                    return f"Blocked 'git update-ref -d {uarg}' deletion of protected remote-tracking ref."
                return f"Blocked 'git update-ref {uarg}' mutation of protected reference."
    elif subcmd == "clone" and subcmd_idx >= 0:
        c_args = tokens[subcmd_idx + 1 :]
        ci = 0
        cn = len(c_args)
        clone_val_short = set("obcj")
        clone_val_long = (
            "--origin",
            "--branch",
            "--config",
            "--jobs",
            "--depth",
            "--shallow-since",
            "--shallow-exclude",
            "--reference",
            "--reference-if-able",
            "--separate-git-dir",
            "--template",
            "--filter",
            "--bundle-uri",
            "--server-option",
        )
        while ci < cn:
            ct = c_args[ci]
            if ct == "--":
                break
            if ct == "-u":
                return "Blocked 'git clone -u' external command execution override."
            if ct == "--config":
                kv = c_args[ci + 1] if ci + 1 < cn else ""
                if _is_blocked_git_config_key(kv):
                    return f"Blocked 'git clone --config {kv.split('=', 1)[0].strip().lower()}' config override."
                ci += 2
                continue
            if ct.startswith("--config="):
                kv = ct[len("--config=") :]
                if _is_blocked_git_config_key(kv):
                    return f"Blocked 'git clone --config {kv.split('=', 1)[0].strip().lower()}' config override."
                ci += 1
                continue
            if ct.startswith("-") and not ct.startswith("--") and len(ct) > 1:
                for pos, ch in enumerate(ct[1:]):
                    rem = ct[1 + pos + 1 :]
                    if ch == "u":
                        return "Blocked 'git clone -u' external command execution override."
                    if ch == "c":
                        kv = rem if rem else (c_args[ci + 1] if ci + 1 < cn else "")
                        if _is_blocked_git_config_key(kv):
                            return f"Blocked 'git clone -c {kv.split('=', 1)[0].strip().lower()}' config override."
                    if ch in clone_val_short:
                        if not rem:
                            ci += 1
                        break
                ci += 1
                continue
            if ct in clone_val_long:
                ci += 2
                continue
            ci += 1

    for t in tokens[max(1, subcmd_idx + 1) :]:
        if t == "--":
            break
        if t in ("--upload-pack", "--receive-pack", "--exec") or t.startswith(("--upload-pack=", "--receive-pack=", "--exec=")):
            return f"Blocked 'git {t.split('=', 1)[0]}' external command execution override."
    return None


def _check_gh_api_bypass(tokens: list[str], raw_words: Optional[list[_RawWord]] = None) -> Optional[str]:
    """Detect ``gh alias set/import`` and ``gh api`` write requests to protected endpoints."""
    if len(tokens) >= 3 and tokens[1] == "alias" and tokens[2] in ("set", "import"):
        return f"Blocked 'gh alias' ({tokens[2]}) command alias override."
    if len(tokens) < 2 or tokens[1] != "api":
        return None
    method: Optional[str] = None
    has_write_flag = False
    has_graphql_file_or_mutation = False
    has_dynamic_query_or_ep = False
    endpoints: list[str] = []
    endpoint_raw_flags: list[bool] = []
    gh_val_flags = ("-H", "--header", "-q", "--jq", "-t", "--template", "--hostname", "--cache", "-R", "--repo", "-p", "--preview")
    gh_write_flags = ("-f", "-F", "--field", "--raw-field", "--input")
    j = 2
    n = len(tokens)
    while j < n:
        tok = tokens[j]
        tok_has_exp = bool(raw_words and j < len(raw_words) and (raw_words[j][3] or raw_words[j][4]))
        if tok == "--":
            for k in range(j + 1, n):
                endpoints.append(tokens[k])
                endpoint_raw_flags.append(bool(raw_words and k < len(raw_words) and (raw_words[k][3] or raw_words[k][4])))
            break
        if tok in ("-X", "--method"):
            if j + 1 < n:
                method = tokens[j + 1].upper()
            j += 2
            continue
        if tok.startswith("--method="):
            method = tok.split("=", 1)[1].upper()
            j += 1
            continue
        if tok in gh_write_flags:
            has_write_flag = True
            val = tokens[j + 1] if j + 1 < n else ""
            val_exp = bool(raw_words and (j + 1) < len(raw_words) and (raw_words[j + 1][3] or raw_words[j + 1][4]))
            if val_exp and ("query" in val.lower() or tok in ("-f", "-F", "--field", "--raw-field")):
                has_dynamic_query_or_ep = True
            if tok == "--input" or (tok in ("-F", "--field") and "=@" in val) or re.search(r"\bmutation\b", val, re.IGNORECASE):
                has_graphql_file_or_mutation = True
            j += 2
            continue
        if tok.startswith(("--field=", "--raw-field=", "--input=")):
            has_write_flag = True
            if tok_has_exp:
                has_dynamic_query_or_ep = True
            if tok.startswith("--input=") or (tok.startswith("--field=") and "=@" in tok) or re.search(r"\bmutation\b", tok, re.IGNORECASE):
                has_graphql_file_or_mutation = True
            j += 1
            continue
        if tok in gh_val_flags:
            j += 2
            continue
        if tok.startswith(("--header=", "--jq=", "--template=", "--hostname=", "--cache=", "--repo=", "--preview=")):
            j += 1
            continue
        if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
            flags = tok[1:]
            skip_next = False
            for pos, ch in enumerate(flags):
                rem = flags[pos + 1 :]
                if ch == "X":
                    if rem:
                        method = rem.upper()
                    elif j + 1 < n:
                        method = tokens[j + 1].upper()
                        skip_next = True
                    break
                if ch in ("f", "F"):
                    has_write_flag = True
                    val = rem if rem else (tokens[j + 1] if j + 1 < n else "")
                    val_exp = tok_has_exp if rem else bool(raw_words and (j + 1) < len(raw_words) and (raw_words[j + 1][3] or raw_words[j + 1][4]))
                    if val_exp:
                        has_dynamic_query_or_ep = True
                    if (ch == "F" and "=@" in val) or re.search(r"\bmutation\b", val, re.IGNORECASE):
                        has_graphql_file_or_mutation = True
                    if not rem:
                        skip_next = True
                    break
                if ch in ("H", "q", "t", "R", "p"):
                    if not rem:
                        skip_next = True
                    break
            j += 2 if skip_next else 1
            continue
        if tok.startswith("-"):
            j += 1
            continue
        endpoints.append(tok)
        endpoint_raw_flags.append(tok_has_exp)
        j += 1

    is_write = (method not in ("GET", "HEAD")) if method is not None else has_write_flag
    for ep, ep_exp in zip(endpoints, endpoint_raw_flags):
        try:
            parsed_path = urllib.parse.urlsplit(ep).path
        except ValueError:
            parsed_path = ep.split("?", 1)[0].split("#", 1)[0]
        raw_ep_path = urllib.parse.unquote(parsed_path)
        norm_path = posixpath.normpath("/" + raw_ep_path.lstrip("/")).strip("/").lower()
        if (norm_path == "graphql" or norm_path.endswith("/graphql")) and (
            has_graphql_file_or_mutation or has_dynamic_query_or_ep or (method is not None and method not in ("GET", "HEAD", "POST"))
        ):
            return "Blocked 'gh api graphql' mutation or uninspectable input."
        if is_write and ep_exp:
            return f"Blocked 'gh api' write request to dynamic endpoint '{ep}'."
        if is_write and re.search(r"(?:^|/)(pulls|merges|git/refs|refs|contents|merge-upstream)(?:/|$)", norm_path):
            return f"Blocked 'gh api' write request to protected GitHub endpoint '{ep}'."
    return None


def _is_gh_pr_subcommand(seg: list[str], subcmd: str) -> bool:
    """Return ``True`` when ``seg`` invokes ``gh pr <subcmd>``, skipping flags like ``-R/--repo``."""
    n = len(seg)
    i = 1
    pr_idx = -1
    gh_val_flags = ("-R", "--repo", "--hostname")
    while i < n:
        tok = seg[i]
        if tok == "--":
            break
        if tok in gh_val_flags:
            i += 2
            continue
        if tok.startswith(("--repo=", "--hostname=")):
            i += 1
            continue
        if tok.startswith("-R") and len(tok) > 2:
            i += 1
            continue
        if tok.startswith("-"):
            i += 1
            continue
        if tok == "pr":
            pr_idx = i
        break
    if pr_idx < 0:
        return False
    j = pr_idx + 1
    while j < n:
        tok = seg[j]
        if tok == "--":
            break
        if tok in ("-R", "--repo"):
            j += 2
            continue
        if tok.startswith("--repo="):
            j += 1
            continue
        if tok.startswith("-R") and len(tok) > 2:
            j += 1
            continue
        if tok.startswith("-"):
            j += 1
            continue
        return tok == subcmd
    return False


def _is_gh_pr_create(seg: list[str]) -> bool:
    """Return ``True`` when ``seg`` invokes ``gh pr create``, skipping flags like ``-R/--repo``."""
    return _is_gh_pr_subcommand(seg, "create")
