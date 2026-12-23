"""The command language of the command hooks of plug-in definitions (config,
build, install, setup, wrapup, tests, version, run, pre-/post- steps and
the plug-in functions).

No shell is involved: the driver parses the body and runs it. External
commands are launched as subprocesses (argument list, the hook
environment); built-ins are Python functions.

A body is a text block, one step per line (``#`` comments, blank lines
ignored, a trailing ``\\`` continues a line). Blocks are given by
indentation::

    if <condition>:          the guard language (scbi.plugin.expr) with
        ...                  is-dir(p) is-file(p) is-link(p) empty(v)
    elif <condition>:        ok("<command line>") status
        ...
    else:
        ...
    for NAME in <words>:
        ...
    write FILE:              the indented text, expanded ($VAR), to FILE
        ...                  (append FILE: adds to it, write-raw FILE: and
                             append-raw FILE: do not expand)

Steps:

- a command line: words split as by the shell (quotes, backslash),
  expanded by Python (``$V``, ``${V}``, ``${V%p}``, ``${V%%p}``,
  ``${V#p}``, ``${V##p}``, ``${V:-d}``, ``$(builtin args)``), unquoted
  glob patterns expanded; a list variable gives several words, scalar
  values are not split, an unquoted word expanding to nothing is
  removed. Leading ``NAME=value`` words set the environment of the
  command. ``&&``, ``||``, pipes ``|`` and redirections (``>``, ``>>``,
  ``<``, ``2>``, ``2>>``, ``2>&1``, ``&>``) as in the shell;
- ``VAR = value...`` or ``VAR = <function> args...``: a variable of the
  hook (``export VAR = ...``: also in the environment of the commands);
  one word gives a scalar, several a list;
- built-in commands: ``cd``, ``echo``, ``return [N]``, ``exit [N]``,
  ``true``, ``false``, ``export NAME``, ``unset NAME``, ``copy``,
  ``format-line FORMAT FILE...``, ``source-refs [FORMAT] MODULE...`` and
  the plug-in functions.

A step ending with a non-zero status stops the body, whose status is the
status of that step (or of its last step): ``a`` then ``b`` on two lines is
``a && b``. ``cmd || true`` ignores a failure, ``if ok("cmd"):`` tests one.
"""

from __future__ import annotations

import errno
import glob as _glob
import os
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from scbi import state as state_file
from scbi.bashcompat import glob_in
from scbi.bashenv import quote
from scbi.errors import strerror
from scbi.hooks import builtins as _builtins
from scbi.hooks import sandbox
from scbi.hooks.context import HookContext
from scbi.hooks.expand import ExpandError, _split_if, expand
from scbi.plugin import catalog, expr
from scbi.plugin.model import BUILTINS
from scbi.vercmp import check_versions
from scbi.winexec import which, windows_command

#  Functions usable in an assignment (VAR = <function> args)
FUNCTIONS = (
    "get-build-type", "config-options", "last-modified-directory", "is-enabled", "get-version",
    "output", "output-words", "first-line", "status", "basename", "dirname", "command-path",
    "all-variants", "uppercase", "lowercase", "replace", "calc", "format", "if", "all-modules",
    "build-info",
    "hook-output", "function-output",
    #  in the module-final-step of an environment file
    "env-actions", "module-ref", "module-name", "target-dir",
)
#  Built-in commands
COMMANDS = ("cd", "echo", "return", "exit", "true", "false", ":", "export", "unset",
            "check-versions", "copy", "sync-tree", "edit-file", "make-dir", "link-dir", "move", "format-line",
            "source-refs", "delete", "delete-tree", "store-set-key", "apply-var", "log")


def _builtin(argv: list[str], functions) -> bool:
    """Whether the command ``argv`` is a built-in (or a plug-in function)."""
    return argv[0] in COMMANDS or argv[0] in functions

_inside = sandbox.inside
_real = sandbox.real
_is_link = sandbox.is_link
_remove_link = sandbox.remove_link


_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

#  Runs the external commands under another program (--check-deps:trace,
#  scbi.depcheck): (argv, executable) -> (argv, executable); None: as is
EXEC_WRAPPER: Callable[[list[str], str], tuple[list[str], str]] | None = None
#  NAME = value, NAME += value (appended), export NAME = value
_ASSIGN = re.compile(r"^(export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s+(\+?)=(?:\s+(.*)|\s*)$")
_ENV_WORD = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.DOTALL)
_HEADER = re.compile(r"^(if|elif)\s+(.+):$|^else\s*:$|^for\s+([A-Za-z_]\w*(?:\s+[A-Za-z_]\w*)*)\s+in\s+(.*):$|"
                     r"^(write|append|write-raw|append-raw)\s+(.+):$")
_GLOB = re.compile(r"[*?\[]")


class _Globbed(str):
    """A word given by the expansion of a glob pattern (``delete dir/*``
    skips the directories it matches, a directory written as such is an
    error)."""


def _heredoc_pieces(text: str) -> list[str]:
    """The text of a write block split as re.split(r"\\\\([$`\\\\])"): text
    to expand and escaped characters alternately; an escape inside
    ${...} is left to the expansion (${V/p/\\$X})."""
    pieces, buf, depth, i = [], [], 0, 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text) and text[i + 1] in "$`\\":
            if depth:
                buf.append(text[i : i + 2])
            else:
                pieces += ["".join(buf), text[i + 1]]
                buf = []
            i += 2
            continue
        if c == "$" and text[i + 1 : i + 2] == "{":
            depth += 1
            buf.append("${")
            i += 2
            continue
        if c == "}" and depth:
            depth -= 1
        buf.append(c)
        i += 1
    return pieces + ["".join(buf)]


def _xq(word: str) -> str:
    """A word as Bash xtrace shows it (quoted only when needed)."""
    return word if re.fullmatch(r"[\w@%+=:,./-]+", word) else quote(word)


class CmdSyntaxError(Exception):
    def __init__(self, line: int, message: str):
        super().__init__(f"line {line}: {message}")
        self.line = line
        self.message = message


# ----------------------------------------------------------------- AST


@dataclass(frozen=True)
class Word:
    #  (text, quote) with quote "" (unquoted, expanded, globbed), '"'
    #  (expanded) or "'" (literal)
    parts: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Redirect:
    op: str  # ">" ">>" "<" "2>" "2>>" "2>&1" "&>"
    target: Word | None


@dataclass(frozen=True)
class Simple:
    words: tuple[Word, ...]
    redirects: tuple[Redirect, ...]


@dataclass(frozen=True)
class Pipeline:
    commands: tuple[Simple, ...]


@dataclass(frozen=True)
class AndOr:
    line: int
    first: Pipeline
    rest: tuple[tuple[str, Pipeline], ...]  # ("&&" | "||", pipeline)


@dataclass(frozen=True)
class Assign:
    line: int
    name: str
    export: bool
    words: tuple[Word, ...]
    text: str  # right-hand side as written (for "output <command line>")
    append: bool = False  # NAME += value


@dataclass(frozen=True)
class If:
    line: int
    branches: tuple[tuple[str, tuple], ...]  # (condition, body)
    orelse: tuple | None


@dataclass(frozen=True)
class For:
    line: int
    name: str  # the names separated with blanks (for A B C in ...)
    words: tuple[Word, ...]
    body: tuple

    @property
    def names(self) -> list[str]:
        return self.name.split()


@dataclass(frozen=True)
class Write:
    line: int
    path: Word
    text: str
    append: bool
    raw: bool


# ------------------------------------------------------------- tokenizer

_OPERATORS = ("2>&1", "2>>", "&>", "&&", "||", ">>", "2>", ">", "<", "|")


def tokenize(text: str, line: int = 0) -> list:
    """Words (Word) and operators (str) of a command line."""
    tokens: list = []
    parts: list[tuple[str, str]] = []
    cur: list[str] = []
    in_word = False
    i, n = 0, len(text)

    def flush_part(quote: str = "") -> None:
        if cur:
            parts.append(("".join(cur), quote))
            cur.clear()

    def end_word() -> None:
        nonlocal in_word
        flush_part()
        if in_word:
            tokens.append(Word(tuple(parts)))
        parts.clear()
        in_word = False

    while i < n:
        c = text[i]
        if c in " \t":
            end_word()
            i += 1
            continue
        op = next((o for o in _OPERATORS if text.startswith(o, i)), None)
        #  "2>" is an operator only at the start of a word
        if op and (not op.startswith("2") or not in_word):
            end_word()
            tokens.append(op)
            i += len(op)
            continue
        if c == "#" and not in_word:
            break
        in_word = True
        if c == "\\" and i + 1 < n:
            flush_part()
            parts.append((text[i + 1], "'"))
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                raise CmdSyntaxError(line, f"unterminated quote in {text!r}")
            flush_part()
            parts.append((text[i + 1:j], "'"))
            i = j + 1
        elif c == '"':
            flush_part()
            j, buf = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n and text[j + 1] in '"\\$`':
                    #  escaped: a literal part (not expanded)
                    if buf:
                        parts.append(("".join(buf), '"'))
                        buf = []
                    parts.append((text[j + 1], "'"))
                    j += 2
                    continue
                if text.startswith("$(", j):
                    depth, k = 0, j + 1
                    while k < n:
                        depth += text[k] == "("
                        depth -= text[k] == ")"
                        if depth == 0:
                            break
                        k += 1
                    buf.append(text[j:k + 1])
                    j = k + 1
                    continue
                buf.append(text[j])
                j += 1
            if j >= n:
                raise CmdSyntaxError(line, f"unterminated quote in {text!r}")
            #  an empty "" still makes a (quoted) word
            if buf or not parts or parts[-1][1] != "'":
                parts.append(("".join(buf), '"'))
            i = j + 1
        elif text.startswith("$(", i):
            depth, k = 0, i + 1
            while k < n:
                depth += text[k] == "("
                depth -= text[k] == ")"
                if depth == 0:
                    break
                k += 1
            if k >= n:
                raise CmdSyntaxError(line, f"unterminated $( in {text!r}")
            cur.append(text[i:k + 1])
            i = k + 1
        elif text.startswith("${", i):
            k = text.find("}", i)
            if k < 0:
                raise CmdSyntaxError(line, f"unterminated ${{ in {text!r}")
            cur.append(text[i:k + 1])
            i = k + 1
        else:
            cur.append(c)
            i += 1
    end_word()
    return tokens


