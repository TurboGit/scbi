"""The install scriptlets of the packages of a sysroot (scbi sysroot).

A pacman package may have an install scriptlet (``.INSTALL``, kept as
``var/lib/pacman/local/<package>-<version>/install``): Bash functions
``post_install``, ``post_upgrade``... run by pacman in a chroot after the
installation. In a sysroot they cannot be run so: the programs they call
are programs of the target (``${MINGW_INSTALL}/bin/dot -c``). The driver
runs no shell: the scriptlets are interpreted here, for the small part
of Bash they use:

- words with quotes and escapes, the expansions ``$NAME``, ``${NAME}``,
  ``${NAME:-word}``, ``${NAME-word}``, the positional parameters ``$1``...
  ``$@`` and ``$?``, globs (in the sysroot);
- assignments (``local``, ``export``), functions and their calls,
  ``if``/``elif``/``else``/``fi``, ``{ ... }``, ``&&``, ``||``, ``!``;
- the redirections of the output to ``/dev/null`` and ``2>&1``;
- the commands ``echo``, ``true``, ``:``, ``false``, ``test``, ``[``,
  ``return``, ``exit`` and ``mkdir``, ``cp``, ``mv``, ``rm``, ``ln``,
  ``touch``, ``chmod`` (also as ``usr/bin/<name>``) done in Python on the
  sysroot;
- any other command is a program of the target, found in the sysroot (a
  path, ``.exe`` added for Windows, else in the ``bin`` directory of the
  packages), run with the emulator of the target (wine) in the root of
  the sysroot, as pacman runs it in its chroot.

The paths are the ones of the chroot: relative to the root of the sysroot,
absolute ones under it; a path out of the sysroot is an error. Anything
else (command substitutions, pipes, loops, other commands of the host...)
is an error (ScriptletError): the scriptlet is not run.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*$")
_ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=")
#  the characters ending a word
_META = set(" \t\n;&|()<>")
_KEYWORDS = {"if", "then", "elif", "else", "fi", "{", "}", "!", "function",
             "for", "while", "until", "do", "done", "case", "esac", "select"}
FILE_COMMANDS = {"mkdir", "cp", "mv", "rm", "ln", "touch", "chmod"}


class ScriptletError(Exception):
    pass


class _Return(Exception):
    def __init__(self, status: int):
        super().__init__(status)
        self.status = status


class _Exit(_Return):
    pass


# ---------------------------------------------------------------- lexer
#
#  A word is a list of parts: ("lit", text, quoted) or ("var", spec,
#  quoted), spec a name, a digit, "@", "?" or (name, op, default).


def _lex(text: str) -> list[tuple]:
    """The tokens: ("w", parts), ("op", text), ("nl",)."""
    toks: list[tuple] = []
    #  the here-documents of the line: (delimiter, tabs stripped); their
    #  lines are skipped after the end of the line
    heredocs: list[tuple[str, bool]] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t":
            i += 1
        elif c == "\\" and text[i + 1:i + 2] == "\n":
            i += 2
        elif c == "\n":
            toks.append(("nl",))
            i += 1
            for delim, strip in heredocs:
                while True:
                    if i >= n:
                        raise ScriptletError(f"here-document: {delim} missing")
                    end = text.find("\n", i)
                    end = n if end < 0 else end
                    line = text[i:end]
                    i = min(end + 1, n)
                    if (line.lstrip("\t") if strip else line) == delim:
                        break
            heredocs = []
        elif c == "#":
            while i < n and text[i] != "\n":
                i += 1
        elif c in ";&|()<>":
            for op in ("&&", "||", ";;", "<<-", "<<", ">>", ">&", ";", "&", "|", "(", ")", ">", "<"):
                if text.startswith(op, i):
                    toks.append(("op", op))
                    i += len(op)
                    break
        else:
            parts, i = _lex_word(text, i)
            if toks and toks[-1][0] == "op" and toks[-1][1] in ("<<", "<<-"):
                heredocs.append(("".join(p[1] for p in parts), toks[-1][1] == "<<-"))
            #  a file descriptor before a redirection: 2>&1, 2>/dev/null
            if i < n and text[i] in "<>" and len(parts) == 1 and parts[0][0] == "lit" \
                    and not parts[0][2] and parts[0][1].isdigit():
                toks.append(("fd", parts[0][1]))
            else:
                toks.append(("w", parts))
    return toks


def _lex_word(text: str, i: int) -> tuple[list[tuple], int]:
    parts: list[tuple] = []
    buf: list[str] = []
    n = len(text)

    def flush(quoted: bool = False) -> None:
        if buf:
            parts.append(("lit", "".join(buf), quoted))
            buf.clear()

    while i < n and text[i] not in _META:
        c = text[i]
        if c == "\\":
            if text[i + 1:i + 2] == "\n":
                i += 2
                continue
            flush()
            parts.append(("lit", text[i + 1:i + 2], True))
            i += 2
        elif c == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise ScriptletError("unterminated quote")
            flush()
            parts.append(("lit", text[i + 1:end], True))
            i = end + 1
        elif c == '"':
            flush()
            i += 1
            qbuf: list[str] = []
            while True:
                if i >= n:
                    raise ScriptletError("unterminated quote")
                d = text[i]
                if d == '"':
                    i += 1
                    break
                if d == "\\" and text[i + 1:i + 2] in ('$', '`', '"', "\\", "\n"):
                    if text[i + 1] != "\n":
                        qbuf.append(text[i + 1])
                    i += 2
                elif d == "$":
                    spec, j = _lex_var(text, i)
                    if spec is None:
                        qbuf.append("$")
                        i += 1
                    else:
                        if qbuf:
                            parts.append(("lit", "".join(qbuf), True))
                            qbuf = []
                        parts.append(("var", spec, True))
                        i = j
                elif d == "`":
                    raise ScriptletError("command substitution (`...`) not supported")
                else:
                    qbuf.append(d)
                    i += 1
            #  "" is an (empty) quoted word
            parts.append(("lit", "".join(qbuf), True))
        elif c == "$":
            spec, j = _lex_var(text, i)
            if spec is None:
                buf.append("$")
                i += 1
            else:
                flush()
                parts.append(("var", spec, False))
                i = j
        elif c == "`":
            raise ScriptletError("command substitution (`...`) not supported")
        else:
            buf.append(c)
            i += 1
    flush()
    return parts, i


def _lex_var(text: str, i: int) -> tuple[object, int]:
    """The expansion at text[i] ($...): its spec and the index after it."""
    nxt = text[i + 1:i + 2]
    if nxt == "(":
        raise ScriptletError("command substitution ($(...)) not supported")
    if nxt == "{":
        end = text.find("}", i + 2)
        if end < 0:
            raise ScriptletError("unterminated ${")
        body = text[i + 2:end]
        m = re.match(r"([A-Za-z_][A-Za-z0-9_]*|[0-9@?])(?:(:-|-)(.*))?$", body, re.S)
        if not m:
            raise ScriptletError(f"${{{body}}}: expansion not supported")
        if m.group(2):
            if "$" in m.group(3) or "`" in m.group(3):
                raise ScriptletError(f"${{{body}}}: expansion not supported")
            return (m.group(1), m.group(2), m.group(3)), end + 1
        return m.group(1), end + 1
    m = re.match(r"[A-Za-z_][A-Za-z0-9_]*|[0-9@?#*]", text[i + 1:])
    if not m:
        return None, i + 1
    if m.group(0) in ("#", "*"):
        raise ScriptletError(f"${m.group(0)}: expansion not supported")
    return m.group(0), i + 1 + len(m.group(0))


def _literal(parts: list[tuple]) -> Optional[str]:
    """The text of a word without quotes nor expansions."""
    if all(p[0] == "lit" and not p[2] for p in parts):
        return "".join(p[1] for p in parts)
    return None


# ---------------------------------------------------------------- parser
#
#  ("simple", assigns, words, redirs), ("if", [(cond, body)], else),
#  ("func", name, body), ("group", body), ("andor", [(op, cmd)]),
#  ("not", cmd); a body is a list of commands.


class _Parser:
    def __init__(self, toks: list[tuple]):
        self.toks = toks
        self.i = 0

    def peek(self) -> Optional[tuple]:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def keyword(self) -> Optional[str]:
        t = self.peek()
        return _literal(t[1]) if t and t[0] == "w" else None

    def expect(self, word: str) -> None:
        if self.keyword() != word:
            raise ScriptletError(f"syntax error: {word} expected")
        self.i += 1

    def skip_separators(self) -> None:
        while self.peek() in (("nl",), ("op", ";")):
            self.i += 1

    def body(self, ends: tuple) -> list:
        cmds = []
        while True:
            self.skip_separators()
            t = self.peek()
            if t is None:
                if ends:
                    raise ScriptletError(f"syntax error: {' or '.join(ends)} expected")
                return cmds
            if self.keyword() in ends:
                return cmds
            cmds.append(self.andor())
            t = self.peek()
            if t is not None and t not in (("nl",), ("op", ";")) and self.keyword() not in ends:
                raise ScriptletError(f"syntax error near {t[1] if t[0] == 'op' else 'a word'}"
                                     + (" (not supported)" if t in (("op", "|"), ("op", "&")) else ""))

    def andor(self) -> tuple:
        items = [("", self.command())]
        while self.peek() in (("op", "&&"), ("op", "||")):
            op = self.peek()[1]
            self.i += 1
            while self.peek() == ("nl",):
                self.i += 1
            items.append((op, self.command()))
        return items[0][1] if len(items) == 1 else ("andor", items)

    def command(self) -> tuple:
        kw = self.keyword()
        if kw == "!":
            self.i += 1
            return ("not", self.command())
        if kw == "if":
            return self.if_()
        if kw == "{":
            self.i += 1
            body = self.body(("}",))
            self.expect("}")
            return ("group", body)
        if kw == "function":
            self.i += 1
            name = self.keyword()
            if name is None or not _NAME.match(name):
                raise ScriptletError("syntax error: function name expected")
            self.i += 1
            if self.peek() == ("op", "("):
                self.i += 1
                if self.peek() != ("op", ")"):
                    raise ScriptletError("syntax error: ) expected")
                self.i += 1
            return self.funcdef(name)
        if kw in _KEYWORDS:
            raise ScriptletError(f"{kw}: not supported")
        t1 = self.toks[self.i + 1] if self.i + 1 < len(self.toks) else None
        t2 = self.toks[self.i + 2] if self.i + 2 < len(self.toks) else None
        if kw is not None and _NAME.match(kw) and t1 == ("op", "(") and t2 == ("op", ")"):
            self.i += 3
            return self.funcdef(kw)
        return self.simple()

    def funcdef(self, name: str) -> tuple:
        while self.peek() == ("nl",):
            self.i += 1
        if self.keyword() != "{":
            raise ScriptletError(f"{name}: the body of a function is a {{ ... }} group")
        return ("func", name, self.command()[1])

    def if_(self) -> tuple:
        self.expect("if")
        branches = []
        cond = self.body(("then",))
        self.expect("then")
        branches.append((cond, self.body(("elif", "else", "fi"))))
        orelse = None
        while True:
            kw = self.keyword()
            self.i += 1
            if kw == "elif":
                cond = self.body(("then",))
                self.expect("then")
                branches.append((cond, self.body(("elif", "else", "fi"))))
            elif kw == "else":
                orelse = self.body(("fi",))
                self.expect("fi")
                break
            else:
                break
        return ("if", branches, orelse)

    def simple(self) -> tuple:
        assigns, words, redirs = [], [], []
        while True:
            t = self.peek()
            if t is None or t in (("nl",),) or (t[0] == "op" and t[1] in (";", "&&", "||", "|", "&", ";;", "(", ")")):
                break
            if t[0] == "fd" or (t[0] == "op" and t[1] in (">", ">>", "<", ">&", "<<", "<<-")):
                fd = "1"
                if t[0] == "fd":
                    fd = t[1]
                    self.i += 1
                    t = self.peek()
                op = t[1]
                self.i += 1
                target = self.peek()
                if target is None or target[0] != "w":
                    raise ScriptletError("syntax error: redirection without target")
                self.i += 1
                redirs.append((fd, op, target[1]))
                continue
            parts = t[1]
            if not words:
                first = parts[0] if parts else None
                m = _ASSIGN.match(first[1]) if first and first[0] == "lit" and not first[2] else None
                if m:
                    rest = [("lit", first[1][m.end():], False)] + parts[1:]
                    assigns.append((m.group(1), rest))
                    self.i += 1
                    continue
            if not words and _literal(parts) in _KEYWORDS - {"!"}:
                break
            words.append(parts)
            self.i += 1
        if not assigns and not words and not redirs:
            t = self.peek()
            raise ScriptletError(f"syntax error near {t[1] if t and t[0] == 'op' else 'end'}")
        return ("simple", assigns, words, redirs)


def parse(text: str) -> list:
    """The commands of a scriptlet (ScriptletError if not supported)."""
    return _Parser(_lex(text.replace("\r\n", "\n"))).body(())


# ---------------------------------------------------------------- interpreter


class Scriptlet:
    def __init__(self, text: str, root: Path, emulator: list[str], bindirs: list[str] = (),
                 env: Optional[dict] = None, run: Optional[Callable] = None,
                 windows: bool = False):
        """A scriptlet run in the sysroot root: emulator the command running
        the programs of the target, bindirs the directories (relative to
        the root) of the programs given without path, env the environment
        of the programs (os.environ by default), run a replacement of
        subprocess.run (tests), windows to add .exe to the programs."""
        self.root = Path(root)
        self.real_root = os.path.realpath(self.root)
        self.emulator = list(emulator)
        self.bindirs = list(bindirs)
        self.env = dict(os.environ if env is None else env)
        self.run_process = run or subprocess.run
        self.windows = windows
        self.vars: dict[str, str] = {}
        self.exported: set[str] = set()
        self.scopes: list[dict] = []
        self.funcs: dict[str, list] = {}
        self.positional: list[str] = []
        self.status = 0
        #  the commands which failed (programs and file commands)
        self.failures: list[str] = []
        self.toplevel = parse(text)
        try:
            self._run_body(self.toplevel)
        except _Return:
            pass

    def has(self, name: str) -> bool:
        return name in self.funcs

    def call(self, name: str, args: list[str]) -> int:
        """Runs a function of the scriptlet: its status."""
        try:
            return self._call(name, args)
        except _Exit as e:
            return e.status

    # ------------------------------------------------------------ variables

    def _get(self, name: str) -> Optional[str]:
        if name.isdigit():
            k = int(name)
            return self.positional[k - 1] if 0 < k <= len(self.positional) else ""
        if name == "?":
            return str(self.status)
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        if name in self.vars:
            return self.vars[name]
        return self.env.get(name)

    def _set(self, name: str, value: str, local: bool = False) -> None:
        if local and self.scopes:
            self.scopes[-1][name] = value
            return
        for scope in reversed(self.scopes):
            if name in scope:
                scope[name] = value
                return
        self.vars[name] = value

    # ------------------------------------------------------------ expansion

    def _value(self, spec) -> Optional[str]:
        if isinstance(spec, tuple):
            name, op, default = spec
            v = self._get(name)
            if v is None or (op == ":-" and v == ""):
                return default
            return v
        return self._get(spec)

    def expand(self, parts: list[tuple]) -> list[str]:
        """The fields of a word (word splitting, globs in the sysroot)."""
        fields: list[str] = []
        cur: Optional[str] = None
        pattern = False
        for kind, val, quoted in parts:
            if kind == "var" and val == "@":
                args = list(self.positional)
                if quoted:
                    if not args:
                        continue
                    cur = (cur or "") + args[0]
                    for a in args[1:]:
                        fields.append(cur)
                        cur = a
                    continue
                text = " ".join(args)
            elif kind == "var":
                text = self._value(val) or ""
                if quoted:
                    cur = (cur or "") + text
                    continue
            else:
                if quoted:
                    cur = (cur or "") + val
                    continue
                if any(ch in val for ch in "*?["):
                    pattern = True
                cur = (cur or "") + val
                continue
            #  an unquoted expansion: split on blanks
            pieces = text.split()
            if not pieces:
                continue
            if text[:1].isspace() and cur is not None:
                fields.append(cur)
                cur = None
            cur = (cur or "") + pieces[0]
            for p in pieces[1:]:
                fields.append(cur)
                cur = p
            if text[-1:].isspace():
                fields.append(cur)
                cur = None
        if cur is not None:
            fields.append(cur)
        if pattern:
            out = []
            for f in fields:
                matches = sorted(glob.glob(str(self.path(f))))
                out += [self._chroot(m, f) for m in matches] or [f]
            return out
        return fields

    def concat(self, parts: list[tuple]) -> str:
        """A word as an assignment value: no splitting, no globs."""
        out = []
        for kind, val, _ in parts:
            if kind == "var":
                out.append(" ".join(self.positional) if val == "@" else self._value(val) or "")
            else:
                out.append(val)
        return "".join(out)

    def _chroot(self, match: str, pattern: str) -> str:
        rel = os.path.relpath(match, self.root).replace(os.sep, "/")
        return "/" + rel if pattern.startswith("/") else rel

    # ------------------------------------------------------------ paths

    def path(self, p: str) -> Path:
        """A path of the chroot: in the sysroot."""
        q = os.path.normpath(os.path.join(str(self.root), p.lstrip("/\\")))
        real = os.path.realpath(q)
        if real != self.real_root and not real.startswith(self.real_root + os.sep):
            raise ScriptletError(f"{p}: out of the sysroot")
        return Path(q)

    # ------------------------------------------------------------ execution

    def _run_body(self, body: list) -> int:
        for cmd in body:
            self.status = self._run(cmd)
        return self.status

    def _run(self, cmd: tuple) -> int:
        kind = cmd[0]
        if kind == "simple":
            return self._simple(cmd[1], cmd[2], cmd[3])
        if kind == "func":
            self.funcs[cmd[1]] = cmd[2]
            return 0
        if kind == "group":
            return self._run_body(cmd[1])
        if kind == "not":
            return 0 if self._run(cmd[1]) else 1
        if kind == "andor":
            status = self._run(cmd[1][0][1])
            for op, c in cmd[1][1:]:
                if (op == "&&" and status == 0) or (op == "||" and status != 0):
                    status = self._run(c)
            return status
        if kind == "if":
            for cond, body in cmd[1]:
                if self._run_body(cond) == 0:
                    return self._run_body(body)
            return self._run_body(cmd[2]) if cmd[2] is not None else 0
        raise ScriptletError(f"{kind}: not supported")

    def _call(self, name: str, args: list[str]) -> int:
        saved = self.positional
        self.positional = list(args)
        self.scopes.append({})
        try:
            return self._run_body(self.funcs[name])
        except _Exit:
            raise
        except _Return as e:
            return e.status
        finally:
            self.scopes.pop()
            self.positional = saved

    def _redirections(self, redirs: list) -> tuple:
        stdout = stderr = None
        for fd, op, target in redirs:
            word = self.expand(target)
            dest = word[0] if len(word) == 1 else ""
            if op == ">&" and dest in ("1", "2"):
                if fd == "2" and dest == "1":
                    stderr = subprocess.STDOUT if stdout is None else stdout
                elif fd == "1" and dest == "2":
                    stdout = stderr if stderr is not None else sys.stderr
                continue
            if op in (">", ">>") and dest == "/dev/null":
                if fd == "1":
                    stdout = subprocess.DEVNULL
                elif fd == "2":
                    stderr = subprocess.DEVNULL
                continue
            raise ScriptletError(f"{fd}{op}{dest}: redirection not supported (output to /dev/null only)")
        return stdout, stderr

    def _simple(self, assigns: list, words: list, redirs: list) -> int:
        argv: list[str] = []
        for w in words:
            argv += self.expand(w)
        values = [(name, self.concat(v)) for name, v in assigns]
        if not argv:
            for name, value in values:
                self._set(name, value)
            return 0
        stdout, stderr = self._redirections(redirs)
        name, args = argv[0], argv[1:]
        if name in ("local", "export", "declare", "readonly", "typeset"):
            return self._declare(name, args)
        if name in self.funcs:
            return self._call(name, args)
        if name in ("true", ":"):
            return 0
        if name == "false":
            return 1
        if name == "echo":
            return self._echo(args, stdout)
        if name in ("test", "["):
            if name == "[":
                if not args or args[-1] != "]":
                    raise ScriptletError("[: ] missing")
                args = args[:-1]
            return self._test(args)
        if name in ("return", "exit"):
            status = int(args[0]) if args and args[0].isdigit() else self.status
            raise (_Exit if name == "exit" else _Return)(status)
        base = name.rsplit("/", 1)[-1]
        if base in FILE_COMMANDS and ("/" not in name or
                                      re.match(r"/?(usr/)?bin/[^/]+$", name)):
            return self._file_command(base, args, " ".join(argv))
        return self._program(name, args, values, stdout, stderr)

    def _declare(self, name: str, args: list[str]) -> int:
        for a in args:
            if a.startswith("-"):
                raise ScriptletError(f"{name} {a}: option not supported")
            var, eq, value = a.partition("=")
            if not _NAME.match(var):
                raise ScriptletError(f"{name} {a}: not a variable")
            if name == "local":
                self._set(var, value if eq else "", local=True)
            else:
                if eq:
                    self._set(var, value)
                if name == "export":
                    self.exported.add(var)
        return 0

    def _echo(self, args: list[str], stdout) -> int:
        newline = True
        while args and args[0] in ("-n", "-e", "-E", "-ne", "-en"):
            if "n" in args[0]:
                newline = False
            args = args[1:]
        if stdout is not subprocess.DEVNULL:
            sys.stdout.write(" ".join(args) + ("\n" if newline else ""))
            sys.stdout.flush()
        return 0

    def _test(self, args: list[str]) -> int:
        if args and args[0] == "!":
            return 0 if self._test(args[1:]) else 1
        if not args:
            return 1
        if len(args) == 1:
            return 0 if args[0] else 1
        if len(args) == 2:
            op, x = args
            if op == "-n":
                return 0 if x else 1
            if op == "-z":
                return 0 if not x else 1
            checks = {"-e": os.path.lexists, "-f": os.path.isfile, "-d": os.path.isdir,
                      "-L": os.path.islink, "-h": os.path.islink,
                      "-s": lambda p: os.path.isfile(p) and os.path.getsize(p) > 0,
                      "-r": lambda p: os.access(p, os.R_OK), "-w": lambda p: os.access(p, os.W_OK),
                      "-x": lambda p: os.access(p, os.X_OK)}
            if op in checks:
                return 0 if checks[op](str(self.path(x))) else 1
        if len(args) == 3:
            a, op, b = args
            if op in ("=", "=="):
                return 0 if a == b else 1
            if op == "!=":
                return 0 if a != b else 1
            ints = {"-eq": int.__eq__, "-ne": int.__ne__, "-lt": int.__lt__, "-le": int.__le__,
                    "-gt": int.__gt__, "-ge": int.__ge__}
            if op in ints:
                try:
                    return 0 if ints[op](int(a), int(b)) else 1
                except ValueError:
                    return 2
        raise ScriptletError(f"test {' '.join(args)}: not supported")

    # ------------------------------------------------------------ commands

    def _options(self, cmd: str, args: list[str], allowed: str) -> tuple[set, list[str]]:
        opts: set = set()
        rest = list(args)
        while rest and rest[0].startswith("-") and rest[0] != "-":
            a = rest.pop(0)
            if a == "--":
                break
            for ch in a[1:]:
                if ch not in allowed:
                    raise ScriptletError(f"{cmd} -{ch}: option not supported")
                opts.add(ch)
        return opts, rest

    def _file_command(self, cmd: str, args: list[str], line: str) -> int:
        try:
            getattr(self, f"_cmd_{cmd}")(args)
            return 0
        except ScriptletError:
            raise
        except OSError as e:
            print(f"{line}: {e.strerror or e}", file=sys.stderr)
            self.failures.append(line)
            return 1

    def _cmd_mkdir(self, args: list[str]) -> None:
        opts, rest = self._options("mkdir", args, "pv")
        for d in rest:
            self.path(d).mkdir(parents="p" in opts, exist_ok="p" in opts)

    def _cmd_touch(self, args: list[str]) -> None:
        _, rest = self._options("touch", args, "c")
        for f in rest:
            self.path(f).touch()

    def _cmd_rm(self, args: list[str]) -> None:
        opts, rest = self._options("rm", args, "frRv")
        for f in rest:
            p = self.path(f)
            if p.is_dir() and not p.is_symlink():
                if not opts & {"r", "R"}:
                    raise IsADirectoryError(21, "Is a directory", f)
                shutil.rmtree(p)
            elif os.path.lexists(p):
                p.unlink()
            elif "f" not in opts:
                raise FileNotFoundError(2, "No such file or directory", f)

    def _targets(self, rest: list[str], cmd: str) -> tuple[list[Path], Path]:
        if len(rest) < 2:
            raise ScriptletError(f"{cmd}: missing operand")
        return [self.path(s) for s in rest[:-1]], self.path(rest[-1])

    def _cmd_cp(self, args: list[str]) -> None:
        opts, rest = self._options("cp", args, "frRapPdLv")
        sources, dest = self._targets(rest, "cp")
        into = dest.is_dir()
        if len(sources) > 1 and not into:
            raise NotADirectoryError(20, "Not a directory", rest[-1])
        for s in sources:
            d = dest / s.name if into else dest
            if s.is_dir():
                if not opts & {"r", "R", "a"}:
                    raise IsADirectoryError(21, "Is a directory (no -r)", str(s))
                shutil.copytree(s, d, symlinks=True, dirs_exist_ok=True)
            else:
                if "f" in opts and os.path.lexists(d) and not d.is_dir():
                    d.unlink()
                shutil.copy2(s, d) if opts & {"a", "p"} else shutil.copyfile(s, d)

    def _cmd_mv(self, args: list[str]) -> None:
        _, rest = self._options("mv", args, "fv")
        sources, dest = self._targets(rest, "mv")
        for s in sources:
            shutil.move(str(s), str(dest / s.name if dest.is_dir() else dest))

    def _cmd_ln(self, args: list[str]) -> None:
        opts, rest = self._options("ln", args, "sfnTv")
        if len(rest) != 2:
            raise ScriptletError("ln: two operands expected")
        target, link = rest
        lp = self.path(link)
        if lp.is_dir() and "T" not in opts and "n" not in opts:
            lp = lp / os.path.basename(target)
        if "f" in opts and os.path.lexists(lp):
            lp.unlink()
        if "s" in opts:
            #  checked as a path of the chroot (relative to the link)
            self.path(os.path.join(os.path.dirname(link), target) if not target.startswith("/") else target)
            os.symlink(target, lp)
        else:
            os.link(self.path(target), lp)

    def _cmd_chmod(self, args: list[str]) -> None:
        _, rest = self._options("chmod", args, "Rv")
        if len(rest) < 2:
            raise ScriptletError("chmod: missing operand")
        mode = rest[0]
        for f in rest[1:]:
            p = self.path(f)
            if re.match(r"[0-7]{3,4}$", mode):
                os.chmod(p, int(mode, 8))
                continue
            m = re.match(r"([ugoa]*)([+-])([rwx]+)$", mode)
            if not m:
                raise ScriptletError(f"chmod {mode}: mode not supported")
            who = m.group(1) or "a"
            bits = 0
            for perm, shift in (("r", 2), ("w", 1), ("x", 0)):
                if perm in m.group(3):
                    for w, off in (("u", 6), ("g", 3), ("o", 0)):
                        if w in who or "a" in who:
                            bits |= 1 << (off + shift)
            cur = p.stat().st_mode
            os.chmod(p, cur | bits if m.group(2) == "+" else cur & ~bits)

    def _find_program(self, name: str) -> Optional[Path]:
        candidates = [name] if "/" in name or "\\" in name else [f"{d}/{name}" for d in self.bindirs]
        for c in candidates:
            p = self.path(c)
            for q in [p] + ([p.with_name(p.name + ".exe")] if self.windows and not p.name.lower().endswith(".exe")
                            else []):
                if q.is_file():
                    return q
        return None

    def _program(self, name: str, args: list[str], values: list, stdout, stderr) -> int:
        prog = self._find_program(name)
        if prog is None:
            raise ScriptletError(f"{name}: not a program of the sysroot (command not supported)")
        env = dict(self.env)
        for var in self.exported:
            v = self._get(var)
            if v is not None:
                env[var] = v
        env.update(values)
        line = " ".join([name] + args)
        try:
            res = self.run_process(self.emulator + [str(prog)] + args, cwd=str(self.root), env=env,
                                   stdout=stdout, stderr=stderr)
            status = res.returncode
        except OSError as e:
            print(f"{line}: {e.strerror or e}", file=sys.stderr)
            status = 127
        if status != 0:
            self.failures.append(f"{line} (status {status})")
        return status
