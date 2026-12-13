"""Install conflicts: files of a module already in its global install
directory, put there by another module of the sandbox.

Checked just before the copy of the installation of a module into its
global install directory. A file of its manifest (``<tvdir>/manifest``)
already in that directory with another size or time-stamp than the one
to be copied (a copy keeps them: an identical one is the module's
previous copy) was put there by someone else: the module owning it is
looked for in the manifests of the other modules installed in the same
directory (``$SCBI_BDIR/<module>/install-<target>-id``). Without such a
file no manifest is read: the cost is a ``stat`` per file installed.

The ``pre-install`` step of a module removes the files of its previous
manifest: a conflict is seen the first time the module installs the
file, not when it is rebuilt afterwards.

The modules of an aggregate meta-module are checked the same way when
their installations are copied into the one of the meta-module (its
directory is emptied first): two of them installing the same file with
different contents is reported (``Aggregate``); an identical file (a
license file, an ``__init__.py``) is not.
"""

from __future__ import annotations

import filecmp
import glob
import os
import stat

from scbi.bashcompat import read_lines_escaped
from scbi.winexec import posix_sep


def install_ids(driver) -> dict[str, tuple[str, str]]:
    """module -> (variant, global install directory) of the modules of
    the sandbox installed globally (``install-<target>-id``)."""
    bdir, target = driver.get("SCBI_BDIR"), driver.get("SCBI_TARGET")
    out: dict[str, tuple[str, str]] = {}
    try:
        modules = sorted(os.listdir(bdir))
    except OSError:
        return out
    for module in modules:
        try:
            with open(os.path.join(bdir, module, f"install-{target}-id"), encoding="utf-8",
                      errors="surrogateescape") as f:
                variant, idir = (f.read().splitlines() + ["", ""])[:2]
        except OSError:
            continue
        if idir and idir.upper() != "NONE":
            out[module] = (variant, idir)
    return out


def _manifest(path: str) -> list[str]:
    """The files of a manifest, relative (no leading ``./``)."""
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            lines = read_lines_escaped(f.read())
    except OSError:
        return []
    return [ln.removeprefix("./") for ln in lines if ln]


def _same(a: os.stat_result, b: os.stat_result) -> bool:
    return a.st_size == b.st_size and a.st_mtime_ns == b.st_mtime_ns


def install_conflicts(driver, module: str, tvdir: str, idir: str) -> tuple[dict[str, list[str]], list[str]]:
    """The files of MODULE (installed in TVDIR/install) already in IDIR:
    (owner module -> files, files owned by no module of the sandbox)."""
    found: list[str] = []
    for rel in _manifest(os.path.join(tvdir, "manifest")):
        try:
            dst = os.lstat(os.path.join(idir, rel))
        except OSError:
            continue
        if stat.S_ISDIR(dst.st_mode):
            continue
        try:
            src = os.lstat(os.path.join(tvdir, "install", rel))
        except OSError:
            continue
        if not _same(src, dst):
            found.append(rel)
    if not found:
        return {}, []
    bdir, target = driver.get("SCBI_BDIR"), driver.get("SCBI_TARGET")
    real = os.path.realpath(idir)
    wanted = set(found)
    owners: dict[str, list[str]] = {}
    #  the files of another variant of the module: replaced, not a conflict
    owned: set[str] = set()
    for other_tv in glob.glob(os.path.join(bdir, glob.escape(module), f"{glob.escape(target)}-*")):
        if os.path.realpath(other_tv) != os.path.realpath(tvdir):
            owned |= wanted.intersection(_manifest(os.path.join(other_tv, "manifest")))
    aggregates: list[str] = []
    for other, (variant, oidir) in install_ids(driver).items():
        if other == module or os.path.realpath(oidir) != real:
            continue
        tv = os.path.join(bdir, other, f"{target}-{variant}")
        if not os.path.isfile(os.path.join(tv, "manifest")):
            #  an aggregate meta-module (no install step, no manifest):
            #  its files are copies of the ones of its modules
            aggregates.append(os.path.join(tv, "install"))
            continue
        common = wanted.intersection(_manifest(os.path.join(tv, "manifest")))
        if common:
            owners[other] = sorted(common)
            owned |= common
    unowned = [rel for rel in sorted(wanted - owned)
               if not any(os.path.lexists(os.path.join(agg, rel)) for agg in aggregates)]
    return owners, unowned


def installed_files(tvdir: str) -> list[str]:
    """The files of the installation of a module (TVDIR/install): its
    manifest, or the files of the tree (a meta-module has no manifest)."""
    manifest = os.path.join(tvdir, "manifest")
    if os.path.isfile(manifest):
        return _manifest(manifest)
    root = os.path.join(tvdir, "install")
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        rel = os.path.relpath(dirpath, root)
        for name in sorted(filenames):
            out.append(name if rel == "." else posix_sep(os.path.join(rel, name)))
    return out


def same_file(a: str, b: str) -> bool:
    """Whether ``a`` and ``b`` have the same contents (symbolic links: the
    same target); False when one cannot be read."""
    try:
        la, lb = os.path.islink(a), os.path.islink(b)
        if la or lb:
            return la and lb and os.readlink(a) == os.readlink(b)
        return filecmp.cmp(a, b, shallow=False)
    except OSError:
        return False


class Aggregate:
    """The files of the modules copied into an aggregate meta-module, to
    find two modules installing the same file with different contents
    (the last copied wins)."""

    def __init__(self) -> None:
        #  file -> (module, its copy in the installation of the module)
        self.owner: dict[str, tuple[str, str]] = {}
        #  (module, module already there) -> files
        self.conflicts: dict[tuple[str, str], list[str]] = {}

    def add(self, module: str, tvdir: str) -> None:
        root = os.path.join(tvdir, "install")
        for rel in installed_files(tvdir):
            path = os.path.join(root, rel)
            other, opath = self.owner.setdefault(rel, (module, path))
            if other != module and not same_file(opath, path):
                self.conflicts.setdefault((module, other), []).append(rel)