def _command_line(text: str, line: int) -> AndOr:
    tokens = tokenize(text, line)
    if not tokens:
        raise CmdSyntaxError(line, "empty command")
    pipelines: list[tuple[str, Pipeline]] = []
    commands: list[Simple] = []
    words: list[Word] = []
    redirects: list[Redirect] = []
    connector = ""
    i = 0

    def end_simple() -> None:
        if not words and not redirects:
            raise CmdSyntaxError(line, f"missing command in {text!r}")
        commands.append(Simple(tuple(words), tuple(redirects)))
        words.clear()
        redirects.clear()

    def end_pipeline(next_connector: str) -> None:
        nonlocal connector
        end_simple()
        pipelines.append((connector, Pipeline(tuple(commands))))
        commands.clear()
        connector = next_connector

    while i < len(tokens):
        t = tokens[i]
        if isinstance(t, Word):
            words.append(t)
        elif t in ("&&", "||"):
            end_pipeline(t)
        elif t == "|":
            end_simple()
        elif t == "2>&1":
            redirects.append(Redirect(t, None))
        else:
            if i + 1 >= len(tokens) or not isinstance(tokens[i + 1], Word):
                raise CmdSyntaxError(line, f"missing file after {t} in {text!r}")
            redirects.append(Redirect(t, tokens[i + 1]))
            i += 1
        i += 1
    end_pipeline("")
    (_, first), *rest = pipelines
    return AndOr(line, first, tuple(rest))


# --------------------------------------------------------------- parser


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _logical_lines(text: str, first_line: int) -> list[tuple[int, int, str]]:
    """(line number, indent, text) of the non-blank lines, continuations
    joined, comments kept for write blocks (stripped later)."""
    result = []
    raw = text.split("\n")
    i = 0
    while i < len(raw):
        line = raw[i]
        number = first_line + i
        if "\t" in line[: _indent(line) + 1] and line.strip():
            raise CmdSyntaxError(number, "tabs are not allowed for indentation")
        while line.endswith("\\") and i + 1 < len(raw):
            i += 1
            line = line[:-1] + " " + raw[i].strip()
        result.append((number, _indent(line), line))
        i += 1
    return result


def parse(text: str, first_line: int = 1) -> tuple:
    """The steps of a body (``first_line``: line of its first line, for
    the messages)."""
    lines = _logical_lines(text, first_line)
    body, pos = _block(lines, 0, 0)
    while pos < len(lines) and not lines[pos][2].strip():
        pos += 1
    if pos < len(lines):
        raise CmdSyntaxError(lines[pos][0], "unexpected indentation")
    return body


def _is_blank(text: str) -> bool:
    s = text.strip()
    return not s or s.startswith("#")


def _block(lines, pos: int, indent: int) -> tuple[tuple, int]:
    steps: list = []
    while pos < len(lines):
        number, ind, text = lines[pos]
        if _is_blank(text):
            pos += 1
            continue
        if ind < indent:
            break
        if ind > indent:
            raise CmdSyntaxError(number, "unexpected indentation")
        s = text.strip()
        m = _HEADER.match(s)
        if m and (m.group(1) == "elif" or s.startswith("else")):
            raise CmdSyntaxError(number, f"'{s.split()[0].rstrip(':')}' without 'if'")
        if m and m.group(5):
            #  write FILE: + indented text
            kind = m.group(5)
            pos += 1
            block: list[tuple[int, str]] = []
            while pos < len(lines) and (not lines[pos][2].strip() or lines[pos][1] > indent):
                block.append((lines[pos][1], lines[pos][2]))
                pos += 1
            while block and not block[-1][1].strip():
                block.pop()
            margin = min((b[0] for b in block if b[1].strip()), default=0)
            content = "".join(b[1][margin:] + "\n" for b in block)
            words = tokenize(m.group(6), number)
            if len(words) != 1 or not isinstance(words[0], Word):
                raise CmdSyntaxError(number, f"{kind}: a single file name is expected")
            steps.append(Write(number, words[0], content, kind.startswith("append"), kind.endswith("raw")))
            continue
        if m and (m.group(1) == "if" or m.group(3)):
            body, pos = _sub_block(lines, pos + 1, indent, number)
            if m.group(3):
                steps.append(For(number, m.group(3), tuple(w for w in tokenize(m.group(4), number)
                                                          if isinstance(w, Word)), body))
                continue
            _check_condition(m.group(2), number)
            branches = [(m.group(2).strip(), body)]
            orelse = None
            while pos < len(lines):
                n2, i2, t2 = lines[pos]
                if _is_blank(t2):
                    pos += 1
                    continue
                m2 = _HEADER.match(t2.strip())
                if i2 != indent or not m2 or not (m2.group(1) == "elif" or t2.strip().startswith("else")):
                    break
                sub, pos = _sub_block(lines, pos + 1, indent, n2)
                if m2.group(1) == "elif":
                    _check_condition(m2.group(2), n2)
                    branches.append((m2.group(2).strip(), sub))
                else:
                    orelse = sub
                    break
            steps.append(If(number, tuple(branches), orelse))
            continue
        a = _ASSIGN.match(s)
        if a:
            rhs = a.group(4) or ""
            words = tuple(w for w in tokenize(rhs, number) if isinstance(w, Word))
            if any(not isinstance(t, Word) for t in tokenize(rhs, number)) and \
                    not (words and _word_text(words[0]) in ("output", "output-words")):
                raise CmdSyntaxError(number, f"operators are only allowed after 'output' in {s!r}")
            if words and _word_text(words[0]) == "if":
                from scbi.hooks.expand import check

                try:
                    check(f"$({rhs.strip()})")
                except ExpandError as e:
                    raise CmdSyntaxError(number, str(e)) from None
            steps.append(Assign(number, a.group(2), bool(a.group(1)), words, rhs, bool(a.group(3))))
            pos += 1
            continue
        first = s.split()[0].rstrip(":")
        if first in ("if", "elif", "else", "for", "while", "case", "until"):
            if not s.endswith(":"):
                raise CmdSyntaxError(number, f"missing ':' at the end of {s!r}")
            raise CmdSyntaxError(number, f"invalid block header {s!r}")
        steps.append(_command_line(s, number))
        pos += 1
    return tuple(steps), pos


def _sub_block(lines, pos: int, indent: int, header_line: int) -> tuple[tuple, int]:
    while pos < len(lines) and _is_blank(lines[pos][2]):
        pos += 1
    if pos >= len(lines) or lines[pos][1] <= indent:
        raise CmdSyntaxError(header_line, "an indented block is expected")
    return _block(lines, pos, lines[pos][1])


def _check_condition(cond: str, line: int) -> None:
    try:
        expr.parse(cond)
    except expr.ExprError as e:
        raise CmdSyntaxError(line, str(e)) from None


def _word_text(word: Word) -> str:
    return "".join(t for t, _ in word.parts)


# ----------------------------------------------------------- execution


class _Return(Exception):
    def __init__(self, status: int):
        self.status = status


class _Stop(Exception):
    """A step ended with a non-zero status: the body being run stops."""

    def __init__(self, status: int, line: int):
        self.status = status
        self.line = line


