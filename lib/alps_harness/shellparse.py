"""Lean shell segment parser for the Bash gate.

Splits an agent-issued shell command into simple-command segments (argv, cwd,
env) so the gate can find git/gh invocations. It never allows or denies
anything. Syntax it cannot analyse reliably is reported as opaque instead of
being silently mis-parsed; `always_ask` marks opacity that must lead to a
question whatever the text contains.

This is a carelessness catcher, not a security boundary. When `opaque` is set
the segments are best effort only.

Approximations (none hides a command): a quoted
`{`/`}` word still splits segments; a bare number before a redirection
operator is taken as its file descriptor only when glued to it (`2>`). Quoted
operator-only words (`';'`) are recognised from their raw source text.
"""
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class Segment:
    argv: Tuple[str, ...]
    cwd: Path
    env: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ParseResult:
    segments: Tuple[Segment, ...]
    opaque: bool
    opaque_reason: str
    always_ask: bool


# Newline is an operator character too, so it separates commands outside quotes.
# Every operator that is not a redirection ends the current segment.
_PUNCT = ";&|()<>\n"
# Longest first: a run of operator characters is split greedily.
_OPERATORS = ("&>>", ";;&", "<<<", "&&", "||", ";;", ";&", "|&", ">>", ">&", "<&", "&>",
              ">|", "<>", "<<", ";", "&", "|", "(", ")", "<", ">", "\n")
_REDIRECTS = frozenset({">", ">>", "<", ">&", "<&", "&>", "&>>", ">|", "<>", "<<", "<<<"})
_GROUP_WORDS = frozenset({"{", "}"})

_ASSIGNMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=(.*)$", re.DOTALL)
_HEREDOC_DELIM = re.compile(r"""'([^']*)'|"([^"]*)"|\\?([^\s;&|()<>'"]+)""")

# Dropped in command position so the command that follows becomes the segment.
_KEYWORDS = frozenset({"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!"})
# Header words whose whole segment is not a command (`for x in a b`, `function f`).
_HEADER_KEYWORDS = frozenset({"for", "select", "function"})
_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
_SHELL_OPTS_WITH_ARG = frozenset({"-o", "+o", "-O", "+O", "--rcfile", "--init-file"})
_PRIVILEGE = frozenset({"sudo", "doas", "su"})
# Commands that run another command or a string with an unanalysed grammar;
# the gate checks the text instead.
_OPAQUE_WRAPPERS = frozenset({"timeout", "nice", "ionice", "stdbuf", "watch", "flock",
                              "caffeinate", "unbuffer", "chronic", "coproc", "trap"})
_ALWAYS_ASK_COMMANDS = {"eval": "eval", "source": "source", ".": "source", "alias": "alias definition",
                      "xargs": "xargs", "case": "case statement"}
_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_ENV_FLAGS = frozenset({"-i", "-", "--ignore-environment", "-0", "--null"})
_MAX_SHELL_DEPTH = 1


class _Op(str):
    """An unquoted shell operator token (as opposed to a word)."""


class _State:
    def __init__(self) -> None:
        self.reasons: List[str] = []
        self.always_ask = False
        self.segments: List[Segment] = []

    def flag(self, reason: str, always_ask: bool) -> None:
        if reason not in self.reasons:
            self.reasons.append(reason)
        self.always_ask = self.always_ask or always_ask


def parse(command: str, cwd: Path) -> ParseResult:
    state = _State()
    _parse_into(state, command, Path(cwd), {}, depth=0)
    return ParseResult(
        segments=tuple(state.segments),
        opaque=bool(state.reasons),
        opaque_reason="; ".join(state.reasons),
        always_ask=state.always_ask,
    )


# ---- lexing ---------------------------------------------------------------------

