"""The file commands the driver used to run (coreutils mv, ln -s, rmdir -p,
mkdir -p, md5sum..., find -delete, grep) done in Python: the same effect and
the same messages, without a process nor the tools (Windows).

The functions return the status of the command and its messages (the
lines it wrote to stderr, newline-terminated): the callers write them where
the output of the command went.
"""

from __future__ import annotations

import errno
import fnmatch
import hashlib
import os
import re
import shutil
import time

from scbi.errors import strerror
from scbi.hooks.sandbox import make_link


def _join(cwd: str | None, path: str) -> str:
    return os.path.join(cwd, path) if cwd else path


def _strerror(e: OSError) -> str:
    return strerror(e)


def mv(sources: list[str], dest: str, cwd: str | None = None) -> tuple[int, str]:
    """``mv SOURCES... DEST``: into DEST when it is a directory (several
    sources need one), else renamed DEST; a symbolic link is moved, not
    followed. A missing source is reported, the others are moved."""
    ddest = _join(cwd, dest)
    into = os.path.isdir(ddest)
    if len(sources) > 1 and not into:
        return 1, f"mv: target '{dest}': Not a directory\n"
    status, msgs = 0, []
    for src in sources:
        dsrc = _join(cwd, src)
        if not os.path.lexists(dsrc):
            msgs.append(f"mv: cannot stat '{src}': No such file or directory\n")
            status = 1
            continue
        name = os.path.basename(src.rstrip("/")) if into else ""
        #  as mv writes it (/ on Windows too)
        target = f"{dest.rstrip('/')}/{name}" if into else dest
        dtarget = _join(cwd, target)
        try:
            try:
                os.replace(dsrc, dtarget)
            except OSError as e:
                if e.errno != errno.EXDEV:
                    raise
                #  another file system: copied then removed
                shutil.move(dsrc, dtarget)
        except OSError as e:
            msgs.append(f"mv: cannot move '{src}' to '{target}': {_strerror(e)}\n")
            status = 1
    return status, "".join(msgs)


def ln_s(target: str, name: str, cwd: str | None = None) -> tuple[int, str]:
    """``ln -s TARGET NAME``: in NAME when it is a directory (the link
    named as TARGET)."""
    dname = _join(cwd, name)
    if os.path.isdir(dname):
        name = os.path.join(name, os.path.basename(target.rstrip("/")))
        dname = _join(cwd, name)
    try:
        make_link(target, dname)
    except OSError as e:
        return 1, f"ln: failed to create symbolic link '{name}': {_strerror(e)}\n"
    return 0, ""


def rmdir_parents(path: str) -> None:
    """``rmdir --ignore-fail-on-non-empty --parents PATH`` with its errors
    discarded: PATH then each parent of the path (as written) up to the
    first one not removed."""
    p = path.rstrip("/") or path
    while True:
        try:
            os.rmdir(p)
        except OSError:
            return
        i = max(p.rfind("/"), p.rfind(os.sep))
        if i < 0:
            return
        p = p[:i].rstrip("/" + os.sep) or p[:i + 1]


def mkdir_p(path: str, cwd: str | None = None) -> tuple[int, str]:
    """``mkdir -p PATH``."""
    try:
        os.makedirs(_join(cwd, path), exist_ok=True)
    except OSError as e:
        return 1, f"mkdir: cannot create directory '{path}': {_strerror(e)}\n"
    return 0, ""


def checksum(algo: str, names: list[str], cwd: str | None = None) -> tuple[int, str, str]:
    """``md5sum`` / ``sha1sum`` / ``sha256sum`` (``algo``: md5, sha1,
    sha256) of the files NAMES: (status, output, errors)."""
    tool = f"{algo}sum"
    status, out, err = 0, [], []
    for name in names:
        h = hashlib.new(algo)
        try:
            with open(_join(cwd, name), "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
        except OSError as e:
            err.append(f"{tool}: {name}: {_strerror(e)}\n")
            status = 1
            continue
        if "\\" in name or "\n" in name:
            #  the name escaped, the line starts with a backslash
            out.append("\\" + h.hexdigest() + "  " + name.replace("\\", "\\\\").replace("\n", "\\n") + "\n")
        else:
            out.append(f"{h.hexdigest()}  {name}\n")
    return status, "".join(out), "".join(err)


def _old(st: os.stat_result, now: float, days: int) -> bool:
    """find -ctime +DAYS: changed more than DAYS whole days ago."""
    return int((now - st.st_ctime) // 86400) > days


def find_delete_old(root: str, days: str, now: float | None = None) -> None:
    """``find ROOT -name '*.log' -ctime +DAYS -delete`` then ``find ROOT
    -ctime +DAYS -empty -type d -delete``, the errors discarded: depth
    first (-delete), the symbolic links not followed, each entry checked
    when visited."""
    try:
        ndays = int(days)
    except ValueError:
        return
    #  two find processes: the second one starts after the first one's
    #  deletions, which change the ctime of their directories
    now1 = time.time() if now is None else now

    def entries():
        """(path, is a directory) depth first, ROOT last."""
        for dirpath, dirnames, filenames in os.walk(root, topdown=False):
            for name in filenames:
                yield os.path.join(dirpath, name), False
            for name in dirnames:
                p = os.path.join(dirpath, name)
                if os.path.islink(p):
                    yield p, False
            yield dirpath, True

    for path, isdir in list(entries()):
        if not fnmatch.fnmatchcase(os.path.basename(path), "*.log"):
            continue
        try:
            if _old(os.lstat(path), now1, ndays):
                os.rmdir(path) if isdir else os.unlink(path)
        except OSError:
            pass
    now2 = time.time() if now is None else now
    for path, isdir in entries():
        if not isdir:
            continue
        try:
            if _old(os.lstat(path), now2, ndays) and not os.listdir(path):
                os.rmdir(path)
        except OSError:
            pass


_BRE_SPECIAL = "+?|(){}"


def _bre(pattern: str) -> str:
    """A basic regular expression (grep) as a Python one: ``+ ? | ( ) {
    }`` are literal, special when escaped (GNU)."""
    out, i = [], 0
    while i < len(pattern):
        c = pattern[i]
        if c == "\\" and i + 1 < len(pattern):
            n = pattern[i + 1]
            out.append(n if n in _BRE_SPECIAL else c + n)
            i += 2
            continue
        out.append("\\" + c if c in _BRE_SPECIAL else c)
        i += 1
    return "".join(out)


GREP_USAGE = "Usage: grep [OPTION]... PATTERNS [FILE]...\nTry 'grep --help' for more information.\n"


def grep(args: list[str], text: str, cwd: str | None = None) -> tuple[int, str, str]:
    """``grep PATTERN [FILE...]`` reading TEXT when there is no file:
    (status, output, errors)."""
    if not args:
        return 2, "", GREP_USAGE
    try:
        regex = re.compile(_bre(args[0]))
    except re.error:
        return 2, "", "grep: Invalid regular expression\n"
    files = args[1:]
    sources = [("", text)] if not files else []
    status, out, err = 1, [], []
    for name in files:
        try:
            with open(_join(cwd, name), encoding="utf-8", errors="surrogateescape") as f:
                sources.append((name, f.read()))
        except OSError as e:
            err.append(f"grep: {name}: {_strerror(e)}\n")
    for name, content in sources:
        prefix = f"{name}:" if len(files) > 1 else ""
        for line in content.splitlines():
            if regex.search(line):
                out.append(f"{prefix}{line}\n")
                status = 0
    if err:
        status = 2
    return status, "".join(out), "".join(err)
