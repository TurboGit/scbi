"""Patches applied in Python as GNU ``patch -p1 < FILE`` did, without the
tool (Windows).

The unified diffs (with the git extended headers: new and deleted files,
renames, copies, modes) and the context diffs are read; the text around
them (mail headers...) is ignored. Each hunk is looked for where the patch
says, then at the nearest offsets (forward first), then with a fuzz of 1
and 2 context lines, as GNU patch does; the hunks that do not apply are
saved in ``<file>.rej`` (in the format of the patch) and the file is kept
as ``<file>.orig`` when the patch did not match exactly (GNU patch's
--backup-if-mismatch). The files are written as new files (renamed over
the old ones): the hard links of the old ones are not changed.

``apply(patch, cwd, strip)`` returns the status of GNU patch (0, 1 some
hunks failed or a file missing, 2 trouble), its output and its errors.
"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

from scbi.errors import strerror

MAX_FUZZ = 2

_UNIFIED = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_CTX_OLD = re.compile(rb"^\*\*\* (\d+)(?:,(\d+))? \*\*\*\*")
_CTX_NEW = re.compile(rb"^--- (\d+)(?:,(\d+))? ----")
_TIMESTAMP = re.compile(rb"\s+\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?(?: [+-]\d{4})?$")


class Reversed(Exception):
    """The first hunk applies reversed: the patch is skipped."""


class Malformed(Exception):
    def __init__(self, lineno: int, line: bytes):
        super().__init__(f"malformed patch at line {lineno}: {_text(line).rstrip(chr(10))}")


def _text(b: bytes) -> str:
    return b.decode("utf-8", "surrogateescape")


@dataclass
class Hunk:
    old_start: int  # 1-based, 0 for an empty old side at the start
    old: list = field(default_factory=list)  # the lines (bytes, with their \n)
    new: list = field(default_factory=list)
    prefix: int = 0  # leading context lines
    suffix: int = 0  # trailing context lines
    raw: bytes = b""  # the text of the hunk in the patch (for the rejects)
    new_start: int = 0


@dataclass
class FilePatch:
    old_name: str | None = None  # None: /dev/null
    new_name: str | None = None
    index_name: str | None = None
    git: bool = False
    git_old: str | None = None
    git_new: str | None = None
    rename: bool = False
    copy: bool = False
    new_mode: int | None = None
    created: bool = False
    deleted: bool = False
    binary: bool = False
    hunks: list = field(default_factory=list)
    header: bytes = b""  # the --- / +++ (*** / ---) lines (for the rejects)
    lineno: int = 0
    context: bool = False


# ------------------------------------------------------------------ parsing

def _name(raw: bytes) -> str | None:
    """The file name of a ---/+++ line (its timestamp removed, git's
    C-quoting undone), None for /dev/null."""
    s = raw.rstrip(b"\r\n")
    if b"\t" in s:
        s = s.split(b"\t", 1)[0]
    else:
        s = _TIMESTAMP.sub(b"", s)
    s = s.strip()
    if s.startswith(b'"') and s.endswith(b'"') and len(s) > 1:
        s = s[1:-1].decode("unicode_escape").encode("latin-1")
    name = _text(s)
    return None if name == "/dev/null" else name


def _counts(lines, i, old_n, new_n, lineno0) -> tuple:
    """The lines of a unified hunk: (old, new, prefix, suffix, next)."""
    old, new = [], []
    kinds = []
    while (old_n > 0 or new_n > 0) and i < len(lines):
        line = lines[i]
        c = line[:1]
        if line in (b"\n", b"\r\n"):
            #  an empty context line (whitespace stripped by a mailer)
            c, line = b" ", b" " + line
        if c == b" ":
            old.append(line[1:])
            new.append(line[1:])
            old_n -= 1
            new_n -= 1
        elif c == b"-":
            old.append(line[1:])
            old_n -= 1
        elif c == b"+":
            new.append(line[1:])
            new_n -= 1
        elif c == b"\\":
            _no_newline(kinds, old, new)
            i += 1
            continue
        else:
            raise Malformed(lineno0 + i + 1, line)
        kinds.append(c)
        i += 1
        if old_n < 0 or new_n < 0:
            raise Malformed(lineno0 + i, line)
    if old_n > 0 and old_n == new_n and i >= len(lines):
        #  cut at the end of the patch (blank lines removed by a mailer):
        #  empty context lines, as GNU patch
        for _ in range(old_n):
            old.append(b"\n")
            new.append(b"\n")
            kinds.append(b" ")
        old_n = new_n = 0
    if old_n > 0 or new_n > 0:
        raise Malformed(lineno0 + i + 1, lines[i] if i < len(lines) else b"")
    #  "\ No newline at end of file" after the last line
    if i < len(lines) and lines[i].startswith(b"\\"):
        _no_newline(kinds, old, new)
        i += 1
    prefix = next((k for k, c in enumerate(kinds) if c != b" "), len(kinds))
    suffix = next((k for k, c in enumerate(reversed(kinds)) if c != b" "), len(kinds))
    return old, new, prefix, suffix, i


def _chop(line: bytes) -> bytes:
    """The line without its newline ("\\ No newline at end of file")."""
    return line[:-1] if line.endswith(b"\n") else line


def _no_newline(kinds, old, new) -> None:
    if not kinds:
        return
    c = kinds[-1]
    if c in (b" ", b"-") and old:
        old[-1] = _chop(old[-1])
    if c in (b" ", b"+") and new:
        new[-1] = _chop(new[-1])


def _context_hunk(lines, i, lineno0) -> tuple:
    """A context hunk at ``***************``: (Hunk, next)."""
    start = i
    i += 1
    m = _CTX_OLD.match(lines[i]) if i < len(lines) else None
    if not m:
        raise Malformed(lineno0 + i + 1, lines[i] if i < len(lines) else b"")
    o1 = int(m.group(1))
    o2 = int(m.group(2)) if m.group(2) else o1
    i += 1
    old_part = []
    while i < len(lines) and not _CTX_NEW.match(lines[i]):
        if lines[i].startswith(b"\\"):
            if old_part:
                old_part[-1] = (old_part[-1][0], _chop(old_part[-1][1]))
            i += 1
            continue
        old_part.append((lines[i][:2], lines[i][2:]))
        i += 1
    if i >= len(lines):
        raise Malformed(lineno0 + i, lines[i - 1])
    m = _CTX_NEW.match(lines[i])
    assert m is not None  # stopped on it
    n1 = int(m.group(1))
    n2 = int(m.group(2)) if m.group(2) else n1
    i += 1
    new_part = []
    expect_new = n2 - n1 + 1 if n1 or n2 else 0
    while i < len(lines) and lines[i][:2] in (b"  ", b"+ ", b"! ", b"- ", b"\\ ") and len(new_part) < expect_new:
        if lines[i].startswith(b"\\"):
            if new_part:
                new_part[-1] = (new_part[-1][0], _chop(new_part[-1][1]))
            i += 1
            continue
        new_part.append((lines[i][:2], lines[i][2:]))
        i += 1
    if i < len(lines) and lines[i].startswith(b"\\"):
        if new_part:
            new_part[-1] = (new_part[-1][0], _chop(new_part[-1][1]))
        i += 1
    if not old_part:
        old_part = [(k, t) for k, t in new_part if k == b"  "]
    if not new_part:
        new_part = [(k, t) for k, t in old_part if k == b"  "]
    old = [t for _, t in old_part]
    new = [t for _, t in new_part]
    #  the context: the "  " lines at both ends of both parts
    def ends(part):
        pre = next((k for k, (c, _) in enumerate(part) if c != b"  "), len(part))
        suf = next((k for k, (c, _) in enumerate(reversed(part)) if c != b"  "), len(part))
        return pre, suf
    op, osf = ends(old_part)
    np_, nsf = ends(new_part)
    h = Hunk(o1 if (o1 or o2) and old else (o1 if o1 else 0), old, new, min(op, np_), min(osf, nsf),
             b"".join(lines[start:i]), n1)
    if not old and o1:
        #  nothing to match: inserted after the line o1
        h.old_start = o1 + 1 if o2 >= o1 and o2 else o1
    return h, i


def parse(data: bytes) -> list[FilePatch]:
    """The files of a patch, raises Malformed."""
    lines = data.splitlines(keepends=True)
    files: list[FilePatch] = []
    cur: FilePatch | None = None
    pending: FilePatch | None = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith(b"diff --git "):
            cur = FilePatch(git=True, lineno=i + 1)
            files.append(cur)
            m = re.match(rb"diff --git (\S+) (\S+)\s*$", line)
            if m:
                cur.git_old, cur.git_new = _text(m.group(1)), _text(m.group(2))
            i += 1
            while i < len(lines) and not lines[i].startswith((b"--- ", b"diff --git ", b"@@ ")):
                h = lines[i].rstrip(b"\r\n")
                if h.startswith(b"new file mode "):
                    cur.created, cur.new_mode = True, int(h.split()[-1], 8)
                elif h.startswith(b"deleted file mode "):
                    cur.deleted = True
                elif h.startswith(b"new mode "):
                    cur.new_mode = int(h.split()[-1], 8)
                elif h.startswith(b"rename from "):
                    cur.rename, cur.git_old = True, "a/" + _text(h[len(b"rename from "):])
                elif h.startswith(b"rename to "):
                    cur.rename, cur.git_new = True, "b/" + _text(h[len(b"rename to "):])
                elif h.startswith(b"copy from "):
                    cur.copy, cur.git_old = True, "a/" + _text(h[len(b"copy from "):])
                elif h.startswith(b"copy to "):
                    cur.copy, cur.git_new = True, "b/" + _text(h[len(b"copy to "):])
                elif h.startswith((b"GIT binary patch", b"Binary files ")):
                    cur.binary = True
                elif not h.startswith((b"index ", b"old mode ", b"similarity index ", b"dissimilarity index ")):
                    break
                i += 1
            continue
        if line.startswith(b"Index: "):
            #  a name for the --- / *** that follows
            pending = FilePatch(index_name=_text(line[len(b"Index: "):].strip()), lineno=i + 1)
            cur = None
            i += 1
            continue
        if line.startswith(b"--- ") and i + 1 < len(lines) and lines[i + 1].startswith(b"+++ "):
            if cur is None or not cur.git or cur.hunks or cur.header:
                cur, pending = pending or FilePatch(lineno=i + 1), None
                files.append(cur)
            cur.old_name, cur.new_name = _name(line[4:]), _name(lines[i + 1][4:])
            cur.header = line + lines[i + 1]
            i += 2
            while i < len(lines) and (m := _UNIFIED.match(lines[i])):
                o1, o2 = int(m.group(1)), int(m.group(2)) if m.group(2) is not None else 1
                n1, n2 = int(m.group(3)), int(m.group(4)) if m.group(4) is not None else 1
                start = i
                old, new, pre, suf, i = _counts(lines, i + 1, o2, n2, 0)
                h = Hunk(o1 if o2 else o1 + 1, old, new, pre, suf, b"".join(lines[start:i]), n1)
                cur.hunks.append(h)
            cur = cur if cur.git and not cur.hunks else None
            continue
        if (line.startswith(b"*** ") and i + 1 < len(lines) and lines[i + 1].startswith(b"--- ")
                and not _CTX_OLD.match(line)):
            cur, pending = pending or FilePatch(lineno=i + 1), None
            cur.context = True
            files.append(cur)
            cur.old_name, cur.new_name = _name(line[4:]), _name(lines[i + 1][4:])
            cur.header = line + lines[i + 1]
            i += 2
            while i < len(lines) and lines[i].startswith(b"***************"):
                h, i = _context_hunk(lines, i, 0)
                cur.hunks.append(h)
            cur = None
            continue
        i += 1
    return files


# ----------------------------------------------------------------- applying

def _strip(name: str | None, strip: int) -> str | None:
    """-pN: the N first components removed (None when it has fewer)."""
    if name is None:
        return None
    parts = name.split("/")
    #  a//b: the empty components are separators too
    k, n = 0, 0
    while n < strip:
        if "/" not in name[k:]:
            return None
        k = name.index("/", k) + 1
        while name[k:k + 1] == "/":
            k += 1
        n += 1
    del parts
    return name[k:]


def _best(names: list[str]) -> str:
    """GNU patch's choice: the fewest components, the shortest base name,
    the shortest name."""
    return min(names, key=lambda n: (n.count("/"), len(n.rsplit("/", 1)[-1]), len(n)))


def _locate(lines: list, h: Hunk, first_guess: int, last_frozen: int, fuzz: int) -> int | None:
    """The 0-based line where ``h`` matches with ``fuzz`` (GNU patch's
    locate_hunk), None when it does not."""
    pat = h.old
    n = len(lines)
    context = max(h.prefix, h.suffix)
    if fuzz > context and fuzz:
        return None
    prefix_fuzz = fuzz + h.prefix - context
    suffix_fuzz = fuzz + h.suffix - context
    max_pos = n - first_guess - len(pat)
    max_neg = first_guess - last_frozen
    if prefix_fuzz < 0 and h.old_start <= 1:
        #  only at the start of the file
        if suffix_fuzz < 0 and len(pat) != n:
            return None
        first_guess, max_pos, max_neg = 0, 0, 0
    elif suffix_fuzz < 0:
        #  only at the end of the file
        first_guess = n - len(pat)
        max_pos, max_neg = 0, 0
    prefix_fuzz = max(prefix_fuzz, 0)
    suffix_fuzz = max(suffix_fuzz, 0)
    body = pat[prefix_fuzz:len(pat) - suffix_fuzz]

    def match(pos: int) -> bool:
        if pos < last_frozen or pos < 0 or pos + len(pat) > n:
            return False
        p = pos + prefix_fuzz
        return lines[p:p + len(body)] == body

    if not pat:
        return min(max(first_guess, last_frozen), n)
    if match(first_guess):
        return first_guess
    for off in range(1, max(max_pos, max_neg, 0) + 1):
        if off <= max_pos and match(first_guess + off):
            return first_guess + off
        if off <= max_neg and match(first_guess - off):
            return first_guess - off
    return None


def _apply_hunks(lines: list, hunks: list, out: list) -> tuple[list, list, bool]:
    """(the new lines, the hunks failed, whether the patch matched
    exactly)."""
    result, failed = [], []
    exact = True
    last_frozen = 0  # the lines before it are written
    in_offset = 0
    for n, h in enumerate(hunks, 1):
        first_guess = max(h.old_start - 1, 0) + in_offset
        where, used = None, 0
        for fuzz in range(MAX_FUZZ + 1):
            where = _locate(lines, h, first_guess, last_frozen, fuzz)
            if where is not None:
                used = fuzz
                break
        if where is None and n == 1 and h.old != h.new:
            #  the patch already applied (or reversed): skipped, as patch
            #  does without a terminal to ask
            rev = Hunk(h.new_start or h.old_start, h.new, h.old, h.prefix, h.suffix)
            if _locate(lines, rev, max(rev.old_start - 1, 0), 0, 0) is not None:
                raise Reversed()
        if where is None:
            failed.append(h)
            exact = False
            out.append(f"Hunk #{n} FAILED at {max(h.old_start, 1) + in_offset if h.old_start else 1}.\n")
            continue
        offset = where - max(h.old_start - 1, 0)
        if used or offset:
            exact = False
            msg = f"Hunk #{n} succeeded at {where + 1}"
            if used:
                msg += f" with fuzz {used}"
            if offset:
                msg += f" (offset {offset} line{'s' if abs(offset) != 1 else ''})"
            out.append(msg + ".\n")
        in_offset = offset
        context = max(h.prefix, h.suffix)
        pf = max(used + h.prefix - context, 0) if used else 0
        sf = max(used + h.suffix - context, 0) if used else 0
        result += lines[last_frozen:where + pf]
        result += h.new[pf:len(h.new) - sf]
        last_frozen = where + len(h.old) - sf
    result += lines[last_frozen:]
    return result, failed, exact


def _write(path: str, data: bytes, mode: int | None) -> None:
    """A new file renamed over ``path`` (its hard links not changed)."""
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, f".{os.path.basename(path)}.scbi-patch")
    with open(tmp, "wb") as f:
        f.write(data)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def apply(data: bytes, cwd: str = ".", strip: int = 1) -> tuple[int, str, str]:
    """``patch -pSTRIP < DATA`` in ``cwd``: (status, output, errors)."""
    out: list[str] = []
    try:
        files = parse(data)
    except Malformed as e:
        return 2, "", f"patch: **** {e}\n"
    if not files:
        return 2, "", "patch: **** Only garbage was found in the patch input.\n"
    status = 0

    def path(name):
        return os.path.join(cwd, name)

    for fp in files:
        if fp.git:
            #  the names of the ---/+++ lines, else of the git headers
            if fp.header:
                old, new = _strip(fp.old_name, strip), _strip(fp.new_name, strip)
            else:
                old = None if fp.created else _strip(fp.git_old, strip)
                new = None if fp.deleted else _strip(fp.git_new, strip)
            target = new if new is not None else old
            source = old if old is not None else target
            if not fp.created and fp.hunks and not os.path.isfile(path(source)):
                #  as GNU patch: nothing to patch (no reject file)
                out.append(f"can't find file to patch at input line {fp.lineno}\n"
                           "No file to patch.  Skipping patch.\n")
                n = len(fp.hunks)
                out.append(f"{n} out of {n} hunk{'s' if n != 1 else ''} ignored\n")
                status = max(status, 1)
                continue
        else:
            old, new = _strip(fp.old_name, strip), _strip(fp.new_name, strip)
            idx = _strip(fp.index_name, strip) if fp.index_name else None
            creating = fp.old_name is None or all(h.old_start <= 1 and not h.old for h in fp.hunks)
            names = [n for n in (old, new, idx) if n]
            existing = [n for n in names if os.path.isfile(path(n))]
            if existing:
                target = _best(existing)
            elif creating and new:
                target = new
            elif names and not fp.hunks:
                target = _best(names)
            else:
                out.append(f"can't find file to patch at input line {fp.lineno}\n"
                           "No file to patch.  Skipping patch.\n")
                n = len(fp.hunks)
                out.append(f"{n} out of {n} hunk{'s' if n != 1 else ''} ignored\n")
                status = max(status, 1)
                continue
            source = target
            fp.deleted = fp.deleted or fp.new_name is None
        if fp.binary:
            out.append(f"File {target}: git binary diffs are not supported.\n")
            status = max(status, 1)
            continue
        verb = "patching"
        if fp.rename and source != target:
            out.append(f"patching file {target} (renamed from {source})\n")
        elif fp.copy and source != target:
            out.append(f"patching file {target} (copied from {source})\n")
        else:
            out.append(f"{verb} file {target}\n")
        spath = path(source)
        try:
            exists = os.path.isfile(spath)
            content = Path(spath).read_bytes() if exists else b""
            st = os.stat(spath) if exists else None
        except OSError as e:
            out.append(f"can't open {source}: {strerror(e)}\n")
            status = max(status, 1)
            continue
        if fp.created and exists and content and fp.hunks:
            #  already there: the hunks fail (as patch, no -f)
            pass
        lines = content.splitlines(keepends=True)
        try:
            new_lines, failed, exact = _apply_hunks(lines, fp.hunks, out)
        except Reversed:
            n = len(fp.hunks)
            out.append("Reversed (or previously applied) patch detected!  Skipping patch.\n"
                       f"{n} out of {n} hunk{'s' if n != 1 else ''} ignored -- saving rejects to file {target}.rej\n")
            with open(path(target) + ".rej", "wb") as f:
                f.write(_reject_header(fp, strip) + b"".join(h.raw for h in fp.hunks))
            status = max(status, 1)
            continue
        mode = fp.new_mode & 0o7777 if fp.new_mode is not None else (
            stat.S_IMODE(st.st_mode) if st is not None else None)
        tpath = path(target)
        if failed:
            status = max(status, 1)
            n = len(fp.hunks)
            out.append(f"{len(failed)} out of {n} hunk{'s' if n != 1 else ''} FAILED -- "
                       f"saving rejects to file {target}.rej\n")
            with open(tpath + ".rej", "wb") as f:
                f.write(_reject_header(fp, strip) + b"".join(h.raw for h in failed))
        if not exact and exists:
            _write(tpath + ".orig", content, stat.S_IMODE(st.st_mode) if st else None)
        result = b"".join(new_lines)
        if fp.deleted and not result:
            if exists:
                os.unlink(spath)
                _prune(os.path.dirname(spath), cwd)
            continue
        _write(tpath, result, mode)
        if fp.rename and source != target and exists:
            os.unlink(spath)
            _prune(os.path.dirname(spath), cwd)
    return status, "".join(out), ""


def _reject_header(fp: FilePatch, strip: int) -> bytes:
    """The two header lines of the rejects, as GNU patch writes them: the
    names stripped (-p), their timestamps kept."""
    out = []
    for line in fp.header.splitlines(keepends=True)[:2]:
        tag, rest = line[:4], line[4:]
        raw = rest.split(b"\t", 1)[0].rstrip(b"\r\n") if b"\t" in rest else _TIMESTAMP.sub(b"", rest.rstrip(b"\r\n"))
        tail = rest[len(raw):]
        name = _name(raw)
        stripped = _strip(name, strip) if name is not None else None
        out.append(tag + (stripped.encode("utf-8", "surrogateescape") if stripped is not None else raw) + tail)
    return b"".join(out)


def _prune(d: str, cwd: str) -> None:
    """The directories left empty by a deleted file removed (as GNU
    patch)."""
    root = os.path.abspath(cwd)
    d = os.path.abspath(d)
    while d.startswith(root + os.sep):
        try:
            os.rmdir(d)
        except OSError:
            return
        d = os.path.dirname(d)