class _Fatal(Exception):
    """A refusal of a safe built-in (copy, delete, delete-tree outside the
    sandbox...): an error of the plug-in, the whole hook stops (not only
    the plug-in function or the $(...) being run)."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class State:
    """The state of a hook call."""

    vars: dict[str, str | list[str]]
    env: dict[str, str]
    cwd: str
    out: Callable[[str], object]  # standard output (text)
    err: Callable[[str], object]  # standard error (text)
    status: int = 0


def _unshare(path: str, keep: bool) -> None:
    """Before writing to ``path``: a file with several hard links (the
    source tree of a build is hard-linked to the sources of the modules,
    rsync --link-dest) becomes a file of its own, so the other links (a
    checkout) are not changed; ``keep``: its content kept (append)."""
    try:
        st = os.lstat(path)
    except OSError:
        return
    if not stat.S_ISREG(st.st_mode) or st.st_nlink < 2:
        return
    if keep:
        tmp = f"{path}.scbi-unshare"
        shutil.copy2(path, tmp)
        os.replace(tmp, path)
    else:
        os.unlink(path)
        #  the new file with the permissions of the old one
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, stat.S_IMODE(st.st_mode)))


def _open_write(path: str, mode: str):
    """``open`` for writing (w, a, wb, ab) a file not shared by hard links."""
    _unshare(path, keep=mode.startswith("a"))
    if "b" in mode:
        return open(path, mode)
    #  text: \n line ends on Windows too
    return open(path, mode, encoding="utf-8", newline="\n")


def _copy_file(src: str, dst: str) -> None:
    """A file or symbolic link (kept as a link), replacing ``dst``."""
    if os.path.lexists(dst) and (os.path.islink(dst) or not os.path.isdir(dst)):
        os.unlink(dst)
    shutil.copy(src, dst, follow_symlinks=False)


def _copy_tree(src: str, dst: str) -> None:
    """A directory, recursively, merged into ``dst`` if it exists."""
    if os.path.lexists(dst) and (os.path.islink(dst) or not os.path.isdir(dst)):
        os.unlink(dst)
    os.makedirs(dst, exist_ok=True)
    shutil.copymode(src, dst)
    for entry in os.scandir(src):
        target = os.path.join(dst, entry.name)
        if entry.is_dir(follow_symlinks=False):
            _copy_tree(entry.path, target)
        else:
            _copy_file(entry.path, target)


@dataclass
class Runner:
    """Runs bodies; ``where`` names them in the messages (the plug-in
    file and the hook)."""

    ctx: HookContext  # module, variant, plan, env... of the hook
    where: str
    #  the module's config-options (VAR = config-options)
    config_options: Callable[[], list[str]] = list
    #  plug-in functions: name -> (params, body)
    functions: dict[str, tuple[tuple[str, ...], tuple]] = field(default_factory=dict)
    #  the modules of the build of the module (all-modules): name -> status
    #  (depends-kind, is-meta, is-aggregate, is-aggregated)
    all_modules: Callable[[], dict[str, dict[str, str]]] = dict
    modules_status: dict[str, dict[str, str]] = field(default_factory=dict)
    #  hook-output MODULE HOOK: the function of the hook of another module
    #  ("" if none) and the functions once modules are loaded
    hook_function: Callable[[str, str], str] = lambda module, hook: ""
    #  hook-output MODULE HOOK of a value hook: its values (None: not a
    #  value hook)
    hook_values: Callable[[str, str, list[str]], list[str] | None] = lambda module, hook, args: None
    refresh_functions: Callable[[], dict] | None = None
    #  function-output MODULE FUNCTION: the functions of the plug-in of
    #  another module (the ones it inherits by name included): name ->
    #  (params, body)
    module_functions: Callable[[str], dict[str, tuple[tuple[str, ...], tuple]]] = lambda module: {}
    #  the records of the build of a module ("": the one of the hook), None
    #  when it is not built (build-info, source-refs)
    record: Callable[[str], state_file.BuildState | None] = lambda module: None
    #  functions given by the caller (module-final-step of an environment
    #  file: env-actions, module-ref...): name -> callable(args)
    extra: dict[str, Callable[[list[str]], str | list[str]]] = field(default_factory=dict)
    #  apply-var ACTION NAME VALUE (define-var of an environment file)
    apply_var: Callable[[str, str, str], None] | None = None
    #  log LEVEL MESSAGE: a message of the driver (time-stamp, indented by
    #  2 x LEVEL spaces, console, report and step logs); None (no driver:
    #  scbi replay): the indented message to the output
    log: Callable[[int, str], object] | None = None
    #  called with a "_TRACE: ..." line for each command and assignment (as
    #  Bash xtrace does)
    trace: Callable[[str], object] | None = None
    #  a refusal of copy/delete/delete-tree (the message, already written
    #  to the errors of the hook): reported to the user, the hook stops
    fatal: Callable[[str], object] | None = None
    #  line of the step being run (messages of $(function ...) in words)
    line: int = field(default=0, init=False)
    #  nesting of run (plug-in functions, $(...), ok(...)): a refusal stops
    #  the outermost one
    _depth: int = field(default=0, init=False)
    #  line of the step which stopped the outermost body (a failing step),
    #  None when it was not stopped
    stop_line: int | None = field(default=None, init=False)

    # ------------------------------------------------------------ entry

    def run(self, body: tuple, state: State) -> int:
        self._depth += 1
        if self._depth == 1:
            self.stop_line = None
        try:
            self.block(body, state)
        except _Return as r:
            state.status = r.status
        except _Stop as s:
            state.status = s.status
            if self._depth == 1:
                self.stop_line = s.line
        except _Fatal as f:
            if self._depth > 1:
                raise
            if self.fatal is not None:
                self.fatal(f.message)
            state.status = f.status
        finally:
            self._depth -= 1
        return state.status

    def block(self, body: tuple, state: State) -> None:
        for step in body:
            self.step(step, state)
            if state.status != 0:
                raise _Stop(state.status, getattr(step, "line", self.line))

    def step(self, step, state: State) -> None:
        saved, self.line = self.line, getattr(step, "line", self.line)
        try:
            self._step(step, state)
        except ExpandError as e:
            self.error(state, self.line, str(e))
            state.status = 1
        finally:
            self.line = saved

    def _step(self, step, state: State) -> None:
        if isinstance(step, AndOr):
            status = self.pipeline(step.first, state, step.line)
            for op, p in step.rest:
                if (op == "&&") == (status == 0):
                    status = self.pipeline(p, state, step.line)
            state.status = status
        elif isinstance(step, Assign):
            self.assign(step, state)
        elif isinstance(step, If):
            for cond, body in step.branches:
                if self.condition(cond, state, step.line):
                    self.block(body, state)
                    return
            if step.orelse is not None:
                self.block(step.orelse, state)
            else:
                state.status = 0
        elif isinstance(step, For):
            values = self.expand_words(step.words, state)
            state.status = 0
            #  for A B C in ...: the words taken 3 by 3 (missing ones empty)
            names = step.names
            for k in range(0, len(values), len(names)):
                group = values[k : k + len(names)]
                for name, v in zip(names, group + [""] * (len(names) - len(group))):
                    state.vars[name] = v
                self.block(step.body, state)
        elif isinstance(step, Write):
            path = self._path(self.expand_words((step.path,), state, glob=False)[0], state)
            text = step.text if step.raw else self.expand_text(step.text, state, step.line)
            try:
                with _open_write(path, "a" if step.append else "w") as f:
                    f.write(text)
                state.status = 0
            except OSError as e:
                self.error(state, step.line, f"{path}: {strerror(e)}")
                state.status = 1

    # -------------------------------------------------------- expansion

    def hook_ctx(self, state: State) -> HookContext:
        import copy

        ctx = copy.copy(self.ctx)
        #  PWD: the current directory of the hook (as cd sets it in Bash)
        ctx.locals = {"PWD": state.cwd,
                      **{k: (" ".join(v) if isinstance(v, list) else v) for k, v in state.vars.items()}}
        ctx.cwd = type(self.ctx.cwd)(state.cwd)
        return ctx

    def expand_text(self, text: str, state: State, line: int) -> str:
        """Expansion of a write block, like a here-document: \\$ \\` and
        \\\\ give the character."""
        try:
            ctx = self.hook_ctx(state)
            pieces = _heredoc_pieces(text)
            return "".join(expand(piece, ctx) if k % 2 == 0 else piece for k, piece in enumerate(pieces))
        except ExpandError as e:
            self.error(state, line, str(e))
            return ""

    def expand_words(self, words, state: State, glob: bool = True, mark: bool = False) -> list[str]:
        """The words expanded; ``mark``: the matches of a glob pattern as
        _Globbed (the arguments of a command, for delete)."""
        out: list[str] = []
        ctx = self.hook_ctx(state)
        for w in words:
            #  "$LIST" / "${LIST}" unquoted: the elements
            if len(w.parts) == 1 and w.parts[0][1] == "":
                m = re.fullmatch(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})", w.parts[0][0])
                if m:
                    value = state.vars.get(m.group(1) or m.group(2))
                    if isinstance(value, list):
                        out += value
                        continue
            #  unquoted $(function ...) alone: a list gives several words
            if len(w.parts) == 1 and w.parts[0][1] == "":
                calls = self._calls(w.parts[0][0])
                if len(calls) == 1 and calls[0][:2] == (0, len(w.parts[0][0])):
                    value = self.call(calls[0][2], state)
                    if isinstance(value, list):
                        out += value
                    elif value:
                        out.append(value)
                    continue
            text, pattern, globbing, quoted = [], [], False, False
            for part, qchar in w.parts:
                v = part if qchar == "'" else self.expand_part(part, state, ctx)
                text.append(v)
                if qchar:
                    quoted = True
                    pattern.append(_glob.escape(v))
                else:
                    pattern.append(v)
                    globbing = globbing or bool(_GLOB.search(v))
            value = "".join(text)
            if not value and not quoted:
                continue
            if glob and globbing:
                matches = sorted(glob_in("".join(pattern), state.cwd))
                out += [_Globbed(m) for m in matches] if mark else matches
                out += [] if matches else [value]
            else:
                out.append(value)
        return out

    @staticmethod
    def _calls(text: str) -> list[tuple[int, int, str]]:
        """(start, end, inner text) of the $(<function> ...) of ``text``
        whose function is an assignment function (the others are expanded
        by scbi.hooks.expand)."""
        calls, i = [], 0
        while (i := text.find("$(", i)) >= 0:
            depth, j = 0, i + 1
            while j < len(text):
                if text[j] == "(":
                    depth += 1
                elif text[j] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j >= len(text):
                break
            inner = text[i + 2 : j]
            name = inner.split(None, 1)[:1]
            if name and name[0] in FUNCTIONS:
                calls.append((i, j + 1, inner))
            i = j + 1
        return calls

    def call(self, inner: str, state: State):
        """The value of ``$(<function> args...)`` in a command word, as
        ``VAR = <function> args...``."""
        try:
            words = tuple(w for w in tokenize(inner, self.line) if isinstance(w, Word))
        except CmdSyntaxError as e:
            self.error(state, self.line, str(e))
            return ""
        return self.function(words[0].parts[0][0], Assign(self.line, "", False, words, inner), state)

    def expand_part(self, part: str, state: State, ctx: HookContext) -> str:
        """Expansion of a part of a word; the $(<function> ...) calls give
        their value (a list joined with spaces)."""
        out, last = [], 0
        for start, end, inner in self._calls(part):
            out.append(expand(part[last:start], ctx))
            value = self.call(inner, state)
            out.append(" ".join(value) if isinstance(value, list) else value or "")
            last = end
        out.append(expand(part[last:], ctx))
        return "".join(out)

    # ------------------------------------------------------- conditions

    def condition(self, cond: str, state: State, line: int) -> bool:
        from scbi.hooks.evaluate import GuardContext

        runner = self

        class _Ctx(GuardContext):
            def variable(self, name):
                if name == "status":
                    return str(state.status)
                return super().variable(name)

            def function(self, name, arg):
                path = runner._path(arg, state)
                if name == "is-dir":
                    return os.path.isdir(path)
                if name == "is-file":
                    #  Windows: prog for prog.exe (gcc -o prog), as test -f
                    #  of MSYS2
                    return os.path.isfile(path) or (sys.platform == "win32" and os.path.isfile(path + ".exe"))
                if name == "is-link":
                    return os.path.islink(path)
                if name == "exists":
                    return os.path.lexists(path) or (sys.platform == "win32" and os.path.isfile(path + ".exe"))
                if name == "empty":
                    return arg == ""
                if name in ("depends-kind", "is-meta", "is-aggregate", "is-aggregated"):
                    status = runner.modules_status.get(arg)
                    if status is None:
                        raise expr.ExprError(f"{name}({arg}): not a module of all-modules")
                    return status[name] if name == "depends-kind" else status[name] == "true"
                if name == "ok":
                    saved = state.status
                    body = parse(arg, line)
                    sink = State(state.vars, state.env, state.cwd, lambda t: None, state.err)
                    status = runner.run(body, sink)
                    state.status = saved
                    return status == 0
                return super().function(name, arg)

        try:
            return expr.evaluate(cond, _Ctx(self.hook_ctx(state)))
        except _Fatal:
            raise
        except (expr.ExprError, ExpandError, Exception) as e:  # noqa: BLE001
            self.error(state, line, f"condition {cond!r}: {e}")
            return False

    # ------------------------------------------------------- assignment

    def assign(self, step: Assign, state: State) -> None:
        name = step.words and _word_text(step.words[0])
        quoted = step.words and any(q for _, q in step.words[0].parts)
        if (name in FUNCTIONS or name in BUILTINS) and not quoted:
            value = self.function(name, step, state)
        else:
            values = self.expand_words(step.words, state)
            value = values[0] if len(values) == 1 else ("" if not values else values)
        if value is None:
            return
        if step.append:
            #  NAME += value: the words added to the current value
            cur = state.vars.get(step.name)
            old = cur if isinstance(cur, list) else ([cur] if cur else [])
            new = value if isinstance(value, list) else ([value] if value != "" else [])
            both = old + new
            value = both[0] if len(both) == 1 else ("" if not both else both)
        if self.trace is not None:
            shown = " ".join(_xq(v) for v in value) if isinstance(value, list) else _xq(value)
            self.trace(f"_TRACE: {step.name}={shown}")
        state.vars[step.name] = value
        if step.export:
            state.env[step.name] = " ".join(value) if isinstance(value, list) else value
        state.status = 0 if name != "output" else state.status

    def function(self, name: str, step: Assign, state: State):
        if name in ("output", "output-words"):
            rest = step.text.strip()[len(name):].strip()
            chunks: list[str] = []
            sink = State(state.vars, state.env, state.cwd, chunks.append, state.err)
            status = self.run(parse(rest, step.line), sink)
            state.status = status
            text = "".join(chunks).rstrip("\n")
            #  output-words: the words of the output (unquoted $(...))
            return text.split() if name == "output-words" else text
        if name == "if":
            #  if <condition> then A [else B]: the conditions of the command
            #  hooks; the words of A or B as the words of a command
            text = step.text.strip()
            try:
                cond, then, other = _split_if(text, text)
                chosen = then if self.condition(cond, state, step.line) else other
                values = self.expand_words(
                    tuple(w for w in tokenize(chosen, step.line) if isinstance(w, Word)), state)
            except (ExpandError, CmdSyntaxError) as e:
                self.error(state, step.line, str(e))
                return ""
            return values[0] if len(values) == 1 else values
        #  the arguments of calc are not globbed: * is an operator
        args = self.expand_words(step.words[1:], state, glob=name not in _builtins.NO_GLOB)
        ctx = self.hook_ctx(state)
        if name in self.extra:
            return self.extra[name](args)
        if name in ("env-actions", "module-ref", "module-name", "target-dir"):
            self.error(state, step.line, f"{name}: only in the module-final-step of an environment file")
            return ""
        if name == "get-build-type":
            return _builtins.get_build_type(ctx, *(args + ["", ""])[:2])
        if name == "config-options":
            return list(self.config_options())
        if name == "last-modified-directory":
            return _builtins.last_modified_directory(ctx, " ".join(args))
        if name == "is-enabled":
            return _builtins.is_enabled(ctx, *(args + ["", "", ""])[:3])[1]
        if name == "get-version":
            return _builtins.get_module_version(ctx, args[0]) if args else _builtins.get_version(ctx)
        if name == "first-line":
            return " ".join(args).split("\n", 1)[0]
        if name == "status":
            return str(state.status)
        if name == "basename":
            return os.path.basename(args[0].rstrip("/")) if args else ""
        if name == "dirname":
            return os.path.dirname(args[0].rstrip("/")) or "." if args else "."
        if name == "command-path":
            return which(args[0], state.env.get("PATH")) or "" if args else ""
        if name == "uppercase":
            return " ".join(args).upper()
        if name == "lowercase":
            return " ".join(args).lower()
        if name == "replace":
            try:
                return _builtins.replace(ctx, *args)
            except _builtins.BuiltinError as e:
                self.error(state, step.line, str(e))
                return ""
        if name in ("calc", "format"):
            #  an error stops the hook (a wrong number is not let through)
            try:
                return _builtins.call(ctx, name, args)
            except _builtins.BuiltinError as e:
                self.error(state, step.line, str(e))
                raise _Fatal(1, f"{self.where}: line {step.line}: {e}") from None
        if name == "build-info":
            if not 1 <= len(args) <= 2 or args[0] not in state_file.FIELDS:
                message = f"build-info: a field ({', '.join(state_file.FIELDS)}) and a module expected"
                self.error(state, step.line, message)
                raise _Fatal(1, f"{self.where}: line {step.line}: {message}")
            return state_file.info(self.record("".join(args[1:])), args[0])
        if name == "all-modules":
            self.modules_status = dict(self.all_modules())
            return list(self.modules_status)
        if name == "hook-output":
            return self.hook_output(args, state, step.line)
        if name == "function-output":
            return self.function_output(args, state, step.line)
        if name == "all-variants":
            #  the variants of a variant string (a.b -> [a, b]), none for default
            v = " ".join(args)
            return [] if v == "default" else v.replace(".", " ").split()
        if name in BUILTINS:
            #  the other functions of the values (get-os-lib, store-key...)
            try:
                return expand(f"$({step.text.strip()})", ctx)
            except (ExpandError, _builtins.BuiltinError) as e:
                self.error(state, step.line, str(e))
                return ""
        return None

    def hook_output(self, args: list[str], state: State, line: int) -> str | list[str]:
        """``hook-output MODULE HOOK ARGS...``: the output of the hook of
        another module (empty when it has none), the list of the values of
        a value hook."""
        if len(args) < 2:
            self.error(state, line, "hook-output: module and hook expected")
            return ""
        if not catalog.is_hook(args[1]):
            self.error(state, line, f"hook-output: {args[1]} is not a hook (a function: function-output)")
            return ""
        values = self.hook_values(args[0], args[1], args[2:])
        if values is not None:
            return values
        fct = self.hook_function(args[0], args[1])
        if not fct:
            return ""
        if fct not in self.functions and self.refresh_functions is not None:
            self.functions = self.refresh_functions()
        if fct not in self.functions:
            return ""
        return self._output(self.functions[fct], args[2:], state)

    def function_output(self, args: list[str], state: State, line: int) -> str:
        """``function-output MODULE FUNCTION ARGS...``: the output of a
        function of the plug-in of another module (or of a plug-in it
        inherits it from), empty when it has none; the functions it calls
        are the ones of this plug-in."""
        if len(args) < 2:
            self.error(state, line, "function-output: module and function expected")
            return ""
        table = self.module_functions(args[0])
        if args[1] not in table:
            return ""
        saved, self.functions = self.functions, table
        try:
            return self._output(table[args[1]], args[2:], state)
        finally:
            self.functions = saved

    def _output(self, function: tuple[tuple[str, ...], tuple], args: list[str], state: State) -> str:
        """The output of ``function`` (params, body), its parameters set to
        ``args`` (restored after), trailing newlines removed."""
        params, body = function
        chunks: list[str] = []
        saved = {p: state.vars.get(p) for p in params}
        for p, v in zip(params, args + [""] * len(params)):
            state.vars[p] = v
        sink = State(state.vars, state.env, state.cwd, chunks.append, state.err, state.status)
        try:
            self.run(body, sink)
        finally:
            for p, v in saved.items():
                if v is None:
                    state.vars.pop(p, None)
                else:
                    state.vars[p] = v
        return "".join(chunks).rstrip("\n")

    # --------------------------------------------------------- commands

    def _path(self, path: str, state: State) -> str:
        #  Windows: an MSYS2 path (/tmp) as the MSYS2 tools read it
        path = sandbox.host_path(path)
        return path if os.path.isabs(path) else os.path.join(state.cwd, path)

    def _redirect_path(self, target: str, state: State) -> str:
        """The file of a redirection: /dev/null is os.devnull (nul on
        Windows)."""
        return os.devnull if target == "/dev/null" else self._path(target, state)

    def error(self, state: State, line: int, message: str) -> None:
        state.err(f"{self.where}: line {line}: {message}\n")

    def pipeline(self, p: Pipeline, state: State, line: int) -> int:
        if len(p.commands) == 1:
            return self.simple(p.commands[0], state, line)
        return self.external_pipeline(p, state, line)

    def _argv(self, cmd: Simple, state: State) -> tuple[dict[str, str], list[str]]:
        words = list(cmd.words)
        env: dict[str, str] = {}
        while words and len(words[0].parts) and words[0].parts[0][1] == "":
            m = _ENV_WORD.match(words[0].parts[0][0])
            if not m:
                break
            first = Word(((m.group(2), ""),) + words[0].parts[1:])
            env[m.group(1)] = "".join(self.expand_words((first,), state, glob=False)) if \
                _word_text(first) else ""
            words.pop(0)
        argv = self.expand_words(words, state, mark=True)
        if self.trace is not None:
            self.trace("_TRACE: " + " ".join([f"{k}={_xq(v)}" for k, v in env.items()]
                                             + [_xq(a) for a in argv]))
        return env, argv

    def simple(self, cmd: Simple, state: State, line: int) -> int:
        env_extra, argv = self._argv(cmd, state)
        if not argv:
            for k, v in env_extra.items():
                state.vars[k] = v
            return 0
        name = argv[0]
        if _builtin(argv, self.functions):
            return self.builtin(name, argv[1:], cmd, state, line, env_extra)
        return self.external([(cmd, env_extra, argv)], state, line)

    def builtin(self, name, args, cmd: Simple, state: State, line, env_extra) -> int:
        out, err, close = self._sinks(cmd, state, line)
        if out is None:
            return 1
        try:
            if name == "cd":
                target = self._path(args[0] if args else state.env.get("HOME", ""), state)
                if not os.path.isdir(target):
                    err(f"{self.where}: line {line}: cd: {args[0] if args else ''}: No such file or directory\n")
                    return 1
                state.cwd = os.path.normpath(target)
                return 0
            if name == "echo":
                newline = True
                if args and args[0] == "-n":
                    newline, args = False, args[1:]
                out(" ".join(args) + ("\n" if newline else ""))
                return 0
            if name in ("return", "exit"):
                #  Bash: the status is taken modulo 256 (return -1 gives 255)
                raise _Return(int(args[0]) & 0xFF if args and re.fullmatch(r"-?\d+", args[0])
                              else state.status)
            if name in ("true", ":"):
                return 0
            if name == "false":
                return 1
            if name == "export":
                for a in args:
                    k, sep, v = a.partition("=")
                    if sep:
                        state.vars[k] = v
                    val = state.vars.get(k, "")
                    state.env[k] = " ".join(val) if isinstance(val, list) else val
                return 0
            if name == "unset":
                for a in args:
                    state.vars.pop(a, None)
                    state.env.pop(a, None)
                return 0
            if name == "check-versions":
                a, op, b = (args + ["", "", ""])[:3]
                return 0 if check_versions(a, op, b) else 1
            if name == "copy":
                return self.copy(args, state, self._reporter(err, line, name))
            if name == "sync-tree":
                return self.sync_tree(args, state, self._reporter(err, line, name))
            if name == "edit-file":
                return self.edit_file(args, state, self._reporter(err, line, name))
            if name == "apply-var":
                if self.apply_var is None:
                    err(f"{self.where}: line {line}: apply-var: only in the define-var of an environment file\n")
                    return 1
                if len(args) not in (2, 3):
                    err(f"{self.where}: line {line}: apply-var: ACTION NAME [VALUE] expected\n")
                    return 1
                self.apply_var(*(args + [""])[:3])
                return 0
            if name == "log":
                level = args[0] if args else ""
                if not (level.isdigit() and int(level) >= 1):
                    err(f"{self.where}: line {line}: log: level must be an integer >= 1\n")
                    return 1
                message = " ".join(args[1:])
                if self.log is not None:
                    self.log(int(level), message)
                else:
                    out("  " * int(level) + message + "\n")
                return 0
            if name == "make-dir":
                return self.make_dir(args, state, self._reporter(err, line, name))
            if name == "link-dir":
                return self.link_dir(args, state, self._reporter(err, line, name))
            if name == "move":
                return self.move(args, state, self._reporter(err, line, name))
            if name == "format-line":
                return self.format_line(args, state, out, self._reporter(err, line, name))
            if name == "source-refs":
                return self.source_refs(args, out, self._reporter(err, line, name))
            if name in ("delete", "delete-tree"):
                return self.delete(args, state, self._reporter(err, line, name),
                                   tree=name == "delete-tree")
            if name == "store-set-key":
                return self.store_set_key(args, state,
                                          lambda m: err(f"{self.where}: line {line}: {name}: {m}\n"))
            #  a plug-in function
            params, body = self.functions[name]
            saved = {p: state.vars.get(p) for p in params}
            for p, v in zip(params, args + [""] * len(params)):
                state.vars[p] = v
            sub = State(state.vars, state.env, state.cwd, out, err, state.status)
            status = self.run(body, sub)
            for p, v in saved.items():
                if v is None:
                    state.vars.pop(p, None)
                else:
                    state.vars[p] = v
            return status
        finally:
            close()

    def _reporter(self, err: Callable[[str], object], line: int, name: str):
        """The error function of a safe built-in: ``error(message)``
        writes the message to the errors of the hook, ``error(message,
        refuse=True)`` also stops the hook (_Fatal)."""

        def error(message: str, refuse: bool = False) -> None:
            text = f"{self.where}: line {line}: {name}: {message}"
            err(text + "\n")
            if refuse:
                raise _Fatal(1, text)

        return error

    def delete(self, args: list[str], state: State, error, tree: bool = False) -> int:
        """``delete PATH...``: files and symbolic links removed (as ``rm
        -f``, a directory is an error, a directory matched by a glob pattern
        skipped: ``delete dir/*``); ``delete-tree PATH...``: files and
        directories removed recursively (as ``rm -fr``). Only under the
        sandbox ($SCBI_BDIR, the install prefix): the location of each path (its directory
        with ``..`` and symbolic links resolved, then its name) must be in
        the sandbox. All the paths are checked first: on an error nothing
        is deleted and the hook stops (a refusal is an error of the
        plug-in). A symbolic link is removed, not its target. A missing
        path is not an error."""
        if any(a.startswith("-") for a in args):
            error(f"no option supported: {' '.join(a for a in args if a.startswith('-'))}")
            return 1
        if not args:
            error("missing operand")
            return 1
        roots = self._sandbox()
        if not roots:
            error("no sandbox (SCBI_BDIR not set), nothing deleted", refuse=True)
        sandbox = roots[0]
        paths = []
        for a in args:
            p = self._path(a, state).rstrip(os.sep) or os.sep
            name = os.path.basename(p)
            if name in ("", ".", ".."):
                #  delete dir/.. or dir/.: the directory itself
                real = _real(p)
            else:
                real = os.path.join(_real(os.path.dirname(p)), name)
            if not _inside(real, roots):
                error(f"'{a}' ({real}) is not in the sandbox {sandbox}, nothing deleted", refuse=True)
            if not tree and os.path.isdir(real) and not _is_link(real):
                if isinstance(a, _Globbed):
                    continue
                error(f"'{a}' is a directory (use delete-tree), nothing deleted", refuse=True)
            paths.append((a, real))
        status = 0
        for a, real in paths:
            try:
                if _is_link(real):
                    #  a symbolic link or (Windows) a junction: not its target
                    _remove_link(real)
                elif os.path.isdir(real):
                    shutil.rmtree(real)
                elif os.path.lexists(real):
                    os.unlink(real)
            except OSError as e:
                error(f"cannot delete '{a}': {strerror(e)}")
                status = 1
        return status

    def move(self, args: list[str], state: State, error) -> int:
        """``move SRC DEST``: SRC renamed DEST (as ``mv``), ``move SRC...
        DIR`` (more than two arguments, or DIR an existing directory): each
        SRC moved into DIR. A symbolic link is moved, not its target; an
        existing file DEST is replaced, an existing directory DEST must be
        empty. Across file systems: copied then deleted. Only in the sandbox
        ($SCBI_BDIR, the install prefix): the location of each SRC (as
        ``delete``) and of the destination (its directory resolved, then
        its name) must be in the sandbox; all are checked first, a refusal
        stops the hook and nothing is moved."""
        if any(a.startswith("-") for a in args):
            error(f"no option supported: {' '.join(a for a in args if a.startswith('-'))}")
            return 1
        if len(args) < 2:
            error("SRC and DEST expected" if args else "missing operand")
            return 1
        roots = self._sandbox()
        if not roots:
            error("no sandbox (SCBI_BDIR not set), nothing moved", refuse=True)

        def location(a: str) -> str:
            p = self._path(a, state).rstrip(os.sep) or os.sep
            name = os.path.basename(p)
            if name in ("", ".", ".."):
                return _real(p)
            return os.path.join(_real(os.path.dirname(p)), name)

        dest_arg = args[-1]
        dest = location(dest_arg)
        into = len(args) > 2 or (os.path.isdir(dest) and not _is_link(dest))
        if len(args) > 2 and not os.path.isdir(dest):
            error(f"target '{dest_arg}' is not a directory, nothing moved", refuse=True)
        moves = []
        for a in args[:-1]:
            src = location(a)
            if not _inside(src, roots):
                error(f"'{a}' ({src}) is not in the sandbox {roots[0]}, nothing moved", refuse=True)
            if not os.path.lexists(src):
                error(f"cannot stat '{a}': No such file or directory, nothing moved", refuse=True)
            dst = os.path.join(dest, os.path.basename(src)) if into else dest
            if not _inside(dst, roots):
                error(f"'{dest_arg}' ({dst}) is not in the sandbox {roots[0]}, nothing moved", refuse=True)
            #  (Windows: the real paths with /, os.path.join adds \)
            nsrc, ndst = (src.replace("\\", "/"), dst.replace("\\", "/")) if sys.platform == "win32" else (src, dst)
            if ndst == nsrc or ndst.startswith(nsrc + "/"):
                error(f"cannot move '{a}' to a subdirectory of itself, '{dest_arg}', nothing moved",
                      refuse=True)
            moves.append((a, src, dst))
        status = 0
        for a, src, dst in moves:
            try:
                os.replace(src, dst)
            except OSError as e:
                if e.errno != errno.EXDEV:
                    error(f"cannot move '{a}' to '{dest_arg}': {strerror(e)}")
                    status = 1
                    continue
                try:
                    #  another file system: copied (links kept) then deleted
                    if os.path.isdir(src) and not _is_link(src):
                        shutil.copytree(src, dst, symlinks=True)
                        shutil.rmtree(src)
                    else:
                        shutil.copy2(src, dst, follow_symlinks=False)
                        os.unlink(src)
                except OSError as e2:
                    error(f"cannot move '{a}' to '{dest_arg}': {strerror(e2)}")
                    status = 1
        return status

    def make_dir(self, args: list[str], state: State, error) -> int:
        """``make-dir DIR...``: the directories created with their parents
        (as ``mkdir -p``), only in the sandbox ($SCBI_BDIR, the install
        prefix; scbi.hooks.sandbox.make_dirs): a refusal stops the hook."""
        if any(a.startswith("-") for a in args):
            error(f"no option supported: {' '.join(a for a in args if a.startswith('-'))}")
            return 1
        if not args:
            error("missing operand")
            return 1
        return sandbox.make_dirs([(a, self._path(a, state)) for a in args], self._sandbox(), error)

    def link_dir(self, args: list[str], state: State, error) -> int:
        """``link-dir TARGET LINK``: LINK a symbolic link to the directory
        TARGET (as ``ln -sfn``), both in the sandbox ($SCBI_BDIR, the
        install prefix; scbi.hooks.sandbox.link_dir), TARGET may also be
        in the module's sources (a developer's checkout): a refusal stops
        the hook. On Windows a junction or a copy when a symbolic link cannot
        be created. ``link-dir TARGET... DIR`` (more than two arguments,
        or DIR ``.``, ``..`` or ending with ``/``): a link in DIR named as
        each target, a file or a directory (as ``ln -sfn TARGET... DIR``:
        ``link-dir /some/dir/* .``; scbi.hooks.sandbox.link_into)."""
        if any(a.startswith("-") for a in args):
            error(f"no option supported: {' '.join(a for a in args if a.startswith('-'))}")
            return 1
        if len(args) < 2:
            error("TARGET and LINK expected" if args else "missing operand")
            return 1
        if sandbox.is_link_dir_dest(args):
            return sandbox.link_into(args[:-1], args[-1], state.cwd, self._sandbox(), error,
                                     read_roots=self._sources())
        return sandbox.link_dir(args[0], args[1], state.cwd, self._sandbox(), error,
                                read_roots=self._sources())

    def format_line(self, args: list[str], state: State, out: Callable[[str], object], error) -> int:
        """``format-line FORMAT FILE...``: the lines of the files with their
        words laid out by FORMAT (``%s`` specs: ``%-25s %-11s``...; the
        words after the last spec appended; scbi.hooks.builtins.format_line).
        The files are only read: nothing printed when one cannot be."""
        if any(a.startswith("-") for a in args):
            error(f"no option supported: {' '.join(a for a in args if a.startswith('-'))}")
            return 1
        if len(args) < 2:
            error("FORMAT and FILE expected" if args else "missing operand")
            return 1
        try:
            literals, specs = _builtins.parse_line_format(args[0])
        except _builtins.BuiltinError as e:
            error(str(e))
            return 1
        texts = []
        for a in args[1:]:
            if os.path.isdir(self._path(a, state)):
                #  as on Linux (Windows: permission denied)
                error(f"{a}: {os.strerror(errno.EISDIR)}, nothing printed")
                return 1
            try:
                with open(self._path(a, state), encoding="utf-8", errors="replace", newline="") as f:
                    texts.append(f.read())
            except OSError as e:
                error(f"{a}: {strerror(e)}, nothing printed")
                return 1
        for text in texts:
            lines = text.split("\n")
            if lines[-1] == "":
                lines.pop()
            for ln in lines:
                out(_builtins.format_line(literals, specs, ln) + "\n")
        return 0

    def source_refs(self, args: list[str], out: Callable[[str], object], error) -> int:
        """``source-refs [FORMAT] MODULE...``: a line per source reference
        of the modules (``<module> <origin> <ref> <id-kind> <id>``), laid
        out by FORMAT (it has a ``%``) as format-line does; nothing for a
        module not built."""
        literals, specs = [""], []
        if args and "%" in args[0]:
            try:
                literals, specs = _builtins.parse_line_format(args[0])
            except _builtins.BuiltinError as e:
                error(str(e))
                return 1
            args = args[1:]
        if not args or any(a.startswith("-") for a in args):
            error("module expected")
            return 1
        for module in args:
            built = self.record(module)
            for ref in built.refs if built is not None else ():
                out(_builtins.format_line(literals, specs, ref.line()) + "\n")
        return 0

    def _sandbox(self) -> list[str]:
        """The real paths of the sandbox: $SCBI_BDIR and the install
        prefix ($SCBI_PREFIX, given by --prefix outside $SCBI_BDIR); empty
        without $SCBI_BDIR."""
        return sandbox.sandbox_roots(self.ctx.env)

    def _sources(self) -> list[str]:
        """The real path of the module's sources ($SCBI_BDIR/<module>/src,
        a developer's checkout may be elsewhere) as a list: a read-only
        root of copy, sync-tree, edit-file (with DEST) and link-dir."""
        src = sandbox.source_root(self.ctx.env, self.ctx.module)
        return [src] if src else []

    def store_set_key(self, args: list[str], state: State, error) -> int:
        """``store-set-key KEY VALUE``: records KEY in the private store
        ($SCBI_PLUGINS/.store), replacing its value (as ``scbi store KEY
        VALUE``); read back with ``$(store-key KEY)``. KEY is one word."""
        if len(args) != 2:
            error("KEY and VALUE expected, nothing recorded")
            return 1
        key, value = args
        if not key or len(key.split()) != 1:
            error(f"'{key}' is not a key (one word expected), nothing recorded")
            return 1
        plugins = self.ctx.env.get("SCBI_PLUGINS") if self.ctx.env is not None else ""
        if not plugins:
            error("no plug-ins directory (SCBI_PLUGINS not set), nothing recorded")
            return 1
        from scbi.tools.store import Store

        store = Store(Path(plugins) / ".store")
        try:
            store.load()
            store.data[key] = value
            store.save()
        except OSError as e:
            error(f"cannot record '{key}': {strerror(e)}")
            return 1
        return 0

    def copy(self, args: list[str], state: State, error) -> int:
        """``copy SOURCE... DEST``: files and directories (recursively,
        symbolic links kept as links) copied as ``cp -r`` does: into DEST
        when it is a directory (or for several sources), else to DEST.
        Existing files are replaced, existing directories merged. The
        sources (symbolic links resolved) must be in the sandbox, the
        module's sources or the plug-ins directory ($SCBI_PLUGINS), both
        read only, the destination in
        the sandbox: otherwise nothing is copied and the hook stops (a
        refusal is an error of the plug-in)."""
        if any(a.startswith("-") for a in args):
            error(f"no option supported: {' '.join(a for a in args if a.startswith('-'))}")
            return 1
        if len(args) < 2:
            error("missing destination" if args else "missing file operand")
            return 1
        *sources, dest = args
        dpath = self._path(dest, state)
        #  the sources (their real location: nothing read outside) in the
        #  sandbox or the plug-ins directory, the destination only in the
        #  sandbox, all checked first
        roots = self._sandbox()
        if not roots:
            error("no sandbox (SCBI_BDIR not set), nothing copied", refuse=True)
        plugins = self.ctx.env.get("SCBI_PLUGINS") if self.ctx.env is not None else ""
        src_roots = roots + self._sources() + ([_real(plugins)] if plugins else [])
        for a in sources:
            real = _real(self._path(a, state))
            if not _inside(real, src_roots, itself=True):
                where = f"the sandbox {roots[0]}" + (f" or the plug-ins directory {src_roots[-1]}" if plugins else "")
                error(f"'{a}' ({real}) is not in {where}, nothing copied", refuse=True)
        real = _real(dpath)
        if not _inside(real, roots, itself=True):
            error(f"'{dest}' ({real}) is not in the sandbox {roots[0]}, nothing copied", refuse=True)
        into = os.path.isdir(dpath)
        if len(sources) > 1 and not into:
            error(f"target '{dest}' is not a directory")
            return 1
        status = 0
        for src in sources:
            spath = self._path(src, state)
            exe = ""
            if not os.path.lexists(spath) and sys.platform == "win32" and os.path.isfile(spath + ".exe"):
                #  Windows: prog for prog.exe (built by gcc -o prog), as cp of
                #  MSYS2 does; the copy named .exe too
                spath, exe = spath + ".exe", ".exe"
            if not os.path.lexists(spath):
                error(f"cannot stat '{src}': No such file or directory")
                status = 1
                continue
            target = os.path.join(dpath, os.path.basename(os.path.normpath(spath))) if into else dpath
            if exe and not into and not target.lower().endswith(exe):
                target += exe
            if _real(spath) == _real(target):
                error(f"'{src}' and '{dest}' are the same file")
                status = 1
                continue
            try:
                if os.path.isdir(spath) and not os.path.islink(spath):
                    if _real(target).startswith((_real(spath) + "/", _real(spath) + os.sep)):
                        error(f"cannot copy a directory, '{src}', into itself, '{dest}'")
                        status = 1
                        continue
                    _copy_tree(spath, target)
                else:
                    _copy_file(spath, target)
            except OSError as e:
                error(f"cannot copy '{src}' to '{dest}': {strerror(e)}")
                status = 1
        return status

    def sync_tree(self, args: list[str], state: State, error) -> int:
        """``sync-tree [--delete] [--exclude=PATTERN]... SOURCE... DEST``:
        the trees synchronized as ``rsync -a`` (scbi.fsync): the contents of
        a SOURCE ending with / (or /.) into DEST, else the directory itself
        into DEST; only the files changed copied (size, time), symbolic
        links kept as links; with --delete (one SOURCE) the files of DEST
        not in SOURCE removed (not the excluded ones). The sources and the
        destination (their real locations) must be in the sandbox
        ($SCBI_BDIR, the install prefix $SCBI_PREFIX), the sources may also
        be in the module's sources (read only): otherwise nothing is
        synchronized and the hook stops (a refusal is an error of the
        plug-in); --delete on the sandbox or the prefix itself is refused."""
        from scbi import fsync

        delete, excludes, paths = False, [], []
        for a in args:
            if a == "--delete":
                delete = True
            elif a.startswith("--exclude="):
                excludes.append(a[len("--exclude="):])
            elif a.startswith("-") and a != "-":
                error(f"unknown option: {a} (--delete, --exclude=PATTERN)")
                return 1
            else:
                paths.append(a)
        if len(paths) < 2:
            error("missing destination" if paths else "missing source and destination")
            return 1
        *sources, dest = paths
        if delete and len(sources) > 1:
            error("--delete with one source only")
            return 1
        roots = self._sandbox()
        if not roots:
            error("no sandbox (SCBI_BDIR not set), nothing synchronized", refuse=True)
        src_roots = roots + self._sources()
        for a in sources:
            real = _real(self._path(a, state))
            if not _inside(real, src_roots, itself=True):
                error(f"'{a}' ({real}) is not in the sandbox {roots[0]}, nothing synchronized", refuse=True)
        dpath = self._path(dest, state)
        real = _real(dpath)
        if not _inside(real, roots, itself=True):
            error(f"'{dest}' ({real}) is not in the sandbox {roots[0]}, nothing synchronized", refuse=True)
        if delete and real in roots:
            error(f"--delete on '{dest}' ({real}), the sandbox or the install prefix itself, "
                  "nothing synchronized", refuse=True)

        def out(text: str) -> None:
            for msg in text.splitlines():
                if not msg.startswith("rsync error:"):
                    error(re.sub(r"^rsync: \[\w+\] ", "", msg))

        status = 0
        for src in sources:
            spath = self._path(src, state)
            if not os.path.lexists(spath):
                error(f"cannot stat '{src}': No such file or directory")
                status = 1
                continue
            if fsync.sync(spath, dpath, delete=delete, excludes=excludes, out=out) != 0:
                status = 1
        return status

    def edit_file(self, args: list[str], state: State, error) -> int:
        """``edit-file SCRIPT FILE``: FILE edited in place; ``edit-file
        SCRIPT FILE DEST``: FILE edited into DEST (scbi.sedscript: s, d, a, i, c with
        addresses, GNU sed semantics). FILE and DEST (their real
        locations) must be in the sandbox, FILE may also be in the
        module's sources or the plug-ins directory when not edited in
        place: otherwise nothing is
        written and the hook stops (a refusal is an error of the plug-in).
        A file edited in place is written as a new file (its hard links not
        changed) only when it changes."""
        from scbi import sedscript

        if len(args) not in (2, 3):
            error("SCRIPT FILE [DEST] expected")
            return 1
        script, src, *dest = args
        try:
            cmds = sedscript.parse(script)
        except sedscript.SedError as e:
            error(f"-e expression #1: {e}")
            return 1
        roots = self._sandbox()
        if not roots:
            error("no sandbox (SCBI_BDIR not set), nothing edited", refuse=True)
        plugins = self.ctx.env.get("SCBI_PLUGINS") if self.ctx.env is not None else ""
        spath = self._path(src, state)
        src_roots = roots + ((self._sources() + ([_real(plugins)] if plugins else [])) if dest else [])
        real = _real(spath)
        if not _inside(real, src_roots):
            error(f"'{src}' ({real}) is not in the sandbox {roots[0]}, nothing edited", refuse=True)
        dpath = self._path(dest[0], state) if dest else spath
        if dest:
            real = _real(dpath)
            if not _inside(real, roots):
                error(f"'{dest[0]}' ({real}) is not in the sandbox {roots[0]}, nothing edited", refuse=True)
        try:
            with open(spath, "rb") as f:
                text = f.read().decode("utf-8", "surrogateescape")
        except OSError as e:
            error(f"can't read {src}: {strerror(e)}")
            return 2
        new = sedscript.run(cmds, text)
        data = new.encode("utf-8", "surrogateescape")
        try:
            if not dest:
                if new == text:
                    return 0
                mode = stat.S_IMODE(os.stat(spath).st_mode)
                tmp = f"{spath}.scbi-edit"
                with open(tmp, "wb") as f:
                    f.write(data)
                os.chmod(tmp, mode)
                os.replace(tmp, spath)
            else:
                with _open_write(dpath, "wb") as f:
                    f.write(data)
        except OSError as e:
            error(f"couldn't write {dest[0] if dest else src}: {strerror(e)}")
            return 4
        return 0

    def _sinks(self, cmd: Simple, state: State, line: int):
        """Output functions of a built-in with its redirections."""
        out, err = state.out, state.err
        files = []

        def close() -> None:
            for f in files:
                f.close()

        for r in cmd.redirects:
            if r.op == "2>&1":
                err = out
                continue
            if r.op == "<":
                continue
            target = self.expand_words((r.target,), state, glob=False)[0]
            path = self._redirect_path(target, state)
            try:
                f = _open_write(path, "a" if r.op.endswith(">>") else "w")
            except OSError as e:
                state.err(f"{self.where}: line {line}: {target}: {strerror(e)}\n")
                close()
                return None, None, close
            files.append(f)
            if r.op in (">", ">>"):
                out = f.write
            elif r.op in ("2>", "2>>"):
                err = f.write
            else:
                out = err = f.write
        return out, err, close

    def _streams(self, cmd: Simple, state: State, line: int, stdout_default):
        """stdin, stdout, stderr of an external command, its redirections
        applied in order (2>&1 takes the stdout of that moment). The
        values are file objects or the symbols "OUT" / "ERR" (the state's
        output functions) or the default stdout (a pipe to the next
        command). Returns False after an error."""
        stdin = None
        stdout = stdout_default
        stderr = "ERR"
        opened = []
        for r in cmd.redirects:
            if r.op == "2>&1":
                stderr = stdout
                continue
            path = self._redirect_path(self.expand_words((r.target,), state, glob=False)[0], state)
            mode = {"<": "rb", ">": "wb", ">>": "ab", "2>": "wb", "2>>": "ab", "&>": "wb"}[r.op]
            try:
                f = open(path, mode) if mode == "rb" else _open_write(path, mode)  # noqa: SIM115
            except OSError as e:
                state.err(f"{self.where}: line {line}: {path}: {strerror(e)}\n")
                for o in opened:
                    o.close()
                return False
            opened.append(f)
            if r.op == "<":
                stdin = f
            elif r.op in (">", ">>"):
                stdout = f
            elif r.op in ("2>", "2>>"):
                stderr = f
            else:
                stdout = stderr = f
        return stdin, stdout, stderr, opened

    def external(self, chain, state: State, line: int) -> int:
        """Run the commands of ``chain`` connected by pipes:
        [(Simple, extra environment, argv)]."""
        procs = []
        readers: list[tuple[IO[bytes], Callable[[str], object]]] = []
        opened_all = []
        to_close: list[int] = []
        prev_read = None
        status = 0
        try:
            for idx, (cmd, env_extra, argv) in enumerate(chain):
                last = idx == len(chain) - 1
                if last:
                    out_default, next_read = "OUT", None
                else:
                    next_read, w = os.pipe()
                    out_default = w
                    to_close.append(w)
                streams = self._streams(cmd, state, line, out_default)
                if streams is False:
                    return 1
                stdin, stdout, stderr, opened = streams
                opened_all += opened
                if stdin is None:
                    stdin = prev_read if prev_read is not None else subprocess.DEVNULL
                env = dict(state.env)
                env["PWD"] = state.cwd
                env.update(env_extra)
                if "/" in argv[0] or (sys.platform == "win32" and "\\" in argv[0]):
                    #  relative to the directory of the hook (absolute on
                    #  Windows: Popen does not resolve it in cwd)
                    path = self._path(argv[0], state)
                    if sys.platform == "win32" and not os.path.exists(path) and os.path.isfile(path + ".exe"):
                        #  ./prog for ./prog.exe, as CreateProcess and bash
                        path += ".exe"
                    exe = (path if sys.platform == "win32" else argv[0]) if os.path.exists(path) else None
                else:
                    exe = which(argv[0], env.get("PATH"))
                if exe is None:
                    #  as Bash: a path is not searched in PATH
                    why = "No such file or directory" if "/" in argv[0] else "command not found"
                    state.err(f"{self.where}: line {line}: {argv[0]}: {why}\n")
                    status = 127
                    prev_read = next_read
                    continue
                popen_out = subprocess.PIPE if stdout in ("OUT", "ERR") else stdout
                if stderr == stdout and stdout in ("OUT", "ERR"):
                    popen_err = subprocess.STDOUT
                elif stderr == "ERR" and stdout == "OUT" and state.err is state.out:
                    #  the output of the commands is not split (as in the
                    #  logs of the steps)
                    popen_err = subprocess.STDOUT
                elif stderr in ("OUT", "ERR"):
                    popen_err = subprocess.PIPE
                else:
                    popen_err = stderr
                try:
                    #  argv[0] as written (as a shell does), the program found
                    run_argv, run_exe = argv, exe
                    if sys.platform == "win32":
                        run_argv, run_exe = windows_command(argv, exe, env.get("PATH"))
                    if EXEC_WRAPPER is not None:
                        if not _is_script(exe):
                            run_argv, run_exe = EXEC_WRAPPER(argv, exe)
                        else:
                            run_argv, run_exe = EXEC_WRAPPER(["/bin/sh", exe, *argv[1:]], "/bin/sh")
                    try:
                        proc = subprocess.Popen(run_argv, executable=run_exe, cwd=state.cwd, env=env,
                                                stdin=stdin, stdout=popen_out, stderr=popen_err)
                    except OSError as e:
                        if e.errno != errno.ENOEXEC:
                            raise
                        #  a script without #! line: run by the shell, as
                        #  execvp and a shell do
                        proc = subprocess.Popen(["/bin/sh", exe, *argv[1:]], cwd=state.cwd, env=env,
                                                stdin=stdin, stdout=popen_out, stderr=popen_err)
                except PermissionError:
                    state.err(f"{self.where}: line {line}: {argv[0]}: Permission denied\n")
                    status = 126
                    prev_read = next_read
                    continue
                if proc.stdout is not None:
                    readers.append((proc.stdout, state.out if stdout == "OUT" else state.err))
                if proc.stderr is not None:
                    readers.append((proc.stderr, state.out if stderr == "OUT" else state.err))
                if isinstance(prev_read, int):
                    os.close(prev_read)
                prev_read = next_read
                procs.append((proc, last))
            for fd in to_close:
                os.close(fd)
            to_close = []
            if isinstance(prev_read, int):
                os.close(prev_read)
            self._drain(readers)
            for proc, last in procs:
                proc.wait()
                if last:
                    status = proc.returncode
            return status
        finally:
            for fd in to_close:
                try:
                    os.close(fd)
                except OSError:
                    pass
            for f in opened_all:
                f.close()

    @staticmethod
    def _drain(readers: list[tuple[IO[bytes], Callable[[str], object]]]) -> None:
        if sys.platform == "win32":
            _drain_threads(readers)
            return
        import selectors

        sel = selectors.DefaultSelector()
        for stream, sink in readers:
            sel.register(stream, selectors.EVENT_READ, (stream, sink))
        open_streams = len(readers)
        while open_streams:
            for key, _ in sel.select():
                stream, sink = key.data
                data = stream.read1(65536)
                if not data:
                    sel.unregister(stream)
                    stream.close()
                    open_streams -= 1
                    continue
                sink(data.decode(errors="replace"))

    def external_pipeline(self, p: Pipeline, state: State, line: int) -> int:
        chain = []
        for cmd in p.commands:
            env_extra, argv = self._argv(cmd, state)
            if not argv:
                continue
            if argv[0] in COMMANDS or argv[0] in self.functions:
                self.error(state, line, f"{argv[0]}: built-ins cannot be used in a pipe")
                return 1
            chain.append((cmd, env_extra, argv))
        return self.external(chain, state, line)


def _drain_threads(readers: list[tuple[IO[bytes], Callable[[str], object]]]) -> None:
    """``Runner._drain`` on Windows, where select works on sockets only:
    a thread reads each stream, the sinks are called by this thread in
    the order the data arrives."""
    import queue
    import threading

    chunks: queue.Queue = queue.Queue()

    def read(stream: IO[bytes], sink: Callable[[str], object]) -> None:
        try:
            while True:
                data = stream.read1(65536)
                if not data:
                    break
                chunks.put((sink, data))
        finally:
            stream.close()
            chunks.put(None)

    for stream, sink in readers:
        threading.Thread(target=read, args=(stream, sink), daemon=True).start()
    open_streams = len(readers)
    #  the \r\n of the Windows programs as \n (as the MSYS2 terminal
    #  shows them; a \r ending a chunk kept for the next one)
    pending: dict[Callable[[str], object], bytes] = {}
    while open_streams:
        item = chunks.get()
        if item is None:
            open_streams -= 1
            continue
        sink, data = item
        data = pending.pop(sink, b"") + data
        if data.endswith(b"\r"):
            data, pending[sink] = data[:-1], b"\r"
        sink(data.replace(b"\r\n", b"\n").decode(errors="replace"))
    for sink, data in pending.items():
        sink(data.decode(errors="replace"))


def _is_script(exe: str) -> bool:
    """A file without #! line nor binary header (run by /bin/sh when it
    cannot be executed): the wrapper is given /bin/sh to run it."""
    try:
        with open(exe, "rb") as f:
            head = f.read(4)
    except OSError:
        return False
    return not head.startswith((b"#!", b"\x7fELF")) and bool(head)
