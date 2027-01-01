"""Dependency walker: port of ``_internal_for-all-modules`` and its
``for-all-modules*`` entry points (scripts.d/5_tools), plus the package
queries of scripts.d/6_distpkg it needs (``get-pkg-name``,
``get-pkg-version``).

The callback is a Python callable receiving the argument list the Bash
callback would get, after word splitting: FORMODULE MODREF LEVEL
DEPENDS_KIND IS_EXT IS_META IS_AGG [extra...].

Bash semantics kept on purpose:
- every argument is passed unquoted (an external package alias expanding
  to several packages shifts the callback arguments; an empty aggregate
  mode drops an argument, ``shift 10`` then fails and the extra arguments
  are the whole argument list);
- ``for ...; do walk; done || res=1``: only the status of the last
  iteration counts;
- the checked set is reset by each entry point, the recursion tree
  (SCBI_RECTREE) is global.
"""

from __future__ import annotations

from typing import Callable, Optional

from scbi.bashcompat import words
from scbi.errors import Exit
from scbi.plugin.resolve import get_hook

#  Optional: a runtime alias, X | None needs Python 3.10
Callback = Callable[[list[str]], Optional[int]]

#  WITH_META WITH_DEPS WITH_EXT DEPTH(None: 99999 or 1 if --depends direct)
#  DEPENDS_KIND, per for-all-modules* entry point
ENTRY_POINTS = {
    "for-all-modules": ("false", "both", "false", None, "default"),
    "for-all-modules-ext": ("false", "both", "true", None, "default"),
    "for-all-modules-with-meta": ("true", "both", "false", None, "default"),
    "for-all-modules-depends-with-meta": ("true", "deps", "false", None, "default"),
    "for-all-modules-with-meta-ext": ("true", "both", "true", None, "default"),
    "for-all-direct-modules-with-meta-ext": ("true", "both", "true", 1, "default"),
    "for-all-modules-build-depends-with-meta": ("true", "build-deps-1", "false", 99999, "build"),
    "for-all-modules-tests-depends-with-meta": ("true", "tests-deps", "false", 999999, "tests"),
    #  the OS packages listed, not checked (scbi sysroot)
    "for-all-modules-tests-depends-with-meta-ext": ("true", "tests-deps", "true", 999999, "tests"),
}


def array(driver, name: str) -> dict[str, str]:
    entry = driver.sv.arrays.get(name)
    return entry[1] if entry else {}


#  the kinds of dependencies (walker kinds and hook names) whose OS
#  packages are the ones of the host in a cross build: the tools running
#  during the build
HOST_KINDS = ("build", "build-depends")


def target_side(driver, kind: str = "default") -> bool:
    """The OS packages of a dependency of kind ``kind`` (``default``,
    ``build``, ``tests`` or a hook name) are the ones of the target
    distribution: a cross build with a target distribution
    (SCBI_TARGET_OS_NAME), not a build dependency. Otherwise they are
    the ones of the host."""
    return bool(driver.get("SCBI_TARGET_OS_NAME")) and kind not in HOST_KINDS


def _side(target: bool) -> tuple[str, str]:
    """The arrays of the packages and of the aliases of a side."""
    return ("SCBI_TARGET_PKGS", "SCBI_TARGET_ALIAS") if target else ("SCBI_PKGS", "SCBI_ALIAS")


def get_pkg_name(driver, pkg: str, target: bool = False) -> str:
    """Port of ``get-pkg-name``: an ``os@-`` alias is looked up in
    SCBI_ALIAS, SCBI_TARGET_ALIAS for the target distribution (echoed
    unquoted)."""
    if pkg[:4] == "os@-":
        key = pkg.removesuffix(":[v]")
        return " ".join(words(array(driver, _side(target)[1]).get(key, "")))
    return pkg


def unknown_alias(driver, pkg: str, target: bool = False) -> bool:
    """An ``os@-`` alias missing from SCBI_ALIAS (SCBI_TARGET_ALIAS for
    the target), not one with an empty value: no package needed on this
    distribution."""
    return pkg[:4] == "os@-" and pkg.removesuffix(":[v]") not in array(driver, _side(target)[1])


def get_pkg_version(driver, pkg: str, target: bool = False) -> str:
    """Port of ``get-pkg-version``."""
    return " ".join(words(array(driver, _side(target)[0]).get(get_pkg_name(driver, pkg, target), "")))