def _prescan(text: str, state: _State) -> str:
    """Quote-aware pass: join line continuations, drop heredoc bodies, flag
    substitutions. Unclosed quotes are left for the tokenizer to report."""
    out: List[str] = []
    pending: List[Tuple[str, bool]] = []  # heredoc (delimiter, strip_tabs) awaiting a newline
    quote: Optional[str] = None
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if quote == "'":
            out.append(c)
            quote = None if c == "'" else quote
            i += 1
            continue
        if c == "\\":
            if text.startswith("\\\n", i):
                i += 2
                continue
            out.append(text[i:i + 2])
            i += 2
            continue
        if text.startswith("$((", i):
            state.flag("arithmetic expansion", False)
        elif text.startswith("$(", i) or c == "`":
            state.flag("command substitution", False)
        if quote == '"':
            out.append(c)
            quote = None if c == '"' else quote
            i += 1
            continue
        if c in "'\"":
            quote = c
        elif text.startswith(("<(", ">("), i):
            state.flag("process substitution", False)
        elif text.startswith("<<<", i):
            out.append("<<<")
            i += 3
            continue
        elif text.startswith("<<", i):
            state.flag("heredoc", False)
            j = i + 2
            strip_tabs = text.startswith("-", j)
            j += 1 if strip_tabs else 0
            while j < n and text[j] in " \t":
                j += 1
            m = _HEREDOC_DELIM.match(text, j)
            if m:
                delim = next(g for g in m.groups() if g is not None)
                pending.append((delim, strip_tabs))
                j = m.end()
            out.append(text[i:j])
            i = j
            continue
        elif c == "\n" and pending:
            out.append(c)
            i = _skip_heredoc_bodies(text, i + 1, pending)
            pending = []
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _skip_heredoc_bodies(text: str, pos: int, pending: List[Tuple[str, bool]]) -> int:
    for delim, strip_tabs in pending:
        while pos < len(text):
            end = text.find("\n", pos)
            end = len(text) if end < 0 else end
            line = text[pos:end]
            pos = end + 1
            if (line.lstrip("\t") if strip_tabs else line) == delim:
                break
    return min(pos, len(text))


def _tokenize(text: str) -> List[Tuple[str, bool]]:
    """(token, spaced_before) pairs; operators are `_Op`, words plain `str`.

    Raises ValueError on an unclosed quote or a trailing escape.
    """
    lex = shlex.shlex(text, posix=True, punctuation_chars=_PUNCT)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    tokens: List[Tuple[str, bool]] = []
    start = 0
    prev_raw = " "
    while True:
        tok = lex.get_token()
        if tok is None:
            break
        # Raw source span of this token; shlex may have read one char ahead.
        end = lex.instream.tell() - len(lex._pushback_chars)
        raw = text[start:end]
        start = end
        spaced = not raw or raw[0].isspace() or prev_raw[-1:].isspace()
        prev_raw = raw
        # A quoted or escaped `';'` is a word, not an operator.
        if tok and all(ch in _PUNCT for ch in tok) and not any(q in raw for q in "'\"\\"):
            ops = _split_operators(tok)
            tokens.append((ops[0], spaced))
            tokens.extend((op, False) for op in ops[1:])
        else:
            tokens.append((tok, spaced))
    return tokens


def _split_operators(run: str) -> List[_Op]:
    ops = []
    i = 0
    while i < len(run):
        op = next(o for o in _OPERATORS if run.startswith(o, i))
        ops.append(_Op(op))
        i += len(op)
    return ops


# ---- segments -------------------------------------------------------------------

def _parse_into(state: _State, text: str, cwd: Path, base_env: Dict[str, str], depth: int) -> None:
    cleaned = _prescan(text, state)
    try:
        tokens = _tokenize(cleaned)
    except ValueError as e:
        state.flag(f"unparseable shell syntax ({e})", True)
        return
    cwd_stack: List[Path] = []
    current: List[Tuple[str, bool]] = []
    for tok, spaced in tokens:
        if isinstance(tok, _Op) and tok in _REDIRECTS:
            current.append((tok, spaced))
            continue
        boundary = isinstance(tok, _Op) or tok in _GROUP_WORDS
        if not boundary:
            current.append((tok, spaced))
            continue
        cwd = _flush(state, current, cwd, base_env, depth)
        current = []
        if tok == "(":
            cwd_stack.append(cwd)  # a subshell's cd does not leak out
        elif tok == ")" and cwd_stack:
            cwd = cwd_stack.pop()
    _flush(state, current, cwd, base_env, depth)


def _strip_redirections(items: List[Tuple[str, bool]]) -> List[str]:
    words: List[str] = []
    skip_target = False
    for tok, spaced in items:
        if isinstance(tok, _Op):
            # `2>file`: a number glued to the operator is a file descriptor.
            if words and not spaced and words[-1].isdigit():
                words.pop()
            skip_target = True
            continue
        if skip_target:
            skip_target = False
            continue
        words.append(tok)
    return words


