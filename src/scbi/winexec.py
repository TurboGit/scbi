"""Running programs from a Windows Python (``sys.platform`` win32).

CreateProcess runs only programs (.exe, .com) and batch files: a script
(``./configure``, ``./autogen.sh``, ``./testsuite.py``...) is given to the
interpreter of its ``#!`` line, as the POSIX kernel and the MSYS2/Cygwin
runtime do. Without effect elsewhere.
"""

from __future__ import annotations

import functools
import os
import shutil
import stat
import subprocess
import sys


def which(name: str, path: str | None = None) -> str | None:
    """``shutil.which``; on Windows also a file named exactly ``name`` in
    ``path`` (an MSYS2 script without extension: ``hg``, ``autoreconf``,
    a tool of the user), as bash finds it (shutil.which needs a PATHEXT
    extension there)."""
    found = shutil.which(name, path=path)
    if found is not None or sys.platform != "win32" or os.path.dirname(name):
        return found
    for d in (path if path is not None else os.environ.get("PATH", "")).split(os.pathsep):
        f = os.path.join(d, name)
        if d and os.path.isfile(f):
            return f
    return None


#  Programs Windows runs itself (CreateProcess)
_WINDOWS_EXE = (".exe", ".com", ".bat", ".cmd")


def windows_command(argv: list[str], exe: str, path: str | None) -> tuple[list[str], str]:
    """The command line running ``exe`` on Windows (a Windows Python):
    a script (``./configure``, ``./testsuite.py``...) cannot be run by
    CreateProcess, it is given to the interpreter of its ``#!`` line
    (``/usr/bin/env NAME`` or ``/bin/NAME``: NAME found in ``path``), to
    ``sh`` without one. Programs (.exe...) are unchanged."""
    if exe.lower().endswith(_WINDOWS_EXE):
        return argv, exe
    try:
        with open(exe, "rb") as f:
            head = f.read(256)
    except OSError:
        return argv, exe
    if head.startswith(b"MZ"):
        return argv, exe
    interp = ["sh"]
    if head.startswith(b"#!"):
        words = head[2:].split(b"\n", 1)[0].decode("utf-8", "replace").split()
        if words and words[0].rsplit("/", 1)[-1] == "env":
            words = words[1:]
        if words:
            interp = [words[0].rsplit("/", 1)[-1], *words[1:]]
    found = which(interp[0], path)
    if found is None and interp[0] == "python3":
        found = which("python", path)
    if found is None:
        return argv, exe
    return [found, *interp[1:], exe, *argv[1:]], found


def windows_argv(argv: list[str], path: str | None, cwd: str) -> list[str]:
    """``argv`` as given to subprocess (no ``executable``): on Windows,
    the program found (in ``path``, or relative to ``cwd`` for a name
    with a directory) and a script given to its interpreter; unchanged
    elsewhere or when the program is not found."""
    if sys.platform != "win32" or not argv:
        return argv
    if "/" in argv[0] or "\\" in argv[0]:
        exe = argv[0] if os.path.isabs(argv[0]) else os.path.join(cwd, argv[0])
        if not os.path.exists(exe):
            return argv
    else:
        exe = which(argv[0], path)
        if exe is None:
            return argv
    run, _ = windows_command(argv, exe, path)
    #  a program: by the path found (CreateProcess would search System32
    #  before PATH)
    return [exe, *argv[1:]] if run is argv else run


@functools.cache
def native_path(path: str) -> str:
    """On Windows, a POSIX path of MSYS2 (``/ucrt64/bin``, ``/c/x``) in the
    Windows form (``cygpath -m``: forward slashes), when cygpath is found;
    the path unchanged otherwise (already a Windows path, or not on
    Windows)."""
    if sys.platform != "win32" or not path.startswith("/"):
        return path
    exe = shutil.which("cygpath")
    if exe is None:
        return path
    try:
        out = subprocess.run([exe, "-m", path], capture_output=True, text=True).stdout.strip()
    except OSError:
        return path
    return out or path


@functools.cache
def msys_path(path: str) -> str:
    """On Windows, a Windows path (D:/x) in the MSYS2 form (/d/x, given to
    the POSIX tools of MSYS2: svn of a file:// URL) by cygpath -u; the
    path unchanged elsewhere or without cygpath."""
    if sys.platform != "win32":
        return path
    exe = shutil.which("cygpath")
    if exe is None:
        return path
    try:
        out = subprocess.run([exe, "-u", path], capture_output=True, text=True).stdout.strip()
    except OSError:
        return path
    return out or path


