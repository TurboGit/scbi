"""The sandbox of the safe built-ins (copy, delete, make-dir...): the
directories a plug-in may write to, $SCBI_BDIR and the install prefix."""

from __future__ import annotations

import os
from collections.abc import Callable


def sandbox_roots(env) -> list[str]:
    """The real paths of the sandbox: $SCBI_BDIR and the install prefix
    ($SCBI_PREFIX, given by --prefix outside $SCBI_BDIR); empty without
    $SCBI_BDIR. ``env``: the environment (``get``), or None."""
    bdir = env.get("SCBI_BDIR") if env is not None else ""
    if not bdir:
        return []
    roots = [os.path.realpath(bdir)]
    prefix = env.get("SCBI_PREFIX") or ""
    if prefix:
        roots.append(os.path.realpath(prefix))
    return roots


def inside(real: str, roots: list[str], itself: bool = False) -> bool:
    """``real`` (a real path) is under one of the ``roots`` (or one of
    them, with ``itself``: never for a deletion)."""
    return any(real.startswith(r + os.sep) or (itself and real == r) for r in roots)


def make_dirs(dirs: list[tuple[str, str]], roots: list[str],
              error: Callable[..., None]) -> int:
    """``make-dir DIR...``: the directories created with their parents (as
    ``mkdir -p``), an existing one is not an error. ``dirs``: (argument,
    path) pairs. Each directory (its real location, the symbolic links of
    its existing part resolved) must be in the sandbox ``roots`` (or be
    one of them): all are checked first, a refused one is reported by
    ``error(message, refuse=True)`` (which must not return) and nothing
    is created. The other errors are reported by ``error(message)``;
    the status is 1 when one directory was not created."""
    if not roots:
        error("no sandbox (SCBI_BDIR not set), nothing created", refuse=True)
    for arg, path in dirs:
        real = os.path.realpath(path)
        if not inside(real, roots, itself=True):
            error(f"'{arg}' ({real}) is not in the sandbox {roots[0]}, nothing created", refuse=True)
    status = 0
    for arg, path in dirs:
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as e:
            error(f"cannot create directory '{arg}': {e.strerror or e}")
            status = 1
    return status
