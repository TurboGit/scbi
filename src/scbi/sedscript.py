"""The sed scripts of the built-in ``sed`` of the command language (GNU
sed semantics, without the tool): one or more commands separated by ``;``
or new lines, each with an optional address (a line number, ``$`` the last
line, ``/REGEX/`` the lines matching it, ``I`` after it: case
insensitive):

- ``s/REGEX/REPLACEMENT/FLAGS``: any delimiter (``s,a,b,``), FLAGS ``g``
  (all), ``N`` (the Nth match, ``Ng`` the Nth and the next ones), ``I``
  (case insensitive); REPLACEMENT with ``&`` (the match), ``\\1``...``\\9``,
  ``\\n``, ``\\t``;
- ``d``: the line deleted;
- ``a TEXT``, ``i TEXT``, ``c TEXT`` (or ``a\\TEXT``): TEXT appended after,
  inserted before, or replacing the line (``\\n`` a new line).

REGEX is a basic regular expression (BRE) with the GNU extensions:
``\\( \\) \\{ \\} \\+ \\? \\|`` special, ``( ) { } + ? |`` literal,
``[[:space:]]``... classes, ``\\n \\t \\w \\s \\< \\>``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


class SedError(Exception):
    pass


_CLASSES = {
    "alpha": "a-zA-Z", "digit": "0-9", "alnum": "a-zA-Z0-9", "upper": "A-Z", "lower": "a-z",
    "space": " \\t\\n\\r\\f\\v", "blank": " \\t", "xdigit": "0-9A-Fa-f",
    "punct": re.escape("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"), "cntrl": "\\x00-\\x1f\\x7f",
    "print": "\\x20-\\x7e", "graph": "\\x21-\\x7e",
}


def _bracket(pat: str, i: int) -> tuple[str, int]:
    """The bracket expression at ``pat[i] == "["`` as a Python one, and the
    index after it."""
    j = i + 1
    out = "["
    if j < len(pat) and pat[j] == "^":
        out += "^"
        j += 1
    first = True
    while j < len(pat):
        c = pat[j]
        if c == "]" and not first:
            return out + "]", j + 1
        first = False
        if pat.startswith("[:", j):
            end = pat.find(":]", j + 2)
            if end < 0:
                raise SedError(f"unterminated character class in '{pat}'")
            name = pat[j + 2:end]
            if name not in _CLASSES:
                raise SedError(f"invalid character class '{name}'")
            out += _CLASSES[name]
            j = end + 2
            continue
        #  a backslash is literal in a bracket expression
        out += "\\\\" if c == "\\" else ("\\" + c if c in "[]^" else c)
        j += 1
    raise SedError(f"unterminated [ in '{pat}'")


def bre(pat: str) -> str:
    """A GNU basic regular expression as a Python one."""
    out: list[str] = []
    i, start = 0, True  # start: * is literal, ^ an anchor
    n = len(pat)
    while i < n:
        c = pat[i]
        if c == "\\" and i + 1 < n:
            d = pat[i + 1]
            i += 2
            if d in "(|":
                out.append(d)
                start = True
                continue
            if d in "){}+?":
                out.append(d)
            elif d == "n":
                out.append("\\n")
            elif d == "t":
                out.append("\\t")
            elif d in "<>":
                out.append("\\b")
            elif d in "wWsSb" or d.isdigit():
                out.append("\\" + d)
            elif d == "`":
                out.append("\\A")
            elif d == "'":
                out.append("\\Z")
            else:
                out.append(re.escape(d))
            start = False
            continue
        if c == "[":
            text, i = _bracket(pat, i)
            out.append(text)
            start = False
            continue
        if c == "^" and start:
            out.append("^")
            i += 1
            continue
        if c == "$":
            rest = pat[i + 1:]
            out.append("$" if rest in ("",) or rest.startswith(("\\)", "\\|")) else "\\$")
        elif c == "*" and start:
            out.append("\\*")
        elif c == "*" or c == ".":
            out.append(c)
        else:
            out.append(re.escape(c))
        start = False
        i += 1
    return "".join(out)


@dataclass
class Command:
    kind: str  # s d a i c
    address: int | str | re.Pattern[str] | None = None  # None, int, "$", compiled regex
    regex: object = None
    replacement: list = field(default_factory=list)  # str or int (group)
    count: int = 0  # the Nth match (0: the first, or all with g)
    every: bool = False  # g
    text: str = ""


def _until(script: str, i: int, delim: str, what: str = "unterminated `s' command") -> tuple[str, int]:
    """The text up to the unescaped ``delim`` (``\\delim``: the delimiter
    itself, kept escaped as ``\\\\<delim>`` marker), the index after it."""
    out = []
    while i < len(script):
        c = script[i]
        if c == "\\" and i + 1 < len(script):
            nxt = script[i + 1]
            out.append("\x00" + nxt if nxt == delim else c + nxt)
            i += 2
            continue
        if c == delim:
            return "".join(out), i + 1
        if c == "\n":
            break
        out.append(c)
        i += 1
    raise SedError(what)


def _regex(text: str, delim: str, icase: bool):
    """A compiled BRE; ``\\<delim>`` (marked) is the delimiter, literal."""
    parts = text.split("\x00")
    conv = bre(parts[0]) + "".join(re.escape(p[:1]) + bre(p[1:]) for p in parts[1:])
    try:
        return re.compile(conv, re.IGNORECASE if icase else 0)
    except re.error as e:
        raise SedError(f"invalid regex '{text.replace(chr(0), chr(92))}': {e}") from None


def _replacement(text: str) -> list:
    out: list = []
    lit = []
    i = 0
    while i < len(text):
        c = text[i]
        if c == "\x00":
            lit.append(text[i + 1])
            i += 2
            continue
        if c == "&":
            out += ["".join(lit), 0]
            lit = []
        elif c == "\\" and i + 1 < len(text):
            d = text[i + 1]
            i += 1
            if d.isdigit():
                out += ["".join(lit), int(d)]
                lit = []
            else:
                lit.append({"n": "\n", "t": "\t"}.get(d, d))
        else:
            lit.append(c)
        i += 1
    out.append("".join(lit))
    return [p for p in out if p != ""]


def _text(script: str, i: int) -> tuple[str, int]:
    """The text of a/i/c: to the end of the line (one-liner, a\\TEXT too),
    escapes processed."""
    if script[i:i + 1] == "\\":
        i += 1
        if script[i:i + 1] == "\n":
            i += 1
    else:
        while i < len(script) and script[i] in " \t":
            i += 1
    out = []
    while i < len(script) and script[i] != "\n":
        c = script[i]
        if c == "\\" and i + 1 < len(script):
            d = script[i + 1]
            if d == "\n":
                out.append("\n")
            else:
                out.append({"n": "\n", "t": "\t"}.get(d, d))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out), i


def parse(script: str) -> list[Command]:
    cmds: list[Command] = []
    i, n = 0, len(script)
    while i < n:
        c = script[i]
        if c in " \t\n;":
            i += 1
            continue
        address = None
        if c.isdigit():
            j = i
            while j < n and script[j].isdigit():
                j += 1
            address, i = int(script[i:j]), j
        elif c == "$":
            address, i = "$", i + 1
        elif c == "/" or c == "\\":
            delim = "/"
            if c == "\\":
                delim, i = script[i + 1:i + 2], i + 1
            text, i = _until(script, i + 1, delim, "unterminated address regex")
            icase = script[i:i + 1] == "I"
            if icase:
                i += 1
            address = _regex(text, delim, icase)
        while i < n and script[i] in " \t":
            i += 1
        if i >= n:
            raise SedError("missing command")
        k = script[i]
        i += 1
        if k == "s":
            if i >= n:
                raise SedError("unterminated `s' command")
            delim = script[i]
            pat, i = _until(script, i + 1, delim)
            rep, i = _until(script, i, delim)
            flags = ""
            while i < n and script[i] not in ";\n} \t":
                flags += script[i]
                i += 1
            m = re.fullmatch(r"(?:([gIi])|(\d+))*", flags)
            if not m:
                raise SedError(f"unknown option to `s': '{flags}'")
            num = re.search(r"\d+", flags)
            cmds.append(Command("s", address, _regex(pat, delim, "I" in flags or "i" in flags),
                                _replacement(rep), int(num.group()) if num else 0, "g" in flags))
        elif k == "d":
            cmds.append(Command("d", address))
        elif k in "aic":
            text, i = _text(script, i)
            cmds.append(Command(k, address, text=text))
        else:
            raise SedError(f"unknown command: `{k}' (s, d, a, i, c supported)")
    if not cmds:
        raise SedError("no command")
    return cmds


def _matches(regex, line: str):
    """The matches of ``regex`` in ``line`` as sed finds them: no empty
    match right after a match."""
    pos, last_end = 0, -1
    while pos <= len(line):
        m = regex.search(line, pos)
        if m is None:
            return
        if m.start() == m.end() == last_end:
            #  empty, just after the previous match: the next position
            pos = m.start() + 1
            continue
        yield m
        last_end = m.end()
        pos = m.end() if m.end() > m.start() else m.end() + 1


def _substitute(cmd: Command, line: str) -> str:
    out, pos, k = [], 0, 0
    for m in _matches(cmd.regex, line):
        k += 1
        if cmd.count:
            hit = k == cmd.count or (cmd.every and k > cmd.count)
        else:
            hit = cmd.every or k == 1
        if not hit:
            if not cmd.every and k > max(cmd.count, 1):
                break
            continue
        out.append(line[pos:m.start()])
        out.append("".join(p if isinstance(p, str) else (m.group(p) or "") for p in cmd.replacement))
        pos = m.end()
    if pos == 0 and not out:
        return line
    out.append(line[pos:])
    return "".join(out)


def run(cmds: list[Command], text: str) -> str:
    """The text edited by the commands (line by line, as sed)."""
    final_nl = text.endswith("\n")
    lines = text.split("\n")
    if final_nl:
        lines.pop()
    out: list[str] = []
    last = len(lines)
    for no, line in enumerate(lines, 1):
        before, after, deleted = [], [], False
        for cmd in cmds:
            a = cmd.address
            if a is not None:
                if isinstance(a, int):
                    if no != a:
                        continue
                elif isinstance(a, str):  # "$"
                    if no != last:
                        continue
                elif not a.search(line):
                    continue
            if cmd.kind == "s":
                line = _substitute(cmd, line)
            elif cmd.kind == "d":
                deleted = True
                break
            elif cmd.kind == "i":
                before.append(cmd.text)
            elif cmd.kind == "a":
                after.append(cmd.text)
            elif cmd.kind == "c":
                before.append(cmd.text)
                deleted = True
                break
        out += [t + "\n" for t in before]
        if not deleted:
            #  the last line without its new line (missing in the file),
            #  unless text is appended after it
            bare = no == last and not final_nl and not after
            out.append(line if bare else line + "\n")
        out += [t + "\n" for t in after]
    return "".join(out)