def windows_path_list(value: str) -> str:
    """A list of paths written for Linux (``.:D:/x/lib:/usr/lib``, :
    separated) in the Windows form (``.;D:/x/lib;D:/msys64/usr/lib``, ;
    separated, the MSYS2 paths given to cygpath), as MSYS2 converts the
    lists given to a Windows program: a value already with ; or without :
    separator is unchanged (but a single MSYS2 path)."""
    if ";" in value:
        #  items already ; separated, an item may be a : list
        return ";".join(windows_path_list(v) if ":" in v.replace(":/", "").replace(":\\", "") else v
                        for v in value.split(";"))
    parts = value.split(":")
    items: list[str] = []
    i = 0
    while i < len(parts):
        part = parts[i]
        #  a drive letter: D:/x, D:\x
        if len(part) == 1 and part.isalpha() and i + 1 < len(parts) and parts[i + 1][:1] in ("/", "\\"):
            part = f"{part}:{parts[i + 1]}"
            i += 1
        items.append(native_path(part) if part.startswith("/") else part)
        i += 1
    return ";".join(items)


def posix_sep(path: str) -> str:
    """``path`` with ``/`` separators (a relative path recorded in a file
    list, a manifest...: the same on Windows as on Linux)."""
    #  the MSYS2 Python has os.sep / (MSYSTEM set) but its paths may
    #  still hold \\
    return path.replace("\\", "/") if sys.platform == "win32" else path


#  The characters a program of MSYS2 started by a Windows process reads in
#  its command line (wildcards, single quotes) unless in double quotes
_MSYS_SPECIAL = frozenset("*?['")


def _quoted(arg: str) -> str:
    """``arg`` in double quotes, as subprocess.list2cmdline quotes an
    argument with a space (backslashes before a quote doubled)."""
    out, backslashes = ['"'], 0
    for c in arg:
        if c == "\\":
            backslashes += 1
            continue
        if c == '"':
            out.append("\\" * (2 * backslashes + 1) + '"')
        else:
            out.append("\\" * backslashes + c)
        backslashes = 0
    out.append("\\" * (2 * backslashes) + '"')
    return "".join(out)


def command_line(args: list[str]) -> str | list[str]:
    """The command line of ``args`` for CreateProcess: a program of MSYS2
    started by a Windows process expands the wildcards of its command line
    itself and reads single quotes (printf %s 'd/*' printed the files of
    d): an argument with such a character is given in double quotes, the
    word of the hook as is. ``args`` unchanged without any."""
    if not any(_MSYS_SPECIAL.intersection(a) for a in args):
        return args
    return " ".join(_quoted(a) if _MSYS_SPECIAL.intersection(a) else subprocess.list2cmdline([a]) for a in args)


_installed = False


def install() -> None:
    """On Windows (a Windows Python), every ``subprocess.Popen`` of a
    command given as a list (no shell, no ``executable``) runs the program
    found in the ``PATH`` of its environment, a script given to its
    interpreter (windows_argv): CreateProcess searches System32 before
    ``PATH`` (``bash.exe`` is the WSL launcher there, ``tar.exe``,
    ``find.exe``...) and runs no ``#!`` script (``hg`` of MSYS2,
    ``./configure``). The arguments with wildcards or single quotes are
    given in double quotes (command_line). Nothing elsewhere."""
    global _installed
    if sys.platform != "win32" or _installed:
        return
    _installed = True
    init = subprocess.Popen.__init__

    def __init__(self, args, *a, **kw):
        if isinstance(args, (list, tuple)) and args and not kw.get("shell") and kw.get("executable") is None \
                and len(a) < 2:
            env = kw.get("env")
            #  Path or PATH (the names are not case sensitive on Windows)
            path = next((v for k, v in env.items() if k.upper() == "PATH"), None) if env is not None \
                else os.environ.get("PATH")
            cwd = kw.get("cwd")
            args = windows_argv([os.fspath(x) for x in args], path, os.fspath(cwd) if cwd else os.getcwd())
        if isinstance(args, (list, tuple)) and not kw.get("shell"):
            #  every program (also run with executable=, as the external
            #  commands of the hooks)
            args = command_line([os.fspath(x) for x in args])
        init(self, args, *a, **kw)

    subprocess.Popen.__init__ = __init__  # type: ignore[method-assign]
    shutil.rmtree = _rmtree_writable(shutil.rmtree)  # type: ignore[assignment]


def _rmtree_writable(rmtree):
    """``shutil.rmtree`` removing the read-only files too (Windows: the
    objects of git, as rm -fr does): an entry that cannot be removed is
    made writable and removed again; then ignore_errors applies."""

    def remove(path, ignore_errors=False, onerror=None, **kw):
        if onerror is not None or kw.get("onexc") is not None:
            return rmtree(path, ignore_errors, onerror, **kw)

        def onexc(func, p, exc):
            try:
                os.chmod(p, stat.S_IWRITE)
                func(p)
            except OSError:
                if not ignore_errors:
                    raise

        if sys.version_info >= (3, 12):
            return rmtree(path, onexc=onexc, **kw)
        return rmtree(path, onerror=lambda f, p, ei: onexc(f, p, ei[1]), **kw)

    return remove
