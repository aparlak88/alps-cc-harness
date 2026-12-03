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
import dataclasses
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .gitargs import git_subcommand


@dataclass(frozen=True)
class Segment:
    argv: Tuple[str, ...]
    cwd: Path
    env: Dict[str, str] = field(default_factory=dict)
    # Operator that ends this segment ("&&", ";", "||", "|", "&", "\n", ")", "}", ...);
    # "" at the end of the text. Informational: not part of equality.
    connector: str = field(default="", compare=False)


@dataclass(frozen=True)
class ParseResult:
    segments: Tuple[Segment, ...]
    opaque: bool
    opaque_reason: str
    always_ask: bool
    # The reasons that set always_ask (a privilege escalation reports the command name).
    always_ask_reasons: Tuple[str, ...] = ()


# Newline is an operator character too, so it separates commands outside quotes.
# Every operator that is not a redirection ends the current segment.
_PUNCT = ";&|()<>\n"
# Longest first: a run of operator characters is split greedily.
_OPERATORS = ("&>>", ";;&", "<<<", "&&", "||", ";;", ";&", "|&", ">>", ">&", "<&", "&>",
              ">|", "<>", "<<", ";", "&", "|", "(", ")", "<", ">", "\n")
_REDIRECTS = frozenset({">", ">>", "<", ">&", "<&", "&>", "&>>", ">|", "<>", "<<", "<<<"})
_GROUP_WORDS = frozenset({"{", "}"})

_ASSIGNMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=(.*)$", re.DOTALL)
# Unquoted `{a,b}` / `{x..y}`; `${...}` is parameter expansion, not brace expansion.
# Applied after quoted spans and escapes are replaced by NUL, so only an unquoted
# `$` right before `{` exempts it.
_BRACE_EXPANSION = re.compile(r"(?<!\$)\{[^{}\s]*(?:,|\.\.)[^{}\s]*\}")
_QUOTED_SPANS = re.compile(r"""'[^']*'|"(?:[^"\\]|\\.)*"|\\.""", re.DOTALL)
_INTERPRETER = re.compile(r"^(?:python[0-9.]*|perl|ruby|node)$")

# Dropped in command position so the command that follows becomes the segment.
_KEYWORDS = frozenset({"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!"})
# Header words whose whole segment is not a command (`for x in a b`, `function f`).
_HEADER_KEYWORDS = frozenset({"for", "select", "function"})
_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
_SHELL_OPTS_WITH_ARG = frozenset({"-o", "+o", "-O", "+O", "--rcfile", "--init-file"})
_PRIVILEGE = frozenset({"sudo", "doas", "su"})
PRIVILEGE_COMMANDS = _PRIVILEGE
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


class _GlobWord(str):
    """A word with an unquoted glob pattern (`*`, `?`, `[...]`): bash expands it."""


def is_glob(word: str) -> bool:
    """True for a word in a parsed argv that bash may expand as a glob."""
    return isinstance(word, _GlobWord)


# Unquoted `*`, `?`, or a `[` closed by a later `]`; `[` alone is the test builtin.
_GLOB = re.compile(r"[*?]|\[[^\]]*\]")
_ARRAY_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\[[^\]]*\]\+?=")


class _State:
    def __init__(self) -> None:
        self.reasons: List[str] = []
        self.ask_reasons: List[str] = []
        self.always_ask = False
        self.segments: List[Segment] = []

    def flag(self, reason: str, always_ask: bool) -> None:
        if reason not in self.reasons:
            self.reasons.append(reason)
        self.always_ask = self.always_ask or always_ask
        if always_ask and reason not in self.ask_reasons:
            self.ask_reasons.append(reason)


def parse(command: str, cwd: Path) -> ParseResult:
    state = _State()
    _parse_into(state, command, Path(cwd), {}, depth=0)
    return ParseResult(
        segments=tuple(state.segments),
        opaque=bool(state.reasons),
        opaque_reason="; ".join(state.reasons),
        always_ask=state.always_ask,
        always_ask_reasons=tuple(state.ask_reasons),
    )


# ---- lexing ---------------------------------------------------------------------

