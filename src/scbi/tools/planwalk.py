"""The modules of a build, for scbi show --freeze, --json and --sbom: the
walk of the dependencies of the modules (meta-modules and OS packages
included) with their module reference resolved in the build plan, and the
source reference recorded in the sandbox by their last build."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from scbi.bashcompat import assoc_keys, words
from scbi.modref import is_host_prefixed, strip_host

#  the parent of a module of the command line
ROOT = "@root"


@dataclass
class Node:
    """A module of the build (or an OS package, ``external``)."""

    module: str
    variant: str = "default"
    kind: str = "NONE"
    ref: str = "NONE"
    #  the plug-ins depending on it, with the kind of dependency
    #  (default, build, tests, modules), ROOT for the command line
    parents: list[tuple[str, str]] = field(default_factory=list)
    external: bool = False
    meta: bool = False
    #  host@ dependency of a cross build (the build for the host)
    host: bool = False
    #  the key of the build plan giving its reference (module or
    #  <for-module>=module)
    plan_key: str = ""

    @property
    def keep(self) -> bool:
        return self.ref.startswith("keep:")

    @property
    def version(self) -> str:
        """The version of the reference (keep: removed)."""
        return self.ref[len("keep:"):] if self.keep else self.ref


@dataclass(frozen=True)
class SourceRef:
    """A line of the source-ref file of a module (handle-sources):
    ``<module> <origin> <ref> <id-kind> <id>``; origin is the VCS label
    (git, mercurial, subversion), archive or none."""

    origin: str
    ref: str
    id_kind: str
    id: str


def plan_modules(driver) -> list[str]:
    """The modules of the build plan (not the @for, skipped nor kept
    entries), replaced by their replacement (scbi.plugin.replace)."""
    plan = driver.plan
    mods = [driver.registry.replacement(m) for m in assoc_keys(plan.modver)
            if "=" not in m and not m.endswith((".skip", ".keep")) and plan.modver.get(f"{m}.skip") != "yes"]
    return list(dict.fromkeys(mods))


def root_modules(driver) -> list[str]:
    """The modules of the command line or, without any, the modules of
    the build plan."""
    mods = words(" ".join(driver.modules))
    return mods if mods else plan_modules(driver)


def walk(driver, builder, roots: list[str], tests: bool = False,
         skip_errors: bool = False) -> tuple[list[Node], int]:
    """The modules needed by ``roots`` (themselves included), the
    dependencies first; returns (nodes, status). The dependencies of the
    build (depends, build-depends, modules of meta-modules) are walked, not
    the ones of the testsuites: with ``tests`` the direct tests-depends of
    each module are added (kind "tests"), not walked. With
    ``skip_errors`` a root whose walk fails is skipped (status 0)."""
    from scbi.errors import Exit
    from scbi.walker import Walker, get_pkg_name, target_side

    plan = driver.plan
    nodes: dict[str, Node] = {}
    order: list[str] = []
    #  the meta-modules: the parent of their modules (the walker gives the
    #  kind "default" to them)
    metas: set[str] = set()

    def add(key: str, node: Node) -> Node:
        if key not in nodes:
            nodes[key] = node
            order.append(key)
        return nodes[key]

    def callback(argv: list[str]) -> None:
        #  FORMODULE NAME... LEVEL DEPENDS_KIND IS_EXT IS_META IS_AGG: an
        #  external alias may expand to several package names
        if len(argv) < 6:
            return
        formodule, names = argv[0], argv[1:-5]
        depends_kind, is_ext, is_meta = argv[-4], argv[-3], argv[-2]
        parent = (formodule, "modules" if formodule in metas and depends_kind != "tests" else depends_kind)
        if is_ext == "true":
            for name in names:
                node = add(f"os:{name}", Node(module=name, external=True))
                if parent not in node.parents:
                    node.parents.append(parent)
            return
        modref = " ".join(names)
        info = (plan.module_ref(strip_host(modref), formodule) + [""] * 4)[:4]
        module, variant, kind, ref = info
        fkey = f"{formodule}={module}"
        plan_key = fkey if plan.modver.get(fkey) else module
        host = builder.is_host_dep(modref) if is_host_prefixed(modref) else False
        key = ("host@" if host else "") + plan_key
        node = add(key, Node(module=module, variant=variant, kind=kind, ref=ref, host=host,
                             meta=is_meta == "true", plan_key=plan_key))
        if node.meta:
            metas.add(module)
        if parent not in node.parents:
            node.parents.append(parent)

    def run(fn, *args, **kw) -> int:
        if not skip_errors:
            return fn(*args, **kw)
        log = driver.log
        log.muted = True
        try:
            fn(*args, **kw)
        except Exit:
            pass
        finally:
            log.muted = False
        return 0

    status = 0
    for modref in roots:
        #  the modules of a meta-module are walked before it: it must be
        #  known as a meta-module first
        run(_mark_metas, driver, builder, modref, metas)
        if run(Walker(builder).walk, "for-all-modules-with-meta-ext", callback, modref,
               name="planwalk-callback") != 0:
            status = 1

    #  the walker visits a module once: the edges from its other parents (a
    #  module needed by several ones) are found by a walk of the direct
    #  dependencies of each module
    for key in order:
        node = nodes[key]
        if node.external or node.host:
            continue
        formodule = node.plan_key.split("=", 1)[0] if "=" in node.plan_key else ROOT

        def direct(argv: list[str], formodule: str = formodule) -> None:
            #  not the module itself (at level 0, for its own parent)
            if len(argv) >= 6 and argv[-5] == "0" and argv[0] == formodule:
                return
            callback(argv)

        if run(Walker(builder).walk, "for-all-direct-modules-with-meta-ext", direct, node.module,
               name="planwalk-callback", formodule=formodule) != 0:
            status = 1
        if tests:
            for dep in builder.get_all_depends(node.module, node.variant, "tests-depends"):
                if driver.registry.plugin_file(strip_host(dep)) is None:
                    callback([node.module, *words(get_pkg_name(driver, dep, target_side(driver, "tests"))),
                              "1", "tests", "true",
                              "false", "false"])
                else:
                    callback([node.module, dep, "1", "tests", "false", "false", "false"])
    return [nodes[k] for k in order], status


#  the order of the kinds of dependency in a label of scbi show --rdepends
#  (default: no label)
RDEPENDS_KINDS = ("build", "tests", "modules")


def _target_matches(node: Node, target: str) -> bool:
    """Whether ``node`` is the module of ``target`` (a module reference of
    the command line): the variant and version are checked when given,
    host@ selects the build for the host. An OS package is matched by its
    name."""
    if node.external:
        return not is_host_prefixed(target) and node.module == target
    from scbi.modref import parse_module_ref

    host = is_host_prefixed(target)
    ref = parse_module_ref(target)
    plain = strip_host(target)
    if node.module != ref.module or (host and not node.host):
        return False
    if "/" in plain.split(":", 1)[0] and node.variant != ref.variant:
        return False
    return ":" not in plain or node.version == ref.version


def rdepends(driver, builder, targets: list[str], full: bool) -> tuple[list[tuple[Node, set[str]]], int]:
    """The modules of the build plan (and of their dependencies) depending
    on the modules ``targets``, directly or, with ``full``, through other
    modules (the tests-depends count for a direct dependency only); returns
    the dependents with the kinds of their dependencies (default, build,
    tests, modules) in the order of the walk, and the status. Without a
    build plan the modules are the plug-ins of the plug-ins directory (the
    ones failing to be walked are ignored)."""
    from scbi.plugin import formats
    from scbi.walker import get_pkg_name

    roots = plan_modules(driver)
    skip_errors = not roots
    if not roots:
        plugins = driver.get("SCBI_PLUGINS")
        try:
            names = sorted(os.listdir(plugins))
        except OSError:
            names = []
        roots = [formats.module_name(n) for n in names
                 if not n.startswith(".") and formats.format_of(n) is not None]
    nodes, status = walk(driver, builder, roots, tests=True, skip_errors=skip_errors)
    if status != 0:
        return [], status

    #  a plug-in name -> its node (the parents are plug-in names)
    by_name: dict[str, Node] = {}
    for n in nodes:
        if not n.external and not n.host:
            by_name.setdefault(n.module, n)
    #  the dependents of each node: (node, kind)
    rev: dict[int, list[tuple[Node, str]]] = {}
    for n in nodes:
        for parent, kind in n.parents:
            p = by_name.get(parent)
            if p is not None:
                rev.setdefault(id(n), []).append((p, kind))

    #  an OS package alias (os@-...) is matched by its package names
    #  (in a cross build, its packages on the host and on the target)
    wanted = [w for t in targets for w in ([t] if t[:4] != "os@-" else
                                           words(get_pkg_name(driver, t)) + words(get_pkg_name(driver, t, True)))]
    matched = [n for n in nodes if any(_target_matches(n, t) for t in wanted)]
    targets_ids = {id(n) for n in matched}
    found: dict[int, set[str]] = {}
    order: list[Node] = []
    seen = set(targets_ids)
    frontier = matched
    while frontier:
        nxt = []
        for c in frontier:
            for p, kind in rev.get(id(c), []):
                if kind == "tests" and id(c) not in targets_ids:
                    continue
                if id(p) not in found:
                    found[id(p)] = set()
                    order.append(p)
                found[id(p)].add(kind)
                if full and kind != "tests" and id(p) not in seen:
                    seen.add(id(p))
                    nxt.append(p)
        frontier = nxt
    return [(n, found[id(n)]) for n in order], 0


def _mark_metas(driver, builder, modref: str, metas: set[str]) -> None:
    """The meta-modules among the modules of the build (needed before the
    walk reaches their modules)."""
    from scbi.walker import Walker

    def callback(argv: list[str]) -> None:
        if len(argv) >= 6 and argv[-3] == "false" and argv[-2] == "true":
            info = (driver.plan.module_ref(strip_host(" ".join(argv[1:-5])), argv[0]) + [""])
            metas.add(info[0])

    #  -ext: the OS packages are listed, not checked (a missing one would
    #  stop the walk)
    Walker(builder).walk("for-all-modules-with-meta-ext", callback, modref, name="planwalk-meta-callback")


def source_ref(driver, module: str) -> SourceRef | None:
    """The source reference of the last build of ``module`` in the
    sandbox (None when not built, or without sources: a meta-module)."""
    path = os.path.join(driver.get("SCBI_BDIR"), module, "source-ref")
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    for line in lines:
        f = line.split()
        #  a meta-module aggregating others has their lines, not its own
        if len(f) >= 3 and f[0] == module:
            return SourceRef(f[1], f[2], f[3] if len(f) > 3 else "", " ".join(f[4:]))
    return None


def format_ref(module: str, variant: str, kind: str, ref: str) -> str:
    """``module[/variant][:version]`` (# for an archive version)."""
    text = module
    if variant and variant != "default":
        text += f"/{variant}"
    if ref and ref != "NONE":
        text += f":#{ref}" if kind == "VERSION" else f":{ref}"
    return text
