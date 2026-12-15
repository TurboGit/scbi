"""Helpers reproducing Bash semantics the reference implementation relies on.

The Python port must behave exactly like the Bash driver (same output, same
plan resolution). Some results depend on Bash details such as word
splitting, ``read`` field assignment or the iteration order of associative
arrays; they are gathered here.
"""

from __future__ import annotations

import glob as _glob
import os
import sys

_IFS_WS = " \t\n"


def words(value: str) -> list[str]:
    """Word splitting of an unquoted expansion with the default IFS.

    Pathname expansion is not reproduced: SCBI values never contain glob
    characters meant to match files at these places.
    """
    return value.split()


class ShellSyntaxError(ValueError):
    pass


GLOB_CHARS = frozenset("*?[")


def glob_in(pattern: str, root_dir=None) -> list[str]:
    """``glob.glob(pattern, root_dir=root_dir)`` (root_dir is Python 3.10+):
    a relative pattern is matched in ``root_dir`` (None: the current
    directory) and the matches are relative to it."""
    if root_dir is None or os.path.isabs(pattern):
        return _slashes(_glob.glob(pattern))
    root = os.fspath(root_dir)
    prefix = len(os.path.join(root, ""))
    return _slashes([m[prefix:] for m in _glob.glob(os.path.join(_glob.escape(root), pattern))])


def _slashes(paths: list[str]) -> list[str]:
    """Windows (a Windows Python): the matches with / separators, as the
    bash of MSYS2 gives them (d/e for d/*, not d\\e)."""
    if sys.platform != "win32":
        return paths
    return [p.replace("\\", "/") for p in paths]


def shell_words(text: str) -> list[str]:
    """Split a simple command line into words, with quote removal.

    Parameter expansions (``$VAR``, ``${VAR}``) and command substitutions
    (``$(...)``) are kept verbatim inside their word, to be expanded later:
    a ``$(...)`` with spaces stays a single word. A ``$`` inside single
    quotes (literal in Bash) cannot be represented and is an error.
    """
    return [w for w, _ in shell_words_glob(text)]


def shell_words_glob(text: str) -> list[tuple[str, bool]]:
    """Like :func:`shell_words`, with for each word whether it contains an
    unquoted glob character (so it is subject to pathname expansion)."""
    words: list[tuple[str, bool]] = []
    cur: list[str] = []
    glob = False
    in_word = False
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\n":
            if in_word:
                words.append(("".join(cur), glob))
                cur, glob, in_word = [], False, False
            i += 1
            continue
        in_word = True
        if c == "\\" and i + 1 < n:
            cur.append(text[i + 1])
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                raise ShellSyntaxError(f"unterminated quote: {text}")
            if "$" in text[i + 1 : j]:
                raise ShellSyntaxError(f"'$' in single quotes: {text}")
            cur.append(text[i + 1 : j])
            i = j + 1
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n and text[j + 1] in '"\\$`':
                    cur.append(text[j + 1])
                    j += 2
                    continue
                cur.append(text[j])
                j += 1
            if j >= n:
                raise ShellSyntaxError(f"unterminated quote: {text}")
            i = j + 1
        elif c == "$" and text[i + 1 : i + 2] == "(":
            depth, j = 0, i + 1
            while j < n:
                if text[j] == "(":
                    depth += 1
                elif text[j] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j >= n:
                raise ShellSyntaxError(f"unterminated $(: {text}")
            cur.append(text[i : j + 1])
            i = j + 1
        else:
            if c in GLOB_CHARS:
                glob = True
            cur.append(c)
            i += 1
    if in_word:
        words.append(("".join(cur), glob))
    return words


def ifs_split(value: str, sep: str) -> list[str]:
    """Word splitting with IFS set to a single non-whitespace character.

    Consecutive separators give empty fields, a trailing separator does not
    create a final empty field and an empty string gives no field.
    """
    if value == "":
        return []
    fields = value.split(sep)
    if fields[-1] == "":
        fields.pop()
    return fields