def _prescan(text: str, state: _State) -> str:
    """Quote-aware pass: join line continuations, drop heredoc bodies, flag
    substitutions. Unclosed quotes are left for the tokenizer to report."""
    out: List[str] = []
    # heredocs awaiting a newline: (delimiter, strip_tabs, body_is_expanded)
    pending: List[Tuple[str, bool, bool]] = []
    quote: Optional[str] = None
    arith_depth = 0      # inside (( )): `<<` is a shift, not a heredoc
    in_test = False      # inside [[ ]]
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
        elif c == "$" and text[i + 1:i + 2] in ("'", '"'):
            state.flag("ANSI-C/locale quoting", True)
        elif text.startswith(("<(", ">("), i):
            state.flag("process substitution", False)
        elif text.startswith(("((", "))", "[[", "]]"), i):
            pair = text[i:i + 2]
            if pair == "((":
                arith_depth += 1
            elif pair == "))":
                arith_depth = max(0, arith_depth - 1)
            else:
                in_test = pair == "[["
            out.append(pair)
            i += 2
            continue
        elif text.startswith("<<<", i) or (text.startswith("<<", i) and (arith_depth or in_test)):
            op = "<<<" if text.startswith("<<<", i) else "<<"
            out.append(op)
            i += len(op)
            continue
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
            k = _word_end(text, j)
            delim = _unquote(text[j:k])
            if delim:
                quoted_delim = any(q in text[j:k] for q in "'\"\\")
                pending.append((delim, strip_tabs, not quoted_delim))
            else:
                state.flag("heredoc without a delimiter", True)
            out.append(text[i:k])
            j = k
            i = j
            continue
        elif c == "\n" and pending:
            out.append(c)
            i, terminated, continued = _skip_heredoc_bodies(text, i + 1, pending)
            if not terminated:
                state.flag("unterminated heredoc", True)
            if continued:
                state.flag("line continuation in heredoc body", True)
            pending = []
            continue
        out.append(c)
        i += 1
    if pending:
        state.flag("unterminated heredoc", True)
    return "".join(out)


def _word_end(text: str, j: int) -> int:
    """End index of the shell word starting at j (quotes and escapes included)."""
    n = len(text)
    while j < n and text[j] not in " \t\n" and text[j] not in _PUNCT:
        if text[j] in "'\"":
            close = text.find(text[j], j + 1)
            j = n if close < 0 else close + 1
        else:
            j += 2 if text[j] == "\\" else 1
    return min(j, n)


def _unquote(word: str) -> Optional[str]:
    """The word with quotes removed, as bash compares heredoc delimiters."""
    try:
        parts = shlex.split(word)
    except ValueError:
        return None
    return "".join(parts) if parts else None


def _skip_heredoc_bodies(text: str, pos: int,
                         pending: List[Tuple[str, bool, bool]]) -> Tuple[int, bool, bool]:
    """Skip the bodies; return (next index, every terminator found, continuation seen).

    In an unquoted-delimiter body bash joins `\<newline>`, which can build the
    terminator from two lines; such bodies are reported instead of re-joined.
    """
    continued = False
    for delim, strip_tabs, expanded in pending:
        found = False
        while pos < len(text) and not found:
            end = text.find("\n", pos)
            end = len(text) if end < 0 else end
            line = text[pos:end]
            pos = end + 1
            found = (line.lstrip("\t") if strip_tabs else line) == delim
            trailing = len(line) - len(line.rstrip("\\"))
            continued = continued or (expanded and not found and trailing % 2 == 1)
        if not found:
            return len(text), False, continued
    return min(pos, len(text)), True, continued