def get_os_pkg_version(driver, pkg: str) -> str:
    """The version of an OS package listed by the walker (a package of the
    target distribution or of the host, by its name): in a cross build
    with a target distribution, the version installed in the sysroot,
    else the one of the host."""
    if driver.get("SCBI_TARGET_OS_NAME"):
        version = get_pkg_version(driver, pkg, True)
        if version:
            return version
    return get_pkg_version(driver, pkg)


class Walker:
    def __init__(self, builder):
        self.b = builder
        self.d = builder.d
        self.rectree: list[str] = []
        self.checked: set[str] = set()

    # ------------------------------------------------------------ helpers

    def module_info(self, modref: str, formodule: str | None = None) -> list[str]:
        if formodule is None:
            info = self.d.plan.module_ref(modref)
        else:
            info = self.d.plan.module_ref(modref, formodule)
        return (info + [""] * 4)[:4]

    def load_module(self, modref: str) -> bool:
        """Port of ``load-module`` (status: plug-in found)."""
        module, variant = self.module_info(modref)[:2]
        if not self.d.registry.load_module(module):
            return False
        self.b.load_module(module, variant)
        return True

    def aggregate_mode(self, modref: str) -> str:
        """Port of ``is-meta-aggregate-module`` (the result variable is
        left empty when the module is not an aggregate)."""
        module, variant = self.module_info(modref)[:2]
        if not self.d.registry.loaded.get(module):
            self.load_module(modref)
        return self.d.registry.loaded.get(f"{module}.{variant}.agg", "")

    def check_pkg(self, module: str, ref: str, target: bool = False) -> int:
        """``check-pkg`` (queries the OS packages, scbi.ospkg; ``target``:
        the packages of the target distribution)."""
        from scbi import ospkg

        return ospkg.OsPackages(self.d, target).check_pkg(f"{module}:{ref}", self.b.out)

    # ------------------------------------------------------------ walker

    def walk(self, entry: str, callback: Callback, modref: str, *extra: str, name: str = "callback",
             formodule: str = "@root") -> int:
        """``<entry> CALLBACK MODREF extra...`` (a for-all-modules* entry
        point); returns the status. ``name`` is the name of the callback
        in Bash (it ends in the callback arguments when ``shift 10``
        fails). ``formodule``: the plug-in depending on ``modref`` (its
        reference in the build plan, @for), the command line by default."""
        with_meta, with_deps, with_ext, depth, kind = ENTRY_POINTS[entry]
        if depth is None:
            #  --depends (direct): only the level 1 is listed. Walking deeper
            #  would mark a direct dependency first reached as a dependency
            #  of another one as visited, it would then be skipped at level 1
            depth = 1 if self.d.get("DO_DEPS") == "yes-direct" else 99999
        self.checked = set()
        args = [*words(name), with_meta, with_deps, with_ext, str(depth), "0", kind,
                *words(modref), formodule, "false", *[w for x in extra for w in words(x)]]
        return self._internal(callback, args)

    def _call(self, callback: Callback, argv: list[str]) -> int:
        res = callback(argv)
        return 0 if res is None else res

    def _internal(self, callback: Callback, args: list[str]) -> int:
        #  args: the positional parameters $1... (CALLBACK first)
        a = args + [""] * max(0, 10 - len(args))
        cbname, with_meta, with_deps, with_ext, depth, level, depends_kind, modref, formodule, is_aggregated = a[:10]
        #  shift 10 (fails, nothing shifted, with fewer arguments)
        rest = args[10:] if len(args) >= 10 else list(args)

        is_agg = "false"
        if is_aggregated == "recursive":
            is_agg = "true"
        elif is_aggregated == "direct":
            is_agg = "true"
            is_aggregated = "false"

        r_deps, r_bdeps, r_tdeps = "yes", "yes", "no"
        if with_deps == "deps":
            r_bdeps = "no"
        elif with_deps == "tests-deps":
            r_deps, r_bdeps, r_tdeps = "no", "no", "yes"
        elif with_deps in ("build-deps", "build-deps-1"):
            r_deps = "no"

        if _int(level) > _int(depth):
            return 0

        module, variant, _kind, ref = self.module_info(modref, formodule)
        if ref == "skip":
            return 0

        nextl = str(_int(level) + 1)

        #  host@ in a cross build: the build for the host, a distinct build
        #  (a module may need its own build for the host: a compiler, a
        #  code generator), its dependencies not walked here
        if module in self.rectree and not self.b.is_host_dep(modref):
            log = self.d.log
            log.elog(module, "recursive", "dependencies", "detected")
            tree = self.rectree
            for i in range(len(tree) - 1):
                log.elog(module, f" ⦁ {tree[i]}", "%B%t→%c", *words(tree[i + 1]))
            log.elog(module, f" ⦁ {tree[-1] if tree else ''}", "%B%t→%c", *words(module))
            raise Exit(1)

        is_meta = "false"
        mkey = f"{modref}:{depends_kind}"
        if mkey in self.checked:
            return 0
        self.checked.add(mkey)

        def emit(name: str) -> int:
            return self._call(callback, [*words(formodule), *words(name), *words(level),
                                         *words(depends_kind), *words(ext), *words(is_meta),
                                         *words(is_agg), *[w for x in rest for w in words(x)]])

        if self.b.is_host_dep(modref):
            #  host@ in a cross build: the build of the module for the host,
            #  its dependencies are the ones of that build (not walked)
            ext = "false"
            self.load_module(modref)
            emit(modref)
            return 0

        if self.load_module(modref):
            ext = "false"
            self.rectree.append(module)
            res = 0
            prefix, target = self.d.get("SCBI_PREFIX"), self.d.get("SCBI_TARGET")
            mods = "\n".join(self.d.runner().variant_values(
                module, variant, "modules", [prefix, target, variant],
                self.d.plan, self.b.modules_list)).strip("\n")
            if mods:
                is_meta = "true"

            def recurse(items: list[list[str]]) -> int:
                status = 0
                for item in items:
                    status = self._internal(callback, item)
                return status

            if with_meta == "true" and is_meta == "true":
                nxl = nextl if self.d.get("DO_DEPS") == "yes-direct" else level
                #  false when not an aggregate: the Bash driver left it
                #  empty (a typo), the arguments were then shifted and
                #  appended to the ones of the callback
                amode = self.aggregate_mode(modref) or "false"
                if recurse([[cbname, with_meta, with_deps, with_ext, depth, nxl, depends_kind,
                             dmodule, module, *words(amode), *rest]
                            for dmodule in words(mods)]) != 0:
                    res = 1
                if res == 0:
                    emit(modref)
                self.rectree.pop()
                return res

            if r_deps == "yes":  # noqa: SIM102 (as the build-depends one)
                if recurse([[cbname, with_meta, with_deps, with_ext, depth, nextl, "default",
                             dmodule, module, *words(is_aggregated), *rest]
                            for dmodule in self.b.get_all_depends(module, variant, "depends")]) != 0:
                    res = 1

            if res == 0 and r_bdeps == "yes":
                nextd = "deps" if with_deps == "build-deps-1" else with_deps
                if recurse([[cbname, with_meta, nextd, with_ext, depth, nextl, "build",
                             dmodule, module, *words(is_aggregated), *rest]
                            for dmodule in self.b.get_all_depends(module, variant, "build-depends")]) != 0:
                    res = 1

            if res == 0 and r_tdeps == "yes":  # noqa: SIM102 (as the build-depends one)
                if recurse([[cbname, with_meta, with_deps, with_ext, depth, nextl, "tests",
                             dmodule, module, *words(is_aggregated), *rest]
                            for dmodule in self.b.get_all_depends(module, variant, "tests-depends")]) != 0:
                    res = 1

            if res == 0:
                emit(modref)
            self.rectree.pop()
            return res

        #  not a plug-in: an external dependency (an OS package of the
        #  target distribution or of the host, depending on its kind)
        ext = "true"
        target = target_side(self.d, depends_kind)
        if with_ext == "true":
            pkgname = get_pkg_name(self.d, modref, target)
            if pkgname:
                emit(pkgname)
        else:
            if self.check_pkg(module, ref, target) == 1 and self.d.get("DO_WARNING_EXTERNAL") == "no":
                raise Exit(1)
        return 0


