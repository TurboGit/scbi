"""The sandbox of the safe built-ins (copy, delete, make-dir...): the
directories a plug-in may write to, $SCBI_BDIR and the install prefix."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable

from scbi.errors import strerror
from scbi.winexec import native_path

_WINDOWS = sys.platform == "win32"


def host_path(path: str) -> str:
    """A path of a plug-in as the tools of the system read it: on Windows
    an absolute POSIX path (/etc/hostname, /tmp) is the one of MSYS2
    (cygpath), as for the MSYS2 tools the hooks run; elsewhere the path."""
    if _WINDOWS and path.startswith("/") and not path.startswith("//"):
        return native_path(path)
    return path


def real(path: str) -> str:
    """``os.path.realpath`` (on Windows with / separators: the form of the
    roots, the comparisons and the messages)."""
    r = os.path.realpath(path)
    return r.replace("\\", "/") if _WINDOWS else r


def sandbox_roots(env) -> list[str]:
    """The real paths of the sandbox: $SCBI_BDIR and the install prefix
    ($SCBI_PREFIX, given by --prefix outside $SCBI_BDIR); empty without
    $SCBI_BDIR. ``env``: the environment (``get``), or None."""
    bdir = env.get("SCBI_BDIR") if env is not None else ""
    if not bdir:
        return []
    roots = [real(bdir)]
    prefix = env.get("SCBI_PREFIX") or ""
    if prefix:
        roots.append(real(prefix))
    return roots


def source_root(env, module: str) -> str:
    """The real path of the sources of ``module``
    ($SCBI_BDIR/<module>/src, symbolic links resolved: a developer's
    checkout may be outside $SCBI_BDIR), a read-only root of the safe
    built-ins (copied, linked to, never written); "" without $SCBI_BDIR,
    module or sources."""
    bdir = env.get("SCBI_BDIR") if env is not None else ""
    if not bdir or not module:
        return ""
    src = os.path.join(bdir, module, "src")
    return real(src) if os.path.isdir(src) else ""


def inside(real: str, roots: list[str], itself: bool = False) -> bool:
    """``real`` (a real path) is under one of the ``roots`` (or one of
    them, with ``itself``: never for a deletion)."""
    return any(real.startswith((r + "/", r + os.sep)) or (itself and real == r) for r in roots)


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
        rpath = real(path)
        if not inside(rpath, roots, itself=True):
            error(f"'{arg}' ({rpath}) is not in the sandbox {roots[0]}, nothing created", refuse=True)
    status = 0
    for arg, path in dirs:
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as e:
            error(f"cannot create directory '{arg}': {strerror(e)}")
            status = 1
    return status


def _is_link(path: str) -> bool:
    """``path`` is a symbolic link or (Windows) a directory junction."""
    if os.path.islink(path):
        return True
    if sys.platform != "win32":
        return False
    isjunction = getattr(os.path, "isjunction", None)  # Python >= 3.12
    if isjunction is not None:
        return isjunction(path)
    try:
        #  Windows, Python < 3.12: a mount point (junction) reparse tag
        return getattr(os.lstat(path), "st_reparse_tag", 0) == 0xA0000003
    except OSError:
        return False


def _remove_link(path: str) -> None:
    """Removes the symbolic link or junction ``path`` (not its target)."""
    try:
        os.unlink(path)
    except OSError:
        #  Windows: a directory link or junction is removed as a directory
        os.rmdir(path)


def _junction(real_target: str, link: str) -> None:
    """A directory junction (Windows, no privilege needed); its target is
    an absolute path."""
    import _winapi  # type: ignore[import-not-found]  # Windows only

    _winapi.CreateJunction(real_target, link)  # ty: ignore[missing-attribute]


def make_dir_link(target: str, real_target: str, link: str, platform: str | None = None) -> str:
    """Creates ``link``, a link to the directory ``target`` (as written,
    relative to the directory of ``link``; ``real_target``: its real
    location). On Windows (``platform`` win32, default sys.platform) a
    symbolic link needs a privilege (or the developer mode): else a
    directory junction (seen as a directory by the MinGW tools), else a
    copy of the directory (its symbolic links followed). Returns how: "symlink", "junction" or "copy"."""
    import shutil
    import sys

    if (platform or sys.platform) != "win32":
        os.symlink(target, link, target_is_directory=True)
        return "symlink"
    try:
        os.symlink(target.replace("/", "\\"), link, target_is_directory=True)
        return "symlink"
    except OSError:
        pass
    try:
        _junction(real_target, link)
        return "junction"
    except (ImportError, AttributeError, OSError):
        pass
    alink = os.path.abspath(link)
    if alink.startswith(real_target + os.sep) or (
            #  Windows: the real paths may be written with /
            _WINDOWS and alink.replace("\\", "/").startswith(real_target.replace("\\", "/") + "/")):
        raise OSError(f"cannot copy a directory, {real_target}, into itself")
    #  no symbolic link either inside: their targets copied, the dangling
    #  ones skipped (not ignore_dangling_symlinks: it resolves a relative
    #  link from the current directory)
    def dangling(d: str, names: list[str]) -> set[str]:
        return {n for n in names if not os.path.exists(os.path.join(d, n))}

    shutil.copytree(real_target, link, symlinks=False, ignore=dangling)
    return "copy"


def make_file_link(target: str, real_target: str, link: str, platform: str | None = None) -> str:
    """Creates ``link``, a symbolic link to the file ``target`` (as
    written; ``real_target``: its real location). On Windows, when a
    symbolic link cannot be created, a copy of the file. Returns how:
    "symlink" or "copy"."""
    import shutil
    import sys

    if (platform or sys.platform) != "win32":
        os.symlink(target, link)
        return "symlink"
    try:
        os.symlink(target.replace("/", "\\"), link)
        return "symlink"
    except OSError:
        pass
    shutil.copy2(real_target, link)
    return "copy"


def make_link(target: str, link: str, platform: str | None = None) -> str:
    """``ln -s TARGET LINK`` made by the driver (the build link, the flat
    directories, the links of the sources and of the archives): a symbolic
    link; on Windows (``platform`` win32), when a symbolic link cannot be
    created, a junction or a copy of the directory, a copy of the file
    (`make_dir_link`, `make_file_link`). The target, relative to the
    directory of ``link``, must exist on Windows. Returns how."""
    import sys

    if (platform or sys.platform) != "win32":
        os.symlink(target, link)
        return "symlink"
    real = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(link)), target))
    if os.path.isdir(real):
        return make_dir_link(target, real, link, platform)
    if os.path.exists(real):
        return make_file_link(target, real, link, platform)
    #  dangling: a symbolic link or the error
    os.symlink(target.replace("/", "\\"), link)
    return "symlink"


def is_link(path: str) -> bool:
    """``path`` is a symbolic link or (Windows) a directory junction."""
    return _is_link(path)


def remove_link(path: str) -> None:
    """Removes the symbolic link or junction ``path`` (not its target)."""
    _remove_link(path)


def is_link_dir_dest(args: list[str]) -> bool:
    """The arguments of ``link-dir`` are ``TARGET... DIR`` (the links made
    in DIR, as ``ln -s TARGET... DIR``): more than two arguments, or the
    last one ``.``, ``..`` or ending with ``/``."""
    last = args[-1] if args else ""
    return len(args) > 2 or last.endswith("/") or os.path.basename(last) in (".", "..")


def link_into(targets: list[str], dest: str, cwd: str, roots: list[str],
              error: Callable[..., None], platform: str | None = None,
              read_roots: list[str] | None = None) -> int:
    """``link-dir TARGET... DIR``: in the directory ``dest``, a symbolic
    link to each target named as the target (its last component), as
    ``ln -sfn TARGET... DIR`` (``link-dir /some/dir/* .``). A relative
    target is relative to ``dest``, kept as written. ``dest`` (its real
    location) must be an existing directory in the sandbox ``roots`` (or
    one of them), the real location of each target an existing file or
    directory in the sandbox or the read-only ``read_roots`` (or one of
    them). All are checked first: a refused path is reported by
    ``error(message, refuse=True)`` (which must not return) and nothing
    is linked. The other errors (a missing target, a file or directory in
    the way: ``error(message)``) skip that target only; the status is 1
    when one link was not made."""
    if not roots:
        error("no sandbox (SCBI_BDIR not set), nothing linked", refuse=True)
    dpath = host_path(dest)
    dpath = dpath if os.path.isabs(dpath) else os.path.join(cwd, dpath)
    dreal = real(dpath)
    if not inside(dreal, roots, itself=True):
        error(f"'{dest}' ({dreal}) is not in the sandbox {roots[0]}, nothing linked", refuse=True)
    todo = []
    for target in targets:
        name = os.path.basename(target.rstrip("/"))
        if name in ("", ".", ".."):
            error(f"'{target}' does not give a link name, nothing linked", refuse=True)
        tpath = host_path(target)
        treal = real(tpath if os.path.isabs(tpath) else os.path.join(dreal, tpath))
        if not inside(treal, roots + (read_roots or []), itself=True):
            error(f"'{target}' ({treal}) is not in the sandbox {roots[0]}, nothing linked", refuse=True)
        todo.append((target, treal, os.path.join(dreal, name)))
    if not os.path.isdir(dreal):
        error(f"'{dest}' ({dreal}) is not a directory, nothing linked")
        return 1
    status = 0
    for target, treal, lreal in todo:
        shown = os.path.join(dest, os.path.basename(lreal))
        if not os.path.exists(treal):
            error(f"'{target}' ({treal}) does not exist, not linked")
            status = 1
            continue
        try:
            if _is_link(lreal):
                _remove_link(lreal)
            elif os.path.lexists(lreal):
                kind = "directory" if os.path.isdir(lreal) else "file"
                error(f"'{shown}' exists and is a {kind}, '{target}' not linked")
                status = 1
                continue
            if os.path.isdir(treal):
                make_dir_link(target, treal, lreal, platform)
            else:
                make_file_link(target, treal, lreal, platform)
        except OSError as e:
            error(f"cannot link '{shown}' to '{target}': {strerror(e)}")
            status = 1
    return status


def link_dir(target: str, link: str, cwd: str, roots: list[str],
             error: Callable[..., None], platform: str | None = None,
             read_roots: list[str] | None = None) -> int:
    """``link-dir TARGET LINK``: ``link`` made a symbolic link to the
    directory ``target`` (as ``ln -sfn``; a relative ``target`` is
    relative to the directory of ``link``, kept as written). The real
    location of ``target`` must be an existing directory in the sandbox
    ``roots`` or the read-only ``read_roots`` (the module's sources:
    source_root), or one of them, the location of ``link`` (its directory
    real, then its name) in the sandbox: else ``error(message,
    refuse=True)`` (which must not return) and nothing is done. An
    existing link ``link`` is replaced, an existing file or directory is
    an error (``error(message)``, status 1). On Windows the link may be a
    junction or a copy (make_dir_link)."""
    if not roots:
        error("no sandbox (SCBI_BDIR not set), nothing linked", refuse=True)
    hlink = host_path(link)
    lpath = (hlink if os.path.isabs(hlink) else os.path.join(cwd, hlink)).rstrip(os.sep) or os.sep
    name = os.path.basename(lpath)
    if name in ("", ".", ".."):
        error(f"'{link}' is not a link name, nothing linked", refuse=True)
    lreal = os.path.join(real(os.path.dirname(lpath)), name)
    if not inside(lreal, roots):
        error(f"'{link}' ({lreal}) is not in the sandbox {roots[0]}, nothing linked", refuse=True)
    tpath = host_path(target)
    tpath = tpath if os.path.isabs(tpath) else os.path.join(os.path.dirname(lreal), tpath)
    treal = real(tpath)
    if not inside(treal, roots + (read_roots or []), itself=True):
        error(f"'{target}' ({treal}) is not in the sandbox {roots[0]}, nothing linked", refuse=True)
    if not os.path.isdir(treal):
        error(f"'{target}' ({treal}) is not a directory, nothing linked")
        return 1
    try:
        if _is_link(lreal):
            _remove_link(lreal)
        elif os.path.lexists(lreal):
            kind = "directory" if os.path.isdir(lreal) else "file"
            error(f"'{link}' exists and is a {kind}, nothing linked")
            return 1
        make_dir_link(target, treal, lreal, platform)
    except OSError as e:
        error(f"cannot link '{link}' to '{target}': {strerror(e)}")
        return 1
    return 0
