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
import subprocess
import sys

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
    found = shutil.which(interp[0], path=path)
    if found is None and interp[0] == "python3":
        found = shutil.which("python", path=path)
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
        exe = shutil.which(argv[0], path=path)
        if exe is None:
            return argv
    return windows_command(argv, exe, path)[0]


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


def posix_sep(path: str) -> str:
    """``path`` with ``/`` separators (a relative path recorded in a file
    list, a manifest...: the same on Windows as on Linux)."""
    return path.replace(os.sep, "/") if os.sep != "/" else path