def _int(value: str) -> int:
    try:
        return int(value)
    except ValueError:
        return 0


def visit_build(builder, modrefs: list[str], built: Callable[[str, str, str], None] | None = None,
                reached: Callable[[str, str], None] | None = None, deps: bool = True) -> None:
    """Same walk as the build of ``modrefs`` (Builder.handle_module,
    scbi.parallel), with --deps or not (``deps``). ``built`` is called once
    per module built, before its dependencies: (the plug-in needing it or
    @root, module, variant); ``reached`` each time a module is reached:
    (``module+variant+ref``, the depends kind). The modules of a meta-module
    with a plan hook, resolved with another build plan, are not walked. An
    error stops the walk: it is reported when the module is built."""
    d = builder.d
    reg = d.registry
    seen: set[str] = set()
    hooks = [("build-depends", "build"), ("depends", "default")]
    if d.get("DO_TEST") != "no":
        hooks.append(("tests-depends", "tests"))
    args = [d.get("SCBI_PREFIX"), d.get("SCBI_TARGET")]

    def visit(formodule: str, modref: str, kind: str) -> None:
        module, variant, _kind, ref = (d.plan.module_ref(modref, formodule) + [""] * 4)[:4]
        if ref == "skip" or reg.plugin_file(module) is None or builder.is_host_dep(modref):
            return
        key = f"{module}+{variant}+{ref}"
        if reached is not None:
            reached(key, kind)
        if key in seen:
            return
        seen.add(key)
        builder.load_module(module, variant)
        runner = d.runner()
        if formodule != "@root" and (runner.hook_value(
                module, variant, "only-explicit-build", [*args, variant], d.plan,
                builder.modules_list) or "").upper() in ("TRUE", "YES"):
            return
        if built is not None:
            built(formodule, module, variant)
        if reg.loaded.get(f"{module}.{variant}") == "meta":
            if deps:
                for m in builder.get_all_depends(module, variant, "build-depends"):
                    visit(module, m, "build")
            elif any(get_hook(reg, module, variant, step, runner.cross) for step in ("setup", "wrapup")):
                #  only its steps are run (Builder.handle_meta_module)
                return
            if get_hook(reg, module, variant, "plan", runner.cross):
                return
            for m in words("\n".join(runner.variant_values(
                    module, variant, "modules", [*args, variant], d.plan, builder.modules_list))):
                visit(module, m, "default")
            return
        if not deps:
            return
        for hook, dkind in hooks:
            for m in builder.get_all_depends(module, variant, hook):
                visit(module, m, dkind)

    try:
        for m in modrefs:
            visit("@root", m, "default")
    except Exit:
        #  reported when the module is built
        pass


