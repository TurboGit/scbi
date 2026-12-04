"""--check-deps:trace: the OS packages used by a build against its ``os@``
dependencies.

The files of the system opened or run by the traced commands (regular
files under ``/usr``, ``/lib*``, ``/bin``, ``/sbin``) are mapped to the
packages owning them. A package is reported when an ``os@-<name>`` of the
distribution (``.pkgs-<distrib>``: SCBI_ALIAS) maps to it while no
``os@`` dependency of the module, nor of its dependencies (direct or not,
the testsuite ones included), gives it, directly or through the
dependencies of the packages (Depends, Pre-Depends, Provides). As in the
Build-Depends of Debian, the base of a build never needs to be declared:
``build-essential`` (the C library, the compiler, make...) and the
Essential packages, with their dependencies. A package no ``os@`` name
maps to is never reported.

Supported: Debian and Ubuntu (dpkg); the fake distribution of the
testsuite (``SCBI_TEST_PKG_FILES``: "path=pkg[,pkg] ...",
``SCBI_TEST_PKG_DEPENDS``: "pkg=dep[,dep] ..."). Elsewhere nothing is
checked.
"""

from __future__ import annotations

import os
import re
import subprocess

from scbi.bashcompat import words
from scbi.walker import array, get_pkg_name

#  the directories of the files of the system checked
_SYSTEM = ("/usr/", "/lib/", "/lib32/", "/lib64/", "/libx32/", "/bin/", "/sbin/")
#  distributions using dpkg
_DPKG = ("deb", "ubt")
#  a pattern of dpkg-query -S (not queried)
_GLOB = re.compile(r"[*?\[\]\\]")
#  arguments per dpkg-query call
_CHUNK = 500
#  the packages a build never declares (with the Essential ones)
_BASE = ("build-essential",)


def supported(driver) -> bool:
    os_name = driver.get("SCBI_OS_NAME")
    return os_name in _DPKG or (os_name == "test" and driver.get("SCBI_TESTSUITE") == "yes")


def system_files(paths: list[str]) -> list[str]:
    """The regular files of the system among ``paths``."""
    out = []
    for p in sorted(set(paths)):
        if p.startswith(_SYSTEM) and os.path.isfile(p):
            out.append(p)
    return out


def _alternatives(path: str) -> list[str]:
    """The names of a file in the package database, in order: as opened,
    then resolved, each with and without /usr (merged /usr). The first one
    known gives the owners (a link libz.so is of the -dev package, not of
    the library it points to)."""
    out: list[str] = []
    for p in (path, os.path.realpath(path)):
        for q in (p, p[4:] if p.startswith("/usr/") else "/usr" + p):
            if q not in out:
                out.append(q)
    return out


