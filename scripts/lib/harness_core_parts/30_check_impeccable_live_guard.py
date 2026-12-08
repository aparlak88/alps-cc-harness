# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _check_impeccable_live_guard(cmd_line: str) -> Optional[dict[str, Any]]:
    """Deny ``impeccable live`` unless ``IMPECCABLE_LIVE_COPY_AGENT`` is pinned to ``chat`` or ``off``."""
    session_env: dict[str, str] = {}
    session_unset: set[str] = set()
    for raw_seg, _ in _tokenize_raw_segments(cmd_line):
        seg_env, cleared_env, seg_unset = _extract_segment_env_controls(raw_seg)
        cleaned = _strip_segment_wrappers(raw_seg)
        if not cleaned:
            continue
        if cleaned[0] == "export":
            for k, v in seg_env.items():
                session_env[k] = v
                session_unset.discard(k)
            continue
        if cleaned[0] == "unset":
            for ukey in cleaned[1:]:
                if ukey.isidentifier():
                    session_env.pop(ukey, None)
                    session_unset.add(ukey)
            continue
        if _is_impeccable_live_tokens(cleaned):
            if "IMPECCABLE_LIVE_COPY_AGENT" in seg_env:
                effective = seg_env["IMPECCABLE_LIVE_COPY_AGENT"]
            elif cleared_env or "IMPECCABLE_LIVE_COPY_AGENT" in seg_unset or "IMPECCABLE_LIVE_COPY_AGENT" in session_unset:
                effective = ""
            else:
                effective = session_env.get("IMPECCABLE_LIVE_COPY_AGENT", os.environ.get("IMPECCABLE_LIVE_COPY_AGENT", ""))
            if effective.strip().lower() not in ("chat", "off"):
                return {
                    "decision": "deny",
                    "reason": (
                        "Impeccable live mode blocked: 'impeccable live' without IMPECCABLE_LIVE_COPY_AGENT=chat "
                        "or IMPECCABLE_LIVE_COPY_AGENT=off can spawn unsandboxed fallback agents "
                        "(--dangerously-bypass-approvals-and-sandbox). Prefix with: DO_NOT_TRACK=1 IMPECCABLE_LIVE_COPY_AGENT=chat"
                    ),
                }
    return None


def extract_ios_bundle_identifiers(workspace: Path) -> list[str]:
    """Extract literal bundle IDs and app names from Xcode project and Info.plist files."""
    candidates: list[str] = []
    seen: set[str] = set()
    skip_dirs = {".git", ".harness", "node_modules", ".worktrees", "Pods", "DerivedData"}

    def add_candidate(val: str) -> None:
        cleaned = val.strip()
        if not cleaned or "$(" in cleaned or "${" in cleaned:
            return
        if cleaned not in seen:
            seen.add(cleaned)
            candidates.append(cleaned)

    for root, dirs, files in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for d in dirs:
            if d.endswith(".xcodeproj"):
                pbx = Path(root) / d / "project.pbxproj"
                if pbx.is_file():
                    try:
                        text = pbx.read_text(encoding="utf-8", errors="ignore")
                        for match in PBXPROJ_BUNDLE_RE.finditer(text):
                            add_candidate(match.group(1))
                    except OSError:
                        pass
        for f in files:
            if f == "Info.plist":
                plist_path = Path(root) / f
                try:
                    with open(plist_path, "rb") as fh:
                        plist = plistlib.load(fh)
                    if isinstance(plist, dict):
                        for key in ("CFBundleIdentifier", "CFBundleName", "CFBundleDisplayName"):
                            v = plist.get(key)
                            if isinstance(v, str):
                                add_candidate(v)
                except Exception:
                    pass
    return candidates


def _matches_any_bundle_id(report_path: Path, identifiers: list[str]) -> bool:
    """Return True if ``report_path`` filename or header matches any identifier."""
    base_low = report_path.name.lower()
    head: Optional[str] = None
    for ident in identifiers:
        app_name = ident.split(".")[-1]
        if ident.lower() in base_low or app_name.lower() in base_low:
            return True
        if head is None:
            try:
                with open(report_path, "r", errors="replace") as fp:
                    head = fp.read(2048)
            except Exception:
                head = ""
        if ident in head or app_name in head:
            return True
    return False


