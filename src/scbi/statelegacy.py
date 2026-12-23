"""The build records of the former drivers (one file per record), read
and converted into the ones of scbi.state.

In ``$SCBI_BDIR/<module>``: ``source-id``, ``source-ref``,
``archive-src-id``, ``archive-sha256-checked``, ``install-<target>-id``
and, for the last run of each variant, ``source-id-<variant>``,
``build-id-<variant>`` and ``build-deps-<variant>``. In
``<target>-<variant>``: ``source-id``, ``build-id`` (removed when a build
starts, written when it completes), ``build-deps``, ``build-ref``,
``binary-key`` and ``binary-key.json``.

This module can be removed once no such sandbox is left.
"""

from __future__ import annotations

import json
import os
import re

from scbi.state import (
    FILE,
    Archive,
    BuildState,
    Install,
    ModuleState,
    SourceRef,
    build_data,
    module_data,
    write,
)

_MODULE_FILES = ("source-id", "source-ref", "archive-src-id", "archive-sha256-checked", "install-id")
_MODULE_FILE = re.compile(r"(?:source-id|build-id|build-deps)-.+|install-.+-id")
_BUILD_FILES = ("source-id", "build-id", "build-deps", "build-ref", "binary-key", "binary-key.json")
#  the links and directories of a module which are not builds
_NOT_BUILDS = ("src", "vcs", "archive", "archive-src", "archivetmp", "build")


def _text(*path: str) -> str:
    try:
        with open(os.path.join(*path), encoding="utf-8", errors="surrogateescape") as f:
            return f.read()
    except OSError:
        return ""


def _module_files(mdir: str) -> list[str]:
    try:
        entries = list(os.scandir(mdir))
    except OSError:
        return []
    return sorted(e.name for e in entries
                  if (e.name in _MODULE_FILES or _MODULE_FILE.fullmatch(e.name)) and e.is_file(follow_symlinks=False))


def _build_files(path: str) -> list[str]:
    return [n for n in _BUILD_FILES if os.path.isfile(os.path.join(path, n))]


def _build_dirs(mdir: str) -> list[str]:
    """The names of the build directories (links in flat mode) having
    records of a former driver."""
    try:
        names = sorted(os.listdir(mdir))
    except OSError:
        return []
    return [n for n in names if n not in _NOT_BUILDS and _build_files(os.path.join(mdir, n))]


def found(mdir: str) -> bool:
    return bool(_module_files(mdir) or _build_dirs(mdir))


# --------------------------------------------------------------- reading


def module_state(mdir: str, module: str) -> ModuleState:
    s = ModuleState(module, _text(mdir, "source-id").strip())
    s.refs = [r for r in map(SourceRef.parse, _text(mdir, "source-ref").splitlines()) if r is not None]
    stamp = (_text(mdir, "archive-src-id").split("\n") + ["", "", ""])[:3]
    version = s.source_id[len("archive-"):] if stamp[0] and s.source_id.startswith("archive-") else ""
    s.archive = Archive(version, *stamp, checked=_text(mdir, "archive-sha256-checked").strip())
    for name in _module_files(mdir):
        m = re.fullmatch(r"install-(.+)-id", name)
        if m:
            variant, prefix = (_text(mdir, name).splitlines() + ["", ""])[:2]
            s.installs[m.group(1)] = Install(variant, prefix)
    return s


def build_state(mdir: str, module: str, target: str, variant: str) -> BuildState:
    path = os.path.join(mdir, f"{target}-{variant}")
    s = BuildState(module, target, variant, _text(path, "source-id").strip())
    s.build_ref = _text(path, "build-ref").strip()
    s.build_id = _text(path, "build-id").strip()
    if s.build_id:
        s.set_complete()
    else:
        #  not complete: the build id of the last run
        s.build_id = _text(mdir, f"build-id-{variant}").strip()
    for line in _text(path, "build-deps").splitlines():
        f = line.split()
        if f:
            s.build_deps.append((" ".join(f[1:]), f[0]))
    s.binary_key = _text(path, "binary-key").strip()
    try:
        s.binary_components = json.loads(_text(path, "binary-key.json"))
    except ValueError:
        pass
    return s


# --------------------------------------------------------------- upgrade


def _split(name: str, variants: set[str], targets: set[str]) -> tuple[str, str]:
    """(target, variant) of ``<target>-<variant>``: the longest variant,
    or target, known from the names of the other files, else the variant
    after the last ``-`` (it has none)."""
    for v in sorted(variants, key=len, reverse=True):
        if name.endswith(f"-{v}") and len(name) > len(v) + 1:
            return name[: -len(v) - 1], v
    for t in sorted(targets, key=len, reverse=True):
        if name.startswith(f"{t}-"):
            return t, name[len(t) + 1:]
    target, _, variant = name.rpartition("-")
    return target, variant


def upgrade(mdir: str, module: str) -> None:
    """The records of the module and of all its builds written in the
    current format, then the former files removed: interrupted, it is done
    again by the next run. A current file is never replaced."""
    names = _module_files(mdir)
    variants = {n.split("-", 2)[2] for n in names if re.match(r"(source|build)-(id|deps)-", n)}
    targets = {m.group(1) for m in (re.fullmatch(r"install-(.+)-id", n) for n in names) if m}
    builds = _build_dirs(mdir)
    for name in builds:
        path = os.path.join(mdir, name, FILE)
        if not os.path.exists(path):
            target, variant = _split(name, variants, targets)
            write(path, build_data(build_state(mdir, module, target, variant)))
    path = os.path.join(mdir, FILE)
    if not os.path.exists(path):
        write(path, module_data(module_state(mdir, module)))
    for name in builds:
        for f in _build_files(os.path.join(mdir, name)):
            os.unlink(os.path.join(mdir, name, f))
    for name in names:
        os.unlink(os.path.join(mdir, name))


def remove_build(mdir: str, path: str, variant: str) -> None:
    """The records of a build removed (purge)."""
    for f in _build_files(path):
        os.unlink(os.path.join(path, f))
    for f in (f"build-id-{variant}", f"build-deps-{variant}"):
        if os.path.isfile(os.path.join(mdir, f)):
            os.unlink(os.path.join(mdir, f))