def _test_pairs(driver, var: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for item in (driver.get(var) or "").split():
        key, _, value = item.partition("=")
        out[key] = [v for v in value.split(",") if v]
    return out


def _env() -> dict[str, str]:
    return {**os.environ, "LANG": "C", "LC_ALL": "C"}


def owners(driver, files: list[str]) -> dict[str, set[str]]:
    """file -> the packages owning it (the files owned by none left
    out)."""
    if driver.get("SCBI_OS_NAME") == "test":
        table = _test_pairs(driver, "SCBI_TEST_PKG_FILES")
        return {f: set(table[f]) for f in files if f in table}
    alts = {f: [a for a in _alternatives(f) if not _GLOB.search(a)] for f in files}
    queries = sorted({a for v in alts.values() for a in v})
    by_name: dict[str, set[str]] = {}
    for i in range(0, len(queries), _CHUNK):
        try:
            proc = subprocess.run(["dpkg-query", "-S", *queries[i:i + _CHUNK]], capture_output=True,
                                  stdin=subprocess.DEVNULL, env=_env())
        except OSError:
            return {}
        for line in proc.stdout.decode(errors="surrogateescape").splitlines():
            if line.startswith("diversion by"):
                continue
            pkgs, sep, path = line.partition(": ")
            if sep:
                by_name.setdefault(path, set()).update(p.strip().split(":", 1)[0] for p in pkgs.split(","))
    found: dict[str, set[str]] = {}
    for f, names in alts.items():
        for a in names:
            if a in by_name:
                found[f] = by_name[a]
                break
    return found


def _names(field: str) -> list[str]:
    """The package names of a Depends field (all the alternatives, no
    version nor architecture)."""
    out = []
    for alt in re.split(r"[,|]", field):
        name = alt.strip().split(" ", 1)[0].split(":", 1)[0]
        if name:
            out.append(name)
    return out


def _graph(driver) -> tuple[dict[str, list[str]], dict[str, list[str]], set[str]]:
    """(package -> the packages it depends on, virtual package -> the
    installed packages providing it, the Essential packages)."""
    if driver.get("SCBI_OS_NAME") == "test":
        return _test_pairs(driver, "SCBI_TEST_PKG_DEPENDS"), {}, set()
    try:
        fmt = "${db:Status-Abbrev}\t${Package}\t${Essential}\t${Provides}\t${Pre-Depends}\t${Depends}\n"
        proc = subprocess.run(["dpkg-query", "-W", "-f", fmt], capture_output=True, stdin=subprocess.DEVNULL,
                              env=_env())
    except OSError:
        return {}, {}, set()
    deps: dict[str, list[str]] = {}
    provides: dict[str, list[str]] = {}
    essential: set[str] = set()
    for line in proc.stdout.decode(errors="surrogateescape").splitlines():
        f = (line.split("\t") + [""] * 6)[:6]
        if not f[0].startswith("ii"):
            continue
        pkg = f[1]
        if f[2] == "yes":
            essential.add(pkg)
        deps.setdefault(pkg, []).extend(_names(f[4]) + _names(f[5]))
        for v in _names(f[3]):
            provides.setdefault(v, []).append(pkg)
    return deps, provides, essential


def closure(driver, pkgs: set[str], base: bool = False) -> set[str]:
    """The packages and the ones they depend on, recursively; ``base``:
    with the packages a build never declares (build-essential, the
    Essential packages)."""
    deps, provides, essential = _graph(driver)
    if base:
        pkgs = set(pkgs) | set(_BASE) | essential
    seen: set[str] = set()
    todo = list(pkgs)
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p)
        todo += deps.get(p, []) + provides.get(p, [])
    return seen


def declared(builder, refs: set[tuple[str, str]]) -> set[str]:
    """The os@ names of the dependencies of the modules ``refs`` (module,
    variant): depends, build-depends, tests-depends (the packages of a
    with-variants variant are its depends)."""
    out: set[str] = set()
    for module, variant in refs:
        for hook in ("depends", "build-depends", "tests-depends"):
            try:
                deps = builder.get_all_depends(module, variant, hook)
            except Exception:  # noqa: BLE001 - not known: no dependency
                continue
            for dep in deps:
                if dep.startswith("os@-"):
                    out.add(dep.split(":", 1)[0])
    return out


def undeclared(builder, refs: set[tuple[str, str]], paths: list[str]) -> dict[str, list[str]]:
    """``os@-<name> (<packages>)`` -> the files used of packages known as
    os@ dependencies but not given by the os@ dependencies of ``refs``."""
    d = builder.d
    if not supported(d):
        return {}
    files = system_files(paths)
    if not files:
        return {}
    owned = owners(d, files)
    if not owned:
        return {}
    alias = array(d, "SCBI_ALIAS")
    known: dict[str, list[str]] = {}
    for name in sorted(alias):
        for pkg in words(alias.get(name, "")):
            known.setdefault(pkg, []).append(name)
    allowed = closure(d, {p for name in declared(builder, refs) for p in words(get_pkg_name(d, name))},
                      base=True)
    out: dict[str, list[str]] = {}
    for f in files:
        pkgs = owned.get(f, set())
        if not pkgs or pkgs & allowed:
            continue
        names = sorted({n for p in pkgs for n in known.get(p, [])})
        if not names:
            continue
        key = f"{'|'.join(names)} ({', '.join(sorted(p for p in pkgs if p in known))})"
        out.setdefault(key, []).append(f)
    return out