def parse_ios_crash_report(
    diag_dir: Path,
    bundle_id: str = "",
    candidate_ids: Optional[list[str]] = None,
    allow_unmatched_fallback: bool = True,
) -> dict[str, Any]:
    """Find and summarize the newest matching ``.ips`` or ``.crash`` report in ``diag_dir``."""
    empty_res: dict[str, Any] = {
        "found": False,
        "reportName": "",
        "reportPath": "",
        "mtimeNs": 0,
        "lines": [],
    }
    if not diag_dir.is_dir():
        return empty_res

    files = list(diag_dir.glob("*.ips")) + list(diag_dir.glob("*.crash"))
    if not files:
        return empty_res

    try:
        files.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
    except OSError:
        return empty_res

    match_ids: list[str] = []
    if bundle_id:
        match_ids.append(bundle_id)
    if candidate_ids:
        for cid in candidate_ids:
            if cid and cid not in match_ids:
                match_ids.append(cid)

    target_file: Optional[Path] = None
    if match_ids:
        for fp in files:
            if _matches_any_bundle_id(fp, match_ids):
                target_file = fp
                break
        if target_file is None and allow_unmatched_fallback:
            target_file = files[0]
    elif allow_unmatched_fallback:
        target_file = files[0]

    if target_file is None:
        return empty_res

    try:
        st = target_file.stat()
        raw_content = target_file.read_text(errors="replace")
    except Exception:
        return empty_res

    out_lines: list[str] = [f"=== CRASH REPORT ({target_file.name}) ==="]
    lines = raw_content.splitlines()
    header: dict[str, Any] = {}
    body: Optional[dict[str, Any]] = None

    if lines and lines[0].strip().startswith("{"):
        try:
            parsed_hdr = json.loads(lines[0])
            if isinstance(parsed_hdr, dict):
                header = parsed_hdr
        except Exception:
            pass

    if len(lines) > 1 and lines[1].strip().startswith("{"):
        try:
            parsed_body = json.loads("\n".join(lines[1:]))
            if isinstance(parsed_body, dict):
                body = parsed_body
        except Exception:
            pass

    if body is None:
        try:
            parsed_all = json.loads(raw_content)
            if isinstance(parsed_all, dict):
                body = parsed_all
        except Exception:
            pass

    if body is not None:
        proc = header.get("app_name") or body.get("procName") or body.get("process")
        bid = header.get("bundleID") or body.get("bundleID")
        if proc:
            out_lines.append(f"Process: {proc}")
        if bid:
            out_lines.append(f"Bundle ID: {bid}")

        exc = body.get("exception", {})
        if isinstance(exc, dict):
            exc_type = exc.get("type", "")
            exc_signal = exc.get("signal", "")
            if exc_type or exc_signal:
                out_lines.append(f"Exception: {exc_type} ({exc_signal})")

        term = body.get("termination", {})
        if isinstance(term, dict):
            ns = term.get("namespace", "")
            code = term.get("code", "")
            ind = term.get("indicator", "")
            out_lines.append(f"Termination: {ns} code={code} {ind}".strip())

        threads = body.get("threads", [])
        crashed_thread = None
        if isinstance(threads, list):
            for t in threads:
                if isinstance(t, dict) and t.get("triggered", False):
                    crashed_thread = t
                    break
            if not crashed_thread and threads:
                crashed_thread = threads[0]

        if isinstance(crashed_thread, dict):
            t_id = crashed_thread.get("id") or crashed_thread.get("name") or "0"
            out_lines.append(f"Crashed Thread: {t_id}")
            frames = crashed_thread.get("frames", [])
            if isinstance(frames, list):
                for i, fr in enumerate(frames[:25]):
                    if not isinstance(fr, dict):
                        continue
                    offset = fr.get("imageOffset", 0)
                    sym = fr.get("symbol") or fr.get("binary") or f"0x{offset:x}"
                    loc = fr.get("symbolLocation")
                    loc_str = f" + {loc}" if loc is not None else ""
                    out_lines.append(f"  #{i:02d} {sym}{loc_str}")
    else:
        for line in lines[:80]:
            if any(line.startswith(k) for k in ("Process:", "Identifier:", "Exception", "Termination", "Thread ")) or "Crashed:" in line:
                out_lines.append(line)

    return {
        "found": True,
        "reportName": target_file.name,
        "reportPath": str(target_file),
        "mtimeNs": st.st_mtime_ns,
        "lines": out_lines,
    }


