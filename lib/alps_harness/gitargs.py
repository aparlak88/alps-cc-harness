"""Approximate git command-line scanning for the Bash gate.

Unknown options are taken as flags; a long-option abbreviation of four or more
characters matches every option it is a prefix of (git itself rejects
ambiguous ones). Use exact comparisons (`Args.names()`) when an option would
*exempt* a command, so an abbreviation can only make the gate stricter.
"""
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

_GLOBAL_WITH_VALUE = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace",
                                "--config-env", "--super-prefix"})


@dataclass
class Args:
    opts: List[Tuple[str, Optional[str]]] = field(default_factory=list)
    pos: List[str] = field(default_factory=list)       # positionals before `--`
    after_dd: List[str] = field(default_factory=list)  # everything after `--`
    dd: bool = False

    def has(self, *names: str) -> bool:
        return any(matches(o, n) for o, _ in self.opts for n in names)

    def values(self, *names: str) -> List[Optional[str]]:
        return [v for o, v in self.opts if any(matches(o, n) for n in names)]

    def names(self) -> set:
        return {o for o, _ in self.opts}

    @property
    def positionals(self) -> List[str]:
        return self.pos + self.after_dd


def matches(opt: str, name: str) -> bool:
    if not name.startswith("--"):
        return opt == name
    return opt == name or (len(opt) >= 4 and opt.startswith("--") and name.startswith(opt))


def scan(args, short_val: str = "", long_val: frozenset = frozenset(),
         short_opt: str = "") -> Args:
    """Split git subcommand args into options (with values) and positionals.

    short_val/long_val take a value (attached or the next word); short_opt
    letters take an optional attached value only.
    """
    args = list(args)
    out = Args()
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            out.dd = True
            out.after_dd = args[i:]
            break
        if a.startswith("--"):
            name, eq, value = a.partition("=")
            if eq:
                out.opts.append((name, value))
            elif name in long_val:
                out.opts.append((name, args[i] if i < len(args) else None))
                i += 1
            else:
                out.opts.append((name, None))
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:], start=2):
                if ch in short_val:
                    if a[j:]:
                        out.opts.append(("-" + ch, a[j:]))
                    else:
                        out.opts.append(("-" + ch, args[i] if i < len(args) else None))
                        i += 1
                    break
                if ch in short_opt:
                    out.opts.append(("-" + ch, a[j:] or None))
                    break
                out.opts.append(("-" + ch, None))
        else:
            out.pos.append(a)
    return out


def git_subcommand(argv) -> Tuple[Optional[str], List[str], Optional[Path], List[str]]:
    """(subcommand, its args, accumulated `-C` directory, `-c`/`--config-env` values)."""
    cdir: Optional[Path] = None
    cvals: List[str] = []
    i = 1
    while i < len(argv):
        a = argv[i]
        if a in _GLOBAL_WITH_VALUE:
            if i + 1 >= len(argv):
                return None, [], cdir, cvals
            value = argv[i + 1]
            if a == "-C":
                cdir = (cdir if cdir is not None else Path()) / value
            elif a in ("-c", "--config-env"):
                cvals.append(value)
            i += 2
            continue
        if a.startswith("--config-env="):
            cvals.append(a.split("=", 1)[1])
        elif not a.startswith("-"):
            return a, list(argv[i + 1:]), cdir, cvals
        i += 1
    return None, [], cdir, cvals