def _flush(state: _State, items: List[Tuple[str, bool]], cwd: Path,
           base_env: Dict[str, str], depth: int) -> Path:
    """Turn one simple command into segment(s); return the cwd for what follows."""
    words = _strip_redirections(items)
    if not words:
        return cwd
    while words and words[0] in _KEYWORDS:
        words = words[1:]
    if words and words[0] in _HEADER_KEYWORDS:
        words = []
    env = dict(base_env)
    while words and _ASSIGNMENT.match(words[0]):
        name, value = _ASSIGNMENT.match(words[0]).groups()
        env[name] = value
        words = words[1:]
    words = _strip_wrappers(state, words, env)
    if not words:
        state.segments.append(Segment((), cwd, env))
        return cwd
    if "$" in words[0]:
        state.flag(f"variable in command position: {words[0]}", True)
        state.segments.append(Segment(tuple(words), cwd, env))
        return cwd
    argv = (os.path.basename(words[0]),) + tuple(words[1:])
    name = argv[0]

    if name in _SHELLS:
        inner = _shell_command_string(argv)
        if inner is None:
            state.flag(f"{name} invoked without -c", True)
        elif depth >= _MAX_SHELL_DEPTH:
            state.flag(f"nested {name} -c", True)
        else:
            _parse_into(state, inner, cwd, env, depth + 1)
            return cwd
    elif name in _ALWAYS_ASK_COMMANDS:
        state.flag(_ALWAYS_ASK_COMMANDS[name], True)
    elif name == "find" and _FIND_EXEC.intersection(argv[1:]):
        state.flag("find -exec", True)
    elif name in ("pushd", "popd"):
        state.flag(name, False)
    state.segments.append(Segment(argv, cwd, env))
    if name == "cd":
        return _cd_target(state, argv[1:], cwd)
    return cwd


def _strip_wrappers(state: _State, words: List[str], env: Dict[str, str]) -> List[str]:
    """Drop prefix commands that run their arguments as a command."""
    while words:
        name = os.path.basename(words[0])
        rest = words[1:]
        if name == "env":
            words = _strip_env(state, rest, env)
            if words is None:
                return ["env"] + rest
        elif name == "command":
            while rest and rest[0].startswith("-") and rest[0] != "-":
                if "v" in rest[0] or "V" in rest[0]:
                    return words  # a lookup, nothing is executed
                rest = rest[1:]
            words = rest
        elif name in ("nohup", "builtin"):
            words = rest
        elif name == "time":
            words = rest[1:] if rest[:1] == ["-p"] else rest
        elif name == "exec":
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] == "-a" else rest[1:]
            words = rest
        elif name in _PRIVILEGE:
            state.flag(name, True)
            return words
        elif name in _OPAQUE_WRAPPERS:
            state.flag(f"unanalysed command runner: {name}", False)
            return words
        else:
            return words
    return words


def _strip_env(state: _State, args: List[str], env: Dict[str, str]) -> Optional[List[str]]:
    i = 0
    while i < len(args):
        a = args[i]
        if a in _ENV_FLAGS:
            i += 1
        elif a in ("-u", "--unset"):
            i += 2
        elif a.startswith(("-u", "--unset=")):
            i += 1
        elif a == "--":
            i += 1
            break
        elif a.startswith("-"):
            state.flag(f"env option {a}", True)
            return None
        elif _ASSIGNMENT.match(a):
            name, value = _ASSIGNMENT.match(a).groups()
            env[name] = value
            i += 1
        else:
            break
    while i < len(args) and _ASSIGNMENT.match(args[i]):
        name, value = _ASSIGNMENT.match(args[i]).groups()
        env[name] = value
        i += 1
    return args[i:]


def _shell_command_string(argv: Tuple[str, ...]) -> Optional[str]:
    """The text after `-c`, or None when the shell runs a script or stdin."""
    has_c = False
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--":
            i += 1
            break
        if a in _SHELL_OPTS_WITH_ARG:
            i += 2
            continue
        if a.startswith("--"):
            i += 1
            continue
        if a[:1] in ("-", "+") and len(a) > 1:
            has_c = has_c or (a[0] == "-" and "c" in a[1:])
            i += 1
            continue
        break
    if has_c and i < len(argv):
        return argv[i]
    return None


def _cd_target(state: _State, args: Tuple[str, ...], cwd: Path) -> Path:
    args = list(args)
    while args and args[0].startswith("-") and args[0] != "-":
        if args.pop(0) == "--":
            break
    if not args:
        return Path(os.environ.get("HOME") or os.path.expanduser("~")).resolve()
    target = args[0]
    if target == "-":
        state.flag("cd -", False)
        return cwd
    if "$" in target:
        state.flag(f"variable in cd target: {target}", True)
        return cwd
    return (cwd / os.path.expanduser(target)).resolve()