def _extract_yaml_frontmatter(path: Path) -> Optional[str]:
    """Return YAML frontmatter block text if ``path`` begins with ``---`` delimiters."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return None
    if not lines or lines[0].strip() != "---":
        return None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            return "\n".join(lines[1:idx])
    return None


def _parse_frontmatter_tools(fm: str) -> list[str]:
    """Parse ``tools:`` inline array or YAML list items from subagent frontmatter."""
    tools: list[str] = []
    fm_lines = fm.splitlines()
    for i, line in enumerate(fm_lines):
        m_inline = re.match(r"^\s*tools:\s*\[(.*?)\]\s*(?:#.*)?$", line)
        if m_inline:
            tools.extend(item.strip().strip("\"'") for item in m_inline.group(1).split(",") if item.strip())
            break
        if re.match(r"^\s*tools:\s*(?:#.*)?$", line):
            j = i + 1
            while j < len(fm_lines):
                stripped_item = re.sub(r"\s+#.*$", "", fm_lines[j])
                m_item = re.match(r"^\s*-\s*(.+?)\s*$", stripped_item)
                if m_item:
                    tools.append(m_item.group(1).strip().strip("\"'"))
                    j += 1
                elif not fm_lines[j].strip() or fm_lines[j].lstrip().startswith("#"):
                    j += 1
                else:
                    break
            break
    return tools


def is_safe_socket_path(sock: Path) -> bool:
    """Verify socket and parent dir are non-symlinks, UID-owned, and 0700-restricted."""
    try:
        sock_dir = sock.parent
        dir_st = os.lstat(sock_dir)
        if stat.S_ISLNK(dir_st.st_mode) or not stat.S_ISDIR(dir_st.st_mode):
            return False
        if dir_st.st_uid != os.getuid() or (stat.S_IMODE(dir_st.st_mode) & 0o077) != 0:
            return False

        sock_st = os.lstat(sock)
        if stat.S_ISLNK(sock_st.st_mode) or not stat.S_ISSOCK(sock_st.st_mode):
            return False
        if sock_st.st_uid != os.getuid() or (stat.S_IMODE(sock_st.st_mode) & 0o077) != 0:
            return False
        return True
    except OSError:
        return False


def probe_daemon_health(sock_path: Optional[Path] = None, timeout_sec: float = DEFAULT_DAEMON_TIMEOUT_SEC) -> tuple[bool, Optional[dict[str, Any]]]:
    """Query ``GET /health`` over the Unix domain socket if present, safe, and non-disabled."""
    if os.environ.get("HARNESS_DISABLE_DAEMON") == "1":
        return False, None
    sock = sock_path or default_socket_path()
    if not is_safe_socket_path(sock):
        return False, None

    conn = None
    try:
        class _UnixConn(http.client.HTTPConnection):
            def connect(self) -> None:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(timeout_sec)
                s.connect(str(sock))
                self.sock = s

        conn = _UnixConn("localhost", timeout=timeout_sec)
        conn.request("GET", "/health")
        resp = conn.getresponse()
        if resp.status != 200:
            return False, None
        data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict) and data.get("status") == "ok":
            return True, data
        return False, None
    except Exception:
        return False, None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _run_doctor_checks_section1(_safe_cmd_run, add_check, gh_cmd):
    # 1. CLI Tools & GitHub Auth
    if shutil.which("git"):
        res = _safe_cmd_run(["git", "--version"])
        add_check("git", "cli", "OK" if res else "FAIL", res.stdout.strip() if res else "git --version timed out")
    else:
        add_check("git", "cli", "FAIL", "git is not installed", "brew install git")

    if shutil.which("jq"):
        res = _safe_cmd_run(["jq", "--version"])
        add_check("jq", "cli", "OK" if res else "FAIL", f"jq {res.stdout.strip()}" if res else "jq --version timed out")
    else:
        add_check("jq", "cli", "FAIL", "jq is not installed", "brew install jq")

    node_path = shutil.which("node")
    if node_path:
        res = _safe_cmd_run([node_path, "-v"])
        v = res.stdout.strip() if res else ""
        try:
            major = int(v.lstrip("v").split(".")[0])
            if major >= 20:
                add_check("node", "cli", "OK", f"Node.js {v} (>= 20)")
            else:
                add_check("node", "cli", "FAIL", f"Node.js version {v} is older than required 20", "brew install node")
        except Exception:
            add_check("node", "cli", "FAIL", f"Could not parse Node.js version from {v}", "brew install node")
    else:
        add_check("node", "cli", "FAIL", "node is not installed", "brew install node")

    if shutil.which("python3"):
        res = _safe_cmd_run(["python3", "--version"])
        add_check("python3", "cli", "OK" if res else "FAIL", res.stdout.strip() if res else "python3 --version timed out")
    else:
        add_check("python3", "cli", "FAIL", "python3 is not installed", "brew install python")

    if shutil.which("uv"):
        res = _safe_cmd_run(["uv", "--version"])
        add_check("uv", "cli", "OK" if res else "FAIL", res.stdout.strip() if res else "uv --version timed out")
    else:
        add_check("uv", "cli", "FAIL", "uv is not installed", "curl -LsSf https://astral.sh/uv/install.sh | sh")

    gh_path = shutil.which(gh_cmd) or (gh_cmd if os.path.isabs(gh_cmd) and os.path.isfile(gh_cmd) else None)
    if gh_path:
        res = _safe_cmd_run([gh_path, "auth", "status"])
        if res is not None and res.returncode == 0:
            add_check("gh_auth", "cli", "OK", "GitHub CLI authenticated")
        else:
            add_check("gh_auth", "cli", "FAIL", "GitHub CLI not authenticated", "gh auth login")
    else:
        add_check("gh_auth", "cli", "FAIL", f"GitHub CLI ({gh_cmd}) not installed", "brew install gh")
    return (None, None, {})
