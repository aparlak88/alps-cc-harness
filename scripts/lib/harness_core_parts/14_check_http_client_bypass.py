# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _check_http_client_bypass(
    cmd_base: str,
    raw_seg: str,
    tokens: list[str],
    in_piped_stdin: bool,
    cwds: Optional[list[Path]],
    written_targets: Optional[set[str]],
) -> Optional[str]:
    """Detect ``curl`` and ``wget`` write requests targeting ``api.github.com``."""
    groups: list[list[str]] = [[]]
    if cmd_base == "curl":
        for tok in tokens[1:]:
            if tok in ("--next", "-:"):
                groups.append([])
            else:
                groups[-1].append(tok)
    else:
        groups = [tokens[1:]]

    curl_write_long = (
        "--data",
        "--data-raw",
        "--data-binary",
        "--data-ascii",
        "--data-urlencode",
        "--form",
        "--form-string",
        "--json",
        "--upload-file",
        "--expand-data",
        "--expand-data-raw",
        "--expand-data-binary",
        "--expand-data-ascii",
        "--expand-data-urlencode",
        "--expand-json",
        "--expand-form",
        "--expand-form-string",
    )
    curl_val_long = (
        "--user-agent",
        "--header",
        "--output",
        "--user",
        "--referer",
        "--cookie",
        "--cookie-jar",
        "--write-out",
        "--proxy",
        "--proxy-user",
        "--cert",
        "--dump-header",
        "--max-time",
        "--range",
        "--url",
        "--connect-to",
        "--resolve",
        "--ftp-port",
        "--quote",
        "--speed-limit",
        "--speed-time",
        "--telnet-option",
        "--time-cond",
        "--continue-at",
        "--interface",
        "--cacert",
        "--capath",
        "--key",
        "--pass",
        "--oauth2-bearer",
        "--noproxy",
        "--trace",
        "--trace-ascii",
        "--stderr",
        "--etag-save",
        "--etag-compare",
        "--unix-socket",
        "--abstract-unix-socket",
        "--netrc-file",
        "--dns-servers",
    )
    curl_bool_long = frozenset(
        (
            "--silent",
            "--verbose",
            "--insecure",
            "--location",
            "--fail",
            "--fail-with-body",
            "--compressed",
            "--show-error",
            "--head",
            "--include",
            "--get",
            "--globoff",
            "--remote-name",
            "--remote-header-name",
            "--remote-time",
            "--netrc",
            "--no-buffer",
            "--parallel",
            "--proxytunnel",
            "--disable",
            "--append",
            "--use-ascii",
            "--http1.1",
            "--http2",
            "--ipv4",
            "--ipv6",
        )
    )
    curl_other_val_short = "AbcCDeEHmoPQrtUuwxyYz"
    wget_write_long = ("--post-data", "--post-file", "--body-data", "--body-file")
    wget_val_long = (
        "--user-agent",
        "--output-document",
        "--output-file",
        "--append-output",
        "--directory-prefix",
        "--timeout",
        "--tries",
        "--header",
        "--referer",
        "--user",
        "--password",
        "--http-user",
        "--http-password",
        "--load-cookies",
        "--save-cookies",
        "--bind-address",
        "--ca-certificate",
        "--ca-directory",
        "--exclude-domains",
        "--domains",
        "--accept",
        "--reject",
        "--wait",
        "--limit-rate",
    )
    wget_bool_long = frozenset(
        (
            "--quiet",
            "--verbose",
            "--no-verbose",
            "--continue",
            "--no-check-certificate",
            "--spider",
            "--server-response",
            "--content-disposition",
            "--timestamping",
            "--recursive",
            "--no-parent",
            "--mirror",
        )
    )
    wget_other_val_short = "UOoaPTt"

    for grp in groups:
        explicit_method: Optional[str] = None
        has_write_method = False
        has_implicit_write = False
        has_upload_or_json = False
        has_get_flag = False
        has_globoff = False
        has_variable_or_expand_url = False
        after_unknown_long = False
        curl_cfg_files: list[str] = []
        wget_input_files: list[str] = []
        wget_config_files: list[str] = []
        wget_exec_cmds: list[str] = []
        j = 0
        gn = len(grp)
        while j < gn:
            tok = grp[j]
            if after_unknown_long:
                after_unknown_long = False
                if tok == "--":
                    break
                if tok in ("-G", "--get", "--no-get", "-g", "--globoff", "--no-globoff") or not tok.startswith("-"):
                    j += 1
                    continue
            if tok == "--":
                break
            if tok in ("-X", "--request", "--method"):
                if j + 1 < gn:
                    mval = grp[j + 1].upper()
                    explicit_method = mval
                    if mval not in ("GET", "HEAD"):
                        has_write_method = True
                j += 2
                continue
            if tok.startswith(("--request=", "--method=")):
                mval = tok.split("=", 1)[1].upper()
                explicit_method = mval
                if mval not in ("GET", "HEAD"):
                    has_write_method = True
                j += 1
                continue
            if cmd_base == "curl":
                if tok == "--globoff":
                    has_globoff = True
                    j += 1
                    continue
                if tok == "--no-globoff":
                    has_globoff = False
                    j += 1
                    continue
                if tok in ("-G", "--get"):
                    has_get_flag = True
                    j += 1
                    continue
                if tok == "--no-get":
                    has_get_flag = False
                    j += 1
                    continue
                if tok == "--expand-config" or tok.startswith("--expand-config="):
                    return "Blocked uninspectable 'curl --expand-config' execution."
                if tok in ("--variable", "--expand-url"):
                    has_variable_or_expand_url = True
                    j += 2
                    continue
                if tok.startswith(("--variable=", "--expand-url=")):
                    has_variable_or_expand_url = True
                    j += 1
                    continue
                if tok == "--expand-request":
                    has_variable_or_expand_url = True
                    has_write_method = True
                    j += 2
                    continue
                if tok.startswith("--expand-request="):
                    has_variable_or_expand_url = True
                    has_write_method = True
                    j += 1
                    continue
                if tok in ("-K", "--config"):
                    curl_cfg_files.append(grp[j + 1] if j + 1 < gn else "-")
                    j += 2
                    continue
                if tok.startswith("--config="):
                    curl_cfg_files.append(tok[len("--config=") :])
                    j += 1
                    continue
                if tok in curl_write_long:
                    has_implicit_write = True
                    if tok.startswith("--expand-"):
                        has_variable_or_expand_url = True
                    if tok in ("--form", "--form-string", "--json", "--upload-file", "--expand-json", "--expand-form", "--expand-form-string"):
                        has_upload_or_json = True
                    j += 2
                    continue
                if tok.startswith(tuple(f + "=" for f in curl_write_long)):
                    has_implicit_write = True
                    if tok.startswith("--expand-"):
                        has_variable_or_expand_url = True
                    if tok.startswith(("--form=", "--form-string=", "--json=", "--upload-file=", "--expand-json=", "--expand-form=", "--expand-form-string=")):
                        has_upload_or_json = True
                    j += 1
                    continue
                if tok.startswith("--expand-"):
                    has_variable_or_expand_url = True
                    j += 1 if "=" in tok else 2
                    continue
                if tok in curl_val_long:
                    j += 2
                    continue
                if tok.startswith("--"):
                    if "=" not in tok and tok not in curl_bool_long:
                        after_unknown_long = True
                    j += 1
                    continue
                if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
                    flags = tok[1:]
                    skip_next = False
                    for pos, ch in enumerate(flags):
                        rem = flags[pos + 1 :]
                        if ch == "g":
                            has_globoff = True
                        elif ch == "G":
                            has_get_flag = True
                        elif ch == "K":
                            if rem:
                                curl_cfg_files.append(rem)
                            elif j + 1 < gn:
                                curl_cfg_files.append(grp[j + 1])
                                skip_next = True
                            else:
                                curl_cfg_files.append("-")
                            break
                        elif ch == "X":
                            mval = rem.upper() if rem else (grp[j + 1].upper() if j + 1 < gn else "")
                            if mval:
                                explicit_method = mval
                                if mval not in ("GET", "HEAD"):
                                    has_write_method = True
                            if not rem and j + 1 < gn:
                                skip_next = True
                            break
                        elif ch in ("d", "F", "T"):
                            has_implicit_write = True
                            if ch in ("F", "T"):
                                has_upload_or_json = True
                            if not rem:
                                skip_next = True
                            break
                        elif ch in curl_other_val_short:
                            if not rem:
                                skip_next = True
                            break
                    j += 2 if skip_next else 1
                    continue
            else:
                if tok in ("-e", "--execute"):
                    if j + 1 < gn:
                        wget_exec_cmds.append(grp[j + 1])
                    j += 2
                    continue
                if tok.startswith("--execute="):
                    wget_exec_cmds.append(tok[len("--execute=") :])
                    j += 1
                    continue
                if tok == "--config":
                    wget_config_files.append(grp[j + 1] if j + 1 < gn else "-")
                    j += 2
                    continue
                if tok.startswith("--config="):
                    wget_config_files.append(tok[len("--config=") :])
                    j += 1
                    continue
                if tok in wget_write_long:
                    has_implicit_write = True
                    j += 2
                    continue
                if tok.startswith(tuple(f + "=" for f in wget_write_long)):
                    has_implicit_write = True
                    j += 1
                    continue
                if tok in ("-i", "--input-file"):
                    wget_input_files.append(grp[j + 1] if j + 1 < gn else "-")
                    j += 2
                    continue
                if tok.startswith("--input-file="):
                    wget_input_files.append(tok[len("--input-file=") :])
                    j += 1
                    continue
                if tok in wget_val_long:
                    j += 2
                    continue
                if tok.startswith("--"):
                    if "=" not in tok and tok not in wget_bool_long:
                        after_unknown_long = True
                    j += 1
                    continue
                if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
                    flags = tok[1:]
                    skip_next = False
                    for pos, ch in enumerate(flags):
                        rem = flags[pos + 1 :]
                        if ch == "i":
                            if rem:
                                wget_input_files.append(rem)
                            elif j + 1 < gn:
                                wget_input_files.append(grp[j + 1])
                                skip_next = True
                            else:
                                wget_input_files.append("-")
                            break
                        if ch == "e":
                            if rem:
                                wget_exec_cmds.append(rem)
                            elif j + 1 < gn:
                                wget_exec_cmds.append(grp[j + 1])
                                skip_next = True
                            break
                        if ch in wget_other_val_short:
                            if not rem:
                                skip_next = True
                            break
                    j += 2 if skip_next else 1
                    continue
            j += 1

        if cmd_base == "curl" and curl_cfg_files:
            for cfg_path in curl_cfg_files:
                cfg_state = {"has_write": False}
                targets_gh, uninspectable = _inspect_url_file(
                    cfg_path, cwds, in_piped_stdin, raw_seg, written_targets=written_targets, is_curl_cfg=True, cfg_state=cfg_state
                )
                if cfg_state["has_write"]:
                    has_write_method = True
                if targets_gh:
                    return "Blocked 'curl' config file targeting api.github.com."
                if uninspectable:
                    return "Blocked uninspectable 'curl --config' execution."
        if cmd_base == "wget":
            for ecmd in wget_exec_cmds:
                ecmd_str = ecmd.strip()
                norm_e = ecmd_str.lower().replace("-", "").replace("_", "")
                ekey = norm_e.split("=", 1)[0].strip()
                eval_v = norm_e.split("=", 1)[1].strip() if "=" in norm_e else ""
                eval_orig = ecmd_str.split("=", 1)[1].strip().strip("\"'") if "=" in ecmd_str else ""
                if ekey in ("postdata", "postfile", "bodydata", "bodyfile"):
                    has_implicit_write = True
                elif ekey in ("input", "inputfile"):
                    has_implicit_write = True
                    if eval_orig:
                        wget_input_files.append(eval_orig)
                elif ekey == "method" and eval_v.upper() not in ("GET", "HEAD", ""):
                    has_write_method = True
            for cfg_path in wget_config_files:
                cfg_state = {"has_write": False, "input_files": []}
                targets_gh, uninspectable = _inspect_url_file(
                    cfg_path, cwds, in_piped_stdin, raw_seg, written_targets=written_targets, is_curl_cfg=True, cfg_state=cfg_state
                )
                if cfg_state["has_write"]:
                    has_write_method = True
                wget_input_files.extend(cfg_state.get("input_files", []))
                if targets_gh:
                    return "Blocked 'wget' config file targeting api.github.com."
                if uninspectable:
                    return "Blocked uninspectable 'wget --config' execution."

        host_check_allow_glob = (cmd_base == "curl") and (not has_globoff)
        method_forces_write = has_write_method or (
            explicit_method is not None and explicit_method not in ("GET", "HEAD")
        )
        if cmd_base == "curl":
            effective_implicit = has_implicit_write and not (
                has_get_flag and not has_upload_or_json and not has_write_method
            )
            is_write = effective_implicit or method_forces_write
        else:
            is_write = has_implicit_write or method_forces_write

        if cmd_base == "curl" and is_write and has_variable_or_expand_url:
            return "Blocked 'curl' write request with dynamic --variable/--expand-url expansion."
        if cmd_base == "wget" and is_write and wget_input_files:
            for inp in wget_input_files:
                targets_gh, uninspectable = _inspect_url_file(
                    inp, cwds, in_piped_stdin, raw_seg, written_targets=written_targets
                )
                if targets_gh:
                    return "Blocked 'wget' input file targeting api.github.com."
                if uninspectable:
                    return "Blocked uninspectable 'wget --input-file' write execution."
        if is_write and any(_has_github_api_host(tok, allow_glob=host_check_allow_glob) for tok in grp):
            return f"Blocked '{cmd_base}' write request targeting api.github.com."
    return None