def default_modules(builder, modrefs: list[str]) -> set[str]:
    """The modules (``module+variant+ref``) which are a default dependency
    (``depends``, ``modules`` or the command line) of a module of a build
    with --deps of ``modrefs``: for the final step, run once per module
    when it is first reached, maybe as a build or tests dependency."""
    found: set[str] = set()

    def reached(key: str, kind: str) -> None:
        if kind == "default":
            found.add(key)

    visit_build(builder, modrefs, reached=reached)
    return found


def unsupported_targets(builder, modrefs: list[str]) -> list[tuple[str, str]]:
    """The modules of the build of ``modrefs`` which cannot be built for the
    target (``targets`` hook): (module, error)."""
    found: list[tuple[str, str]] = []

    def built(formodule: str, module: str, variant: str) -> None:
        error = builder.target_error(formodule, module, variant)
        if error:
            found.append((module, error))

    visit_build(builder, modrefs, built, deps=builder.get("DEPS") == "yes")
    return found


def build_order(builder, modrefs: list[str]) -> list[str]:
    """The modules of the command line in an order where none is a
    dependency (direct or not: dependencies, build dependencies, modules
    of meta-modules) of a module before it: the given order is kept
    except where a module must come later. Used without --deps, the
    dependencies are then not built by the driver. On an error of the
    walk (a recursive dependency...) the given order is returned."""
    d = builder.d
    if len(modrefs) < 2:
        return list(modrefs)

    def name(modref: str, formodule: str = "@root") -> str:
        return (d.plan.module_ref(modref, formodule) + [""])[0]

    names = [name(m) for m in modrefs]
    deps: dict[int, set[str]] = {}
    for i, modref in enumerate(modrefs):
        found: set[str] = set()

        def callback(argv: list[str]) -> None:
            a = argv + [""] * max(0, 5 - len(argv))
            formodule, dep, is_ext = a[0], a[1], a[4]
            #  a host@ dependency of a cross build is not built for the target
            if is_ext != "true" and not builder.is_host_dep(dep):
                found.add(name(dep, formodule))  # noqa: B023

        try:
            if Walker(builder).walk("for-all-modules-with-meta-ext", callback, modref,
                                    name="build-order-callback") != 0:
                return list(modrefs)
        except Exit:
            return list(modrefs)
        found.discard(names[i])
        deps[i] = found

    #  stable topological sort: the first module (in the given order) whose
    #  dependencies among the remaining modules are all placed
    order: list[int] = []
    remaining = list(range(len(modrefs)))
    while remaining:
        left = {names[j] for j in remaining}
        for i in remaining:
            if not (deps[i] & (left - {names[i]})):
                break
        else:
            #  a cycle between modules of the command line: as given
            order += remaining
            break
        order.append(i)
        remaining.remove(i)
    return [modrefs[i] for i in order]
