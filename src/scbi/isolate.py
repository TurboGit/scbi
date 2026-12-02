"""--check-deps:isolate: the commands of the steps run in a bwrap namespace.

The commands of the config, build, install and tests steps (their pre-
and post- hooks included) run with ``bwrap`` (bubblewrap) in a mount
namespace where the file system is the one of the machine, read-only,
except:

- hidden (an empty tmpfs, read-only: a write there is an error): the
  sandbox (``$SCBI_BDIR``), the global install directory
  (``$SCBI_PREFIX``) and the global install directories of the modules
  of the sandbox (``prefix`` hook), ``/usr/local``, ``/opt``;
- private (an empty tmpfs, writable, discarded): ``$HOME`` (the caches
  of the tools), ``/tmp``, ``/var/tmp`` and ``$TMPDIR``;
- the directory of the module in the sandbox (its sources, build and
  install trees, logs): read-write;
- the directories in the sandbox of its dependencies (direct or not, as
  --check-deps: ``depcheck.allowed_modules``): read-only;
- each global install directory: a read-only view holding only the
  installations of the dependencies (an overlay of their install trees,
  or a bind of the only one), at the same path: ``$SCBI_PREFIX/bin`` in
  ``PATH``, the libraries of a cross build in ``$SCBI_PREFIX/$TARGET``...
  still work, the files of the other modules are not there;
- the paths of the ``isolate`` hook of the plug-in and of
  ``$SCBI_ISOLATE_PATHS``: read-write (created when missing); an
  ``isolate`` hook ``none``: not isolated.

The network is cut (``--unshare-net``: the loopback only) for the
config, build and install steps, not for the tests; an ``isolate`` hook
``network`` keeps it.

An undeclared dependency is not there: the build fails, or does without
it (an optional feature not found). With --check-deps:trace, the files
looked for in vain (ENOENT) which are hidden by the isolation are reported
(``depcheck.check``). Only the external commands are isolated: the
built-in commands of the command language run in the driver.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field

from scbi.bashcompat import words

#  never hidden nor replaced by a view (the system)
_SYSTEM = ("/", "/bin", "/boot", "/dev", "/etc", "/lib", "/lib32", "/lib64", "/libx32", "/proc",
           "/run", "/sbin", "/sys", "/usr", "/usr/bin", "/usr/include", "/usr/lib", "/usr/lib32",
           "/usr/lib64", "/usr/libexec", "/usr/sbin", "/usr/share", "/var")
#  hidden besides the sandbox, the install directories and $HOME
_HIDDEN = ("/usr/local", "/opt")
#  private (an empty tmpfs)
_TMP = ("/tmp", "/var/tmp")

#  bwrap path -> usable (probed once per process)
_PROBED: dict[str, bool] = {}


def _real(path: str) -> str:
    return os.path.realpath(path)


def _is_system(path: str) -> bool:
    """A directory of the system or one of its ancestors."""
    return any(s == path or s.startswith(path.rstrip("/") + "/") for s in _SYSTEM)


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def bwrap(driver) -> str | None:
    """The bwrap program when it can be used (user namespaces, read-only
    overlays: bwrap >= 0.11), None otherwise."""
    exe = driver.which("bwrap")
    if exe is None:
        return None
    if exe not in _PROBED:
        ok = False
        tmp = tempfile.mkdtemp(prefix="scbi-isolate-")
        try:
            a, b = os.path.join(tmp, "a"), os.path.join(tmp, "b")
            os.mkdir(a)
            os.mkdir(b)
            true = shutil.which("true") or "/bin/true"
            proc = subprocess.run([exe, "--unshare-net", "--ro-bind", "/", "/", "--dev-bind", "/dev", "/dev",
                                   "--tmpfs", "/tmp",
                                   "--overlay-src", a, "--overlay-src", b, "--ro-overlay", "/tmp/o",
                                   "--", true], stdin=subprocess.DEVNULL, capture_output=True)
            ok = proc.returncode == 0
        except OSError:
            ok = False
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        _PROBED[exe] = ok
    return exe if _PROBED[exe] else None


def global_installs(driver) -> dict[str, tuple[str, str]]:
    """module -> (install tree in the sandbox, global install directory)
    of the modules of the sandbox installed globally (``install-<target>-id``
    of the module: its variant and its global install directory)."""
    bdir, target = driver.get("SCBI_BDIR"), driver.get("SCBI_TARGET")
    out: dict[str, tuple[str, str]] = {}
    try:
        modules = sorted(os.listdir(bdir))
    except OSError:
        return out
    for module in modules:
        try:
            with open(os.path.join(bdir, module, f"install-{target}-id"), errors="surrogateescape") as f:
                variant, idir = (f.read().splitlines() + ["", ""])[:2]
        except OSError:
            continue
        if not idir or idir.upper() == "NONE":
            continue
        tree = os.path.join(bdir, module, f"{target}-{variant}", "install")
        if os.path.isdir(tree):
            out[module] = (_real(tree), _real(idir))
    return out


class Isolation:
    """The bwrap namespace of a module: ``start`` runs the commands in it
    (until ``depcheck.stop_trace``), ``cleanup`` removes its files."""

    def __init__(self, exe: str, args: list[str], skel: str | None):
        self.exe = exe
        self.args = args
        self.skel = skel

    def start(self, network: bool = True) -> None:
        """The commands run in the namespace; ``network``: not cut."""
        from scbi.hooks import cmdlang

        inner = cmdlang.EXEC_WRAPPER
        prefix = [self.exe, "--die-with-parent", *([] if network else ["--unshare-net"]), *self.args, "--"]

        def wrapper(argv: list[str], exe: str) -> tuple[list[str], str]:
            if inner is not None:
                argv, exe = inner(argv, exe)
            return [*prefix, exe, *argv[1:]], self.exe

        cmdlang.EXEC_WRAPPER = wrapper

    def cleanup(self) -> None:
        if self.skel:
            shutil.rmtree(self.skel, ignore_errors=True)
            self.skel = None


@dataclass
class Options:
    """The ``isolate`` hook of a module and $SCBI_ISOLATE_PATHS."""

    #  the paths bound read-write
    paths: list[str] = field(default_factory=list)
    #  isolated at all (not ``none``)
    isolated: bool = True
    #  the network kept (``network``)
    network: bool = False


def options(builder, module: str, variant: str, tvdir: str) -> Options:
    d = builder.d
    values = d.runner().variant_values(
        module, variant, "isolate", [os.path.join(tvdir, "install"), d.get("SCBI_TARGET"), variant],
        d.plan, builder.modules_list)
    opts = Options()
    for v in words("\n".join(values)):
        if v.upper() == "NONE":
            opts.isolated = False
        elif v.lower() == "network":
            opts.network = True
        else:
            opts.paths.append(v)
    opts.paths += [p for p in (d.get("SCBI_ISOLATE_PATHS") or "").split(":") if p]
    return opts


def setup(builder, formodule: str, modref: str, module: str, variant: str, tvdir: str,
          opts: Options) -> Isolation | None:
    """The namespace of the module, None when it is not isolated (a
    message logged)."""
    from scbi import depcheck

    d = builder.d
    exe = bwrap(d)
    if exe is None:
        builder.ilog(module, *words("warning: bwrap not usable (user and network namespaces, bwrap >= 0.11),"
                                    " --check-deps:isolate without isolation"))
        return None
    if not opts.isolated:
        builder.ilog(module, *words("note: isolate hook none, built without isolation"))
        return None
    extra = opts.paths

    bdir = _real(d.get("SCBI_BDIR"))
    allowed = depcheck.allowed_modules(builder, formodule, modref)
    installs = global_installs(d)

    #  dest -> kind: tmpfs (hidden, private), view (the install trees of
    #  the dependencies), rw / ro (bind)
    hidden: set[str] = set()
    private: set[str] = set()
    for p in [*_TMP, d.get("TMPDIR") or "", d.get("HOME") or "", *_HIDDEN, bdir, d.get("SCBI_PREFIX") or "",
              *(idir for _tree, idir in installs.values())]:
        if p and os.path.isdir(p):
            rp = _real(p)
            if not _is_system(rp):
                hidden.add(rp)
                if p in (*_TMP, d.get("TMPDIR"), d.get("HOME")):
                    private.add(rp)

    #  the global install directories: the install trees of the
    #  dependencies (not the module itself: its tree changes while it is
    #  installed)
    views: dict[str, list[str]] = {}
    for m in sorted(allowed - {module}):
        if m in installs:
            tree, idir = installs[m]
            if not _is_system(idir) and (os.path.isdir(idir) or any(_under(idir, h) for h in hidden)):
                views.setdefault(idir, []).append(tree)

    binds: dict[str, str] = {}

    def bind_module(m: str, mode: str) -> None:
        mdir = os.path.join(bdir, m)
        if not os.path.isdir(mdir):
            return
        binds[_real(mdir)] = mode
        #  the directories it links to (flat sandbox, sources elsewhere)
        for e in os.scandir(mdir):
            if e.is_symlink():
                target = _real(e.path)
                if os.path.isdir(target) and not _under(target, _real(mdir)):
                    binds.setdefault(target, mode)

    bind_module(module, "rw")
    tv = _real(tvdir)
    if not _under(tv, _real(os.path.join(bdir, module))):
        binds[tv] = "rw"
    for m in sorted(allowed - {module}):
        bind_module(m, "ro")
    for p in extra:
        rp = _real(p)
        if not os.path.exists(rp):
            os.makedirs(rp, exist_ok=True)
        binds[rp] = "rw"

    #  a path hidden inside another hidden one (not a private one: it
    #  is writable) or inside a view: not needed (the view holds only the
    #  dependencies)
    covers = list(hidden - private) + list(views)
    hidden = {h for h in hidden if not any(c != h and _under(h, c) for c in covers)}

    #  a mount point inside a view (a read-only overlay) must exist in
    #  one of its trees: a skeleton tree holds the missing directories
    skel: str | None = None
    dests = list(hidden) + list(views) + list(binds)
    for v in sorted(views):
        for dest in dests:
            if dest == v or not _under(dest, v):
                continue
            rel = os.path.relpath(dest, v)
            if any(os.path.isdir(os.path.join(t, rel)) for t in views[v]):
                continue
            if skel is None:
                skel = tempfile.mkdtemp(prefix="scbi-isolate-")
            layer = os.path.join(skel, str(sorted(views).index(v)))
            os.makedirs(os.path.join(layer, rel), exist_ok=True)
            if layer not in views[v]:
                views[v].insert(0, layer)

    ops: list[tuple[int, int, str, list[str]]] = []
    for h in hidden:
        ops.append((h.count("/"), 0, h, ["--tmpfs", h]))
    for v, trees in views.items():
        if len(trees) == 1:
            ops.append((v.count("/"), 1, v, ["--ro-bind", trees[0], v]))
        else:
            args: list[str] = []
            for t in trees:
                args += ["--overlay-src", t]
            ops.append((v.count("/"), 1, v, [*args, "--ro-overlay", v]))
    for b, mode in binds.items():
        ops.append((b.count("/"), 2, b, ["--bind" if mode == "rw" else "--ro-bind", b, b]))
    args = ["--ro-bind", "/", "/", "--dev-bind", "/dev", "/dev"]
    for _depth, _rank, _dest, a in sorted(ops):
        args += a
    #  once the mount points inside are made
    for h in sorted(hidden - private):
        args += ["--remount-ro", h]

    #  the namespace, for information
    logs = os.path.join(tvdir, "logs")
    try:
        os.makedirs(logs, exist_ok=True)
        with open(os.path.join(logs, "isolate"), "w", errors="surrogateescape") as f:
            i = 0
            while i < len(args):
                n = 1 if args[i] in ("--ro-overlay", "--tmpfs", "--overlay-src", "--remount-ro") else 2
                f.write(" ".join(args[i:i + n + 1]) + "\n")
                i += n + 1
    except OSError:
        pass
    return Isolation(exe, args, skel)