def _tokenize(text: str, state: _State) -> List[Tuple[str, bool]]:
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
        # _pushback_chars is private shlex state; tested on Python 3.10-3.13.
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
            bare = _QUOTED_SPANS.sub("\0", raw)
            if _BRACE_EXPANSION.search(bare):
                state.flag(f"brace expansion: {tok}", True)
            tokens.append((_GlobWord(tok) if _GLOB.search(bare) else tok, spaced))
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
        tokens = _tokenize(cleaned, state)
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
        before = len(state.segments)
        cwd = _flush(state, current, cwd, base_env, depth)
        if len(state.segments) > before:
            state.segments[-1] = dataclasses.replace(state.segments[-1], connector=str(tok))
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
    while words:
        if _ASSIGNMENT.match(words[0]):
            name, value = _ASSIGNMENT.match(words[0]).groups()
            env[name] = value
        elif _ARRAY_ASSIGNMENT.match(words[0]) and len(words) > 1:
            # bash rejects a subscript before a command but still runs the rest
            state.flag(f"array assignment before a command: {words[0]}", True)
        else:
            break
        words = words[1:]
    words = _strip_wrappers(state, words, env)
    if not words:
        state.segments.append(Segment((), cwd, env))
        return cwd
    if isinstance(words[0], _GlobWord) and not (len(words) == 1
                                                 and _ARRAY_ASSIGNMENT.match(words[0])):
        _flag_glob(state, words[0])
    if "$" in words[0]:
        state.flag(f"variable in command position: {words[0]}", True)
        state.segments.append(Segment(tuple(words), cwd, env))
        return cwd
    if words[0].startswith("-"):
        state.flag("unrecognized option in command position", True)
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
    elif name in ("git", "gh") and _glob_in_dispatch(argv):
        state.flag(f"glob in {name} subcommand or directory", True)
    elif name in _ALWAYS_ASK_COMMANDS:
        state.flag(_ALWAYS_ASK_COMMANDS[name], True)
    elif name == "find" and _FIND_EXEC.intersection(argv[1:]):
        state.flag("find -exec", True)
    elif name in ("pushd", "popd"):
        state.flag(name, False)
    elif _runs_code_string(argv):
        state.flag(f"{name} code string", False)
    state.segments.append(Segment(argv, cwd, env))
    if name == "cd":
        return _cd_target(state, argv[1:], cwd)
    return cwd


def _glob_in_dispatch(argv: Tuple[str, ...]) -> bool:
    """A glob in the words that pick what git/gh does or where (subcommand, git -C)."""
    if argv[0] == "git":
        sub, rest, _, _ = git_subcommand(argv)
        globals_ = argv[1:len(argv) - len(rest) - (1 if sub is not None else 0)]
        dirs = [v for o, v in zip(globals_, globals_[1:]) if o == "-C"]
        return is_glob(sub or "") or any(is_glob(d) for d in dirs)
    words: List[str] = []
    args = list(argv[1:])
    i = 0
    while i < len(args) and len(words) < 2:
        if args[i] in ("-R", "--repo"):
            i += 2
            continue
        if not args[i].startswith("-"):
            words.append(args[i])
        i += 1
    return any(is_glob(w) for w in words)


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
            words = rest[1:] if rest[:1] == ["--"] else rest
        elif name == "time":
            rest = rest[1:] if rest[:1] == ["-p"] else rest
            words = rest[1:] if rest[:1] == ["--"] else rest
        elif name == "exec":
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] == "-a" else rest[1:]
            words = rest
        elif name in _PRIVILEGE:
            state.flag(name, True)
            return words
        elif name in _OPAQUE_WRAPPERS:
            state.flag(f"unanalysed command runner: {name}", False)
            # Which word is the wrapped command is not modelled: any glob may be it.
            for w in rest:
                if isinstance(w, _GlobWord):
                    state.flag(f"glob after {name}: {w}", True)
            return words
        else:
            return words
    return words


def _flag_glob(state: _State, word: str) -> None:
    state.flag(f"glob in command name: {word}", True)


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


def _runs_code_string(argv: Tuple[str, ...]) -> bool:
    """`python -c`, `perl/ruby/node -e`, `script -c`: code the parser cannot see into.

    A code flag anywhere in the arguments counts (options taking values, like
    `-W ignore`, are not modelled; a script's own `-c` errs towards opaque).
    """
    if argv[0] == "script":
        return any(a == "-c" or a.startswith("--command") for a in argv[1:])
    if not _INTERPRETER.match(argv[0]):
        return False
    letters = "cepE" if argv[0] == "perl" else "cep"  # perl -E is -e with features on
    return any(a in ("--eval", "--print") or (a.startswith("-") and not a.startswith("--")
                                              and any(f in a for f in letters))
               for a in argv[1:])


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
    if len(args) > 1:
        state.flag("cd with extra arguments", True)  # bash refuses it and stays put
        return cwd
    target = args[0]
    if target == "-":
        state.flag("cd -", False)
        return cwd
    if "$" in target:
        state.flag(f"variable in cd target: {target}", True)
        return cwd
    if target.startswith("~") and target != "~" and not target.startswith("~/"):
        state.flag(f"cd to another user's home: {target}", True)
        return cwd
    resolved = (cwd / os.path.expanduser(target)).resolve()
    if resolved.exists() and not resolved.is_dir():
        state.flag(f"cd into a non-directory: {target}", True)  # bash fails and stays put
        return cwd
    return resolved
