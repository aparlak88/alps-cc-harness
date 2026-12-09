# Part of harness_core: executed into the shared harness_core module namespace
# by scripts/lib/harness_core.py (see _load_parts). Not importable on its own.
from __future__ import annotations

def _apply_cd_segment_checked(tokens: list[str], current_cwd: Path, prev_cwd: Path) -> tuple[Path, Path, bool]:
    """Compute ``(next_cwd, prev_cwd, portable)`` for a ``cd`` segment conservatively across bash/zsh."""
    idx = 1
    saw_double_dash = False
    physical = False
    portable = True
    pos_args: list[str] = []
    while idx < len(tokens):
        tok = tokens[idx]
        if not saw_double_dash and tok == "--":
            saw_double_dash = True
            idx += 1
            continue
        if not saw_double_dash and tok.startswith("-") and tok != "-":
            if all(ch in "LP" for ch in tok[1:]):
                physical = tok[-1] == "P"
            else:
                portable = False
            idx += 1
            continue
        pos_args.append(tok)
        idx += 1

    if len(pos_args) > 1:
        portable = False
    target = pos_args[0] if pos_args else ""

    if not target or target == "~":
        nxt = Path.home()
    elif target == "-":
        nxt = prev_cwd
    else:
        nxt = _resolve_dir_arg(current_cwd, target, physical=physical)
    return nxt, current_cwd, portable


def _apply_cd_segment(tokens: list[str], current_cwd: Path, prev_cwd: Path) -> tuple[Path, Path]:
    """Compute next ``(current_cwd, prev_cwd)`` after a ``cd`` command segment."""
    nxt, prev, _ = _apply_cd_segment_checked(tokens, current_cwd, prev_cwd)
    return nxt, prev


_CONTROL_KEYWORD_RE = re.compile(r"^\s*(?:(?:if|then|else|elif|while|until|do)\b|[!{](?:\s|$))")


def _dedup_paths(paths: list[Path]) -> list[Path]:
    """Return ``paths`` preserving order with duplicate string paths removed."""
    seen: set[str] = set()
    out: list[Path] = []
    for p in paths:
        k = str(p)
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def iter_command_segments_with_cwd(cmd_line: str, initial_cwd: Path) -> list[tuple[list[str], Path]]:
    """Parse command segments while tracking left-to-right ``cd`` and subshell ``(...)`` state."""
    try:
        current_cwd = Path(os.path.realpath(str(initial_cwd)))
    except OSError:
        current_cwd = initial_cwd
    prev_cwd = current_cwd
    cwd_stack: list[tuple[Path, Path]] = []
    out: list[tuple[list[str], Path]] = []

    for raw_seg, delim in _tokenize_raw_segments(cmd_line):
        cleaned = _strip_segment_wrappers(raw_seg)
        if cleaned:
            out.append((cleaned, current_cwd))
            if cleaned[0] == "cd" and delim not in ("|", "|&", "&"):
                current_cwd, prev_cwd = _apply_cd_segment(cleaned, current_cwd, prev_cwd)

        if delim == "(":
            cwd_stack.append((current_cwd, prev_cwd))
        elif delim == ")" and cwd_stack:
            current_cwd, prev_cwd = cwd_stack.pop()

    return out


def _apply_pushd_popd_segment(
    tokens: list[str], current_cwd: Path, prev_cwd: Path, dir_stack: list[Path]
) -> tuple[Path, Path, bool]:
    """Compute ``(next_cwd, prev_cwd, portable)`` for a ``pushd`` or ``popd`` segment, mutating ``dir_stack``."""
    if not tokens:
        return current_cwd, prev_cwd, False
    cmd = tokens[0]
    saw_double_dash = False
    no_cd = False
    portable = True
    pos_args: list[str] = []
    for tok in tokens[1:]:
        if not saw_double_dash and tok == "--":
            saw_double_dash = True
            continue
        if not saw_double_dash and tok == "-n":
            no_cd = True
            continue
        if not saw_double_dash and re.match(r"^[+-]\d+$", tok):
            portable = False
            continue
        if not saw_double_dash and tok.startswith("-") and tok != "-":
            portable = False
            continue
        pos_args.append(tok)

    if no_cd or len(pos_args) > 1:
        portable = False

    if cmd == "pushd":
        if no_cd:
            if pos_args:
                target = pos_args[0]
                nxt = Path.home() if target == "~" else (prev_cwd if target == "-" else _resolve_dir_arg(current_cwd, target))
                dir_stack.append(nxt)
            return current_cwd, prev_cwd, False
        if pos_args:
            target = pos_args[0]
            if target == "~":
                nxt = Path.home()
            elif target == "-":
                nxt = prev_cwd
            else:
                nxt = _resolve_dir_arg(current_cwd, target)
            dir_stack.append(current_cwd)
            return nxt, current_cwd, portable
        if dir_stack:
            nxt = dir_stack.pop()
            dir_stack.append(current_cwd)
            return nxt, current_cwd, portable
        return current_cwd, prev_cwd, False

    if cmd == "popd":
        if no_cd:
            if dir_stack:
                dir_stack.pop()
            return current_cwd, prev_cwd, False
        if pos_args:
            return current_cwd, prev_cwd, False
        if dir_stack:
            nxt = dir_stack.pop()
            return nxt, current_cwd, portable
        return current_cwd, prev_cwd, False

    return current_cwd, prev_cwd, False