def read_fields(line: str, count: int) -> list[str]:
    """Fields assigned by ``read -r v1 ... vN`` for one input line.

    Words are separated by IFS whitespace; the last variable receives the
    rest of the line (inner whitespace preserved, trailing one removed).
    Missing fields are empty strings.
    """
    rest = line.strip(_IFS_WS)
    fields: list[str] = []
    for _ in range(count - 1):
        if not rest:
            break
        i = 0
        while i < len(rest) and rest[i] not in _IFS_WS:
            i += 1
        fields.append(rest[:i])
        rest = rest[i:].lstrip(_IFS_WS)
    if rest:
        fields.append(rest)
    return fields + [""] * (count - len(fields))


def read_lines(text: str) -> list[str]:
    """Lines seen by ``while read ...; done < file``.

    A last line without a terminating newline is not seen by the loop body
    (``read`` returns a non-zero status for it).
    """
    lines = text.split("\n")
    #  text ending with "\n" gives a final empty element; otherwise the
    #  last element is an unterminated line, also dropped.
    return lines[:-1]



def read_lines_escaped(text: str) -> list[str]:
    """Values of ``line`` seen by ``while read line; ...; done < file``
    (no ``-r``): a backslash-newline joins lines, a backslash quotes the
    next character (removed), unquoted IFS whitespace is trimmed at both
    ends. A last line without a terminating newline is not seen."""
    result: list[str] = []
    chars: list[tuple[str, bool]] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n:
            if text[i + 1] != "\n":
                chars.append((text[i + 1], True))
            i += 2
            continue
        if c == "\\":
            i += 1
            continue
        if c == "\n":
            start, end = 0, len(chars)
            while start < end and not chars[start][1] and chars[start][0] in _IFS_WS:
                start += 1
            while end > start and not chars[end - 1][1] and chars[end - 1][0] in _IFS_WS:
                end -= 1
            result.append("".join(ch for ch, _ in chars[start:end]))
            chars = []
        else:
            chars.append((c, False))
        i += 1
    return result

_ASSOC_BUCKETS = 1024


def _bash_hash(key: str) -> int:
    #  FNV-1 as implemented by hash_string() in Bash hashlib.c
    h = 2166136261
    for c in key.encode():
        h = (h * 16777619) & 0xFFFFFFFF
        h ^= c
    return h


def assoc_keys(keys) -> list[str]:
    """Order of ``${!A[@]}`` for a Bash associative array.

    ``keys`` are given in insertion order. Bash stores them in a hash table
    of 1024 buckets, newest entry first in each bucket, and iterates over
    the buckets in order. (Tables are never large enough here to be
    rehashed.)
    """
    buckets: dict[int, list[str]] = {}
    seen: set[str] = set()
    for k in keys:
        if k in seen:
            continue
        seen.add(k)
        buckets.setdefault(_bash_hash(k) & (_ASSOC_BUCKETS - 1), []).insert(0, k)
    return [k for b in sorted(buckets) for k in buckets[b]]


def _collate_locale(env) -> str:
    """The locale of the collation of ``sort`` (LC_ALL, LC_COLLATE then
    LANG)."""
    for name in ("LC_ALL", "LC_COLLATE", "LANG"):
        if env.get(name):
            return env[name]
    return "C"


def _byte_key(line: str) -> bytes:
    return line.encode("utf-8", "surrogateescape")


def sort_lines(lines, env=None, unique: bool = False) -> list[str]:
    """The lines (without their newline) in the order of ``sort`` (``sort |
    uniq`` with ``unique``) run with the environment ``env`` (default: the
    one of the process): the collation of its locale, the lines collating
    equal ordered by their bytes, byte order in the C locale or when the
    locale is not available (as sort)."""
    import locale

    lines = list(lines)
    name = _collate_locale(os.environ if env is None else env)
    result = None
    if name not in ("C", "POSIX"):
        saved = locale.setlocale(locale.LC_COLLATE)
        try:
            locale.setlocale(locale.LC_COLLATE, name)
            result = sorted(lines, key=lambda s: (locale.strxfrm(s), _byte_key(s)))
        except (locale.Error, ValueError, UnicodeError):
            #  locale not available, a line not encodable (lone surrogate)
            result = None
        finally:
            locale.setlocale(locale.LC_COLLATE, saved)
    if result is None:
        result = sorted(lines, key=_byte_key)
    if unique:
        #  uniq: the adjacent equal lines
        result = [s for i, s in enumerate(result) if i == 0 or s != result[i - 1]]
    return result
