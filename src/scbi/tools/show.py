"""scbi show: information about modules and the build plan (port of
scbi-show).

Ported: --build-plan[:history][=regex], --module-ref[:version|:variant|
:full], --depends[:direct|:full], --externals[:only], --filter:*,
--no-version, --rdepends[:direct|:full|:plugins], usage; --resolved
(scbi.tools.resolved), --plan-diff (scbi.tools.plandiff).
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from scbi.bashcompat import read_lines_escaped, sort_lines, words
from scbi.getopt import error_text, getopt
from scbi.planview import display_build_plan
from scbi.plugin import formats

USAGE = """
SCBI-SHOW {version}

{argv0} show [options] [plug-in1 plug-in2...]

Displays information about modules without building anything: the build
plan once resolved, the dependencies of a module and the modules depending
on it, the variant and version selected, or the plug-in as the driver uses
it. The build of a plan can also be compared with the one of another plan,
frozen to the sources last built, or exported as JSON or as a software
bill of materials.

The option selects what is displayed. The plan and the target are the ones
of the build: give --plan=<name> or --target=<name> to use others.

Options:

   -h | --help             this help message
   -v | --version          display driver & plug-ins versions
      | --plugins=<dir>    specify the plugins' directory
   -e | --env=<name>       environment file .env-<name>.yaml
      | --depends[:n]      list module's dependencies: direct (default), full
      | --rdepends[:n]     list module's reverse dependencies: direct
                           (default), full, plugins (search the plug-ins
                           instead of the build plan)
      | --externals[:only] list module's external dependencies
      | --no-version       do not display modules/externals version
      | --filter:n         filter depends/external: all, dev or run
      | --build-plan[:history][=<modules>]
                           list current plan, with the origin of each
                           setting, for some modules (comma-separated)
      | --plan-diff=<plan> differences between the builds of the current
                           plan and of <plan>
      | --module-ref[:n]   display the reference of the modules: version,
                           variant or full (default)
      | --resolved         display the plug-in resolved for the module
      | --freeze           build plan pinned to the sources last built
      | --json             modules and dependencies graph (JSON)
      | --sbom             software bill of materials (CycloneDX JSON)
      | --archive-sha256   archive-sha256 lines of the archives
      | --stat             display some status of current setup

Examples:

   {argv0} show --build-plan                 the current build plan
   {argv0} show --depends:full c-gmp         all the dependencies of c-gmp
   {argv0} show --rdepends c-gmp             the modules using c-gmp
   {argv0} show --plan=ver --freeze mysoft   a plan to redo this build"""


def main(driver, args: list[str]) -> int | None:
    #  getopt -u ... -- $* (unquoted) then set -- $ALLOPTS
    opts, errors = getopt(words(" ".join(args)), "kld",
                          ["depends:direct,depends:full,depends,rdepends,build-plan::",
                           "rdepends:direct,rdepends:full,rdepends:plugins",
                           "build-plan:history::,externals,externals:only,no-version",
                           "filter:all,filter:dev,filter:runtime,module-ref",
                           "module-ref:version,module-ref:variant,module-ref:full,resolved",
                           "freeze,json,sbom,archive-sha256,plan-diff:"])
    if errors:
        sys.stdout.write(error_text(errors))
        print('try "scbi show --help" for more information.')
        return 1

    do_deps, do_ext, do_rdeps, list_ver, filt = driver.get("DO_DEPS") or "no", "no", "no", "yes", "all"
    rdeps_full, rdeps_plugins = False, False
    do_plan, plan_filter, do_mod_ver, do_resolved = "no", "", "no", False
    do_output = ""
    plan_diff = ""
    i = 0
    while i < len(opts):
        a = opts[i]
        nxt = opts[i + 1] if i + 1 < len(opts) else ""
        if a in ("--depends:direct", "--depends"):
            do_deps = "yes-direct"
        elif a == "--depends:full":
            do_deps = "yes"
        elif a in ("--rdepends", "--rdepends:direct", "--rdepends:full", "--rdepends:plugins"):
            do_rdeps = "yes"
            if a == "--rdepends:full":
                rdeps_full = True
            elif a == "--rdepends:plugins":
                rdeps_plugins = True
        elif a == "--externals:only":
            do_ext = "yes-only"
        elif a == "--externals":
            do_ext = "yes"
        elif a == "--no-version":
            list_ver = "no"
        elif a in ("--filter:all", "--filter:dev", "--filter:runtime"):
            filt = a.split(":", 1)[1]
        elif a in ("--build-plan:history", "--build-plan"):
            do_plan = "history" if a.endswith("history") else "yes"
            if nxt != "--":
                plan_filter = nxt
        elif a == "--resolved":
            do_resolved = True
        elif a == "--plan-diff":
            plan_diff = nxt
            i += 1
        elif a in ("--freeze", "--json", "--sbom", "--archive-sha256"):
            do_output = a[2:]
        elif a in ("--module-ref", "--module-ref:version", "--module-ref:variant", "--module-ref:full"):
            do_mod_ver = {"--module-ref": "full", "--module-ref:version": "ver",
                          "--module-ref:variant": "var", "--module-ref:full": "full"}[a]
            i += 1
        i += 1

    if driver.get("DO_HELP") == "yes":
        print(USAGE.format(version=driver.get("SCBI_VERSION"), argv0=driver.prog))
        return 0

    if do_ext != "no" and do_deps == "no":
        do_deps = "yes"

    if plan_diff:
        from scbi.tools import plandiff

        driver.set("DO_QUIET", "yes")
        return plandiff.diff(driver, plan_diff)

    if do_output:
        from scbi.build import Builder

        driver.set("DO_QUIET", "yes")
        builder = Builder(driver)
        if do_output == "freeze":
            from scbi.tools import freeze

            return freeze.freeze(driver, builder)
        if do_output == "archive-sha256":
            from scbi.tools import archivehash

            return archivehash.show(driver, builder)
        from scbi.tools import sbom

        return sbom.show(driver, builder, do_output)

    if do_deps != "no":
        driver.set("DO_DEPS", do_deps)
        driver.set("DO_QUIET", "yes")
        return show_depends(driver, do_deps, do_ext, list_ver, filt)

    if do_rdeps == "yes":
        if rdeps_plugins:
            return show_rdepends_plugins(driver, rdeps_full)
        return show_rdepends(driver, rdeps_full, list_ver)

    if do_resolved:
        from scbi.tools import resolved

        return resolved.show(driver, words(" ".join(driver.modules)))

    plan = driver.plan
    if do_mod_ver != "no":
        modules = words(" ".join(driver.modules))
        out = []
        for n, module in enumerate(modules):
            info = (plan.module_ref(module) + [""] * 4)[:4]
            _, variant, kind, ref = info
            if kind == "VERSION":
                ref = f"#{ref}"
            if do_mod_ver == "ver":
                text = ref
            elif do_mod_ver == "var":
                text = variant
            else:
                if ref == "NONE":
                    ref = ""
                text = (f"/{variant}" if variant else "") + (f":{ref}" if ref else "")
            #  echo -n $x (unquoted)
            out.append(" ".join(words(text)))
            if len(modules) > 1 and module != modules[-1]:
                out.append("\n")
        sys.stdout.write("".join(out))
        sys.stdout.flush()
        return 0

    if do_plan != "no":
        regex = f"({plan_filter.replace(',', '|')})" if plan_filter else ""
        for line in display_build_plan(plan, do_plan if do_plan == "history" else "yes", regex):
            print(line)
        return 0

    print(USAGE.format(version=driver.get("SCBI_VERSION"), argv0=driver.prog))
    return 0


def show_depends(driver, do_deps: str, do_ext: str, list_ver: str, filt: str) -> int:
    """--depends / --externals: for-all-modules-with-meta-ext with
    shw-register-depends-callback, then ``sort | uniq``."""
    from scbi.build import Builder
    from scbi.walker import Walker

    plan = driver.plan
    found: list[str] = []

    def callback(argv: list[str]) -> None:
        a = argv + [""] * max(0, 6 - len(argv))
        formodule, modref, level, depends_kind, is_ext = a[:5]
        is_build = "true" if depends_kind == "build" else "false"
        selext = do_ext != "no" or is_ext == "false"
        selbuild = "true" if filt in ("all", "dev") else "false"
        selected = selbuild == is_build or filt == "all"
        if do_deps == "yes-direct" and level != "1":
            selected = False
        if do_ext == "yes-only" and is_ext == "false":
            selected = False
        if not (selext and selected):
            return
        #  SCBI_FILTER is never "run" (the get-lib-for-dev case is dead code)
        mod = modref
        if list_ver == "yes":
            info = (plan.module_ref(modref, formodule) + [""] * 4)[:4]
            mod = module_label(driver, info[0], info[3], is_ext == "true", builder.is_host_dep(modref))
        found.extend(words(mod))

    builder = Builder(driver)
    walker = Walker(builder)
    res = 0
    for module in words(" ".join(driver.modules)):
        res = walker.walk("for-all-modules-with-meta-ext", callback, module,
                          name="shw-register-depends-callback")
    if res != 0:
        return 1
    _sort_uniq(driver, found)
    return 0


def module_label(driver, module: str, ref: str, external: bool, host: bool) -> str:
    """A module as --depends lists it: ``module[:version]``, an OS
    package with its version, ``host@`` for the build for the host in a
    cross build."""
    from scbi.walker import get_os_pkg_version

    if ref == "NONE":
        if external:
            v = get_os_pkg_version(driver, module)
            mod = f"{module}:{v}" if v else module
        else:
            mod = module
    else:
        mod = f"{module}:{ref}"
    return f"host@{mod}" if host else mod


def _sort_uniq(driver, items: list[str]) -> None:
    if items:
        #  sort | uniq (the locale order of sort)
        sys.stdout.write("".join(f"{m}\n" for m in sort_lines(items, driver.base_env(), unique=True)))
        sys.stdout.flush()


#  [[:space:]] of the Bash regexps
_SP = r"[ \t\n\r\f\v]"


def name_with_variants(plg: str, m: str, for_: str) -> str:
    """Port of ``get-name-with-variants``."""
    tag = ""
    if re.search(f"-cross{_SP}*$", m):
        tag += "cross"
        m = m.removesuffix("-cross")
    m = m.removeprefix(plg)
    m = m.removeprefix("-")
    v = m.replace("-", ".").replace(".common", "").replace("common.", "").replace("common", "")
    if v:
        if tag:
            tag += "/"
        tag += v
    if tag:
        tag = f" [{tag}]"
    if for_:
        for_ = f" ({for_})"
    return f"{plg}{tag}{for_}"


_DEPS_HOOK = re.compile(r"((pre|post)-)?(cross-)?(modules|depends)\(\)")


def deps_hooks(module: str, plugin: Path, found: list[str]) -> None:
    """Port of ``get-deps-hooks``: the hooks of a plug-in echoing
    ``module``."""
    pgname = plugin.name
    try:
        echo = re.compile(f"echo{_SP}*{module}{_SP}*$")
    except re.error:
        return
    check, current = False, ""
    try:
        text = plugin.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError:
        return
    for line in read_lines_escaped(text):
        if check:
            if echo.search(line):
                found.append(current)
            elif "}" in line:
                check = False
        if not check and _DEPS_HOOK.search(line):
            v = line.removeprefix("function ")
            v = v.removesuffix("()")
            if "modules" in line:
                v = v.removesuffix("-modules")
                current = name_with_variants(pgname, v, "modules")
            elif "build-depends" in line:
                v = v.removesuffix("-build-depends")
                current = name_with_variants(pgname, v, "build")
            elif "test-depends" in line:
                v = v.removesuffix("-test-depends")
                current = name_with_variants(pgname, v, "test")
            else:
                v = v.removesuffix("-depends")
                current = name_with_variants(pgname, v, "")
            check = True


#  hook -> label of the dependency kind (as get-deps-hooks)
_DEPENDS_FOR = {"depends": "", "build-depends": "build", "tests-depends": "test", "modules": "modules"}


def definition_depends_hooks(module: str, path: Path, found: list[str], cache: dict | None = None) -> None:
    """The hooks of a plug-in definition (any format) listing ``module`` (in
    a value, guarded or not), named as get-deps-hooks names those of a Bash
    plug-in."""
    from scbi.modref import strip_host
    from scbi.plugin import formats
    from scbi.plugin.model import PLAIN, Guarded, Values, guarded_branches

    pdef = cache.get(path) if cache is not None else None
    if pdef is None:
        try:
            pdef = formats.load(path)
        except (formats.PluginFormatError, OSError):
            return
        if cache is not None:
            cache[path] = pdef

    def values(items) -> list[str]:
        out: list[str] = []
        for it in items:
            if isinstance(it, Guarded):
                out += values(guarded_branches(it))
            elif isinstance(it, str):
                out.append(it)
        return out

    plg = pdef.name
    for key, body in pdef.hooks.items():
        if key.hook not in _DEPENDS_FOR or not isinstance(body, Values):
            continue
        #  host@<module>: the module too (its build for the host)
        if module not in [strip_host(v.strip()) for v in values(body.items)]:
            continue
        tag = "cross" if key.cross else ""
        if key.qualifier not in (PLAIN, "common"):
            tag += ("/" if tag else "") + key.qualifier
        for_ = _DEPENDS_FOR[key.hook]
        found.append(plg + (f" [{tag}]" if tag else "") + (f" ({for_})" if for_ else ""))


#  the label of a kind of dependency in --rdepends (default: none)
_RDEPENDS_LABEL = {"build": "build", "tests": "test", "modules": "modules"}


def show_rdepends(driver, full: bool, list_ver: str) -> int:
    """--rdepends[:direct|:full]: the modules of the build plan (or, without
    a plan, of the plug-ins directory) depending on the modules of the
    command line, as --depends lists them, with the kinds of dependency."""
    from scbi.build import Builder
    from scbi.tools import planwalk

    driver.set("DO_QUIET", "yes")
    builder = Builder(driver)
    deps, status = planwalk.rdepends(driver, builder, words(" ".join(driver.modules)), full)
    if status != 0:
        return 1
    found: list[str] = []
    for node, kinds in deps:
        if list_ver == "yes":
            mod = module_label(driver, node.module, node.ref, node.external, node.host)
        else:
            mod = ("host@" if node.host else "") + node.module
        labels = [_RDEPENDS_LABEL[k] for k in planwalk.RDEPENDS_KINDS if k in kinds]
        found.append(mod + (f" ({', '.join(labels)})" if labels else ""))
    _sort_uniq(driver, found)
    return 0


def show_rdepends_plugins(driver, full: bool) -> int:
    """--rdepends:plugins: port of ``get-rdepends`` for each module, then
    ``sort | uniq``. The plug-ins are the files whose text has a line
    ``echo <module>`` (grep -sE "echo *<module> *$" $SCBI_PLUGINS/*). With
    ``full``, the plug-ins found are looked up in turn."""
    found: list[str] = []
    seen: set[str] = set()
    todo = [(driver.plan.module_ref(modref) + [""])[0] for modref in words(" ".join(driver.modules))]
    while todo:
        new: list[str] = []
        for module in todo:
            seen.add(module)
            new += _rdepends_plugins(driver, module)
        found += new
        todo = []
        if full:
            #  the name of the plug-in of each line: <plug-in> [variants]
            #  (kind); the tests-depends are not transitive
            for line in new:
                name = line.split(" ", 1)[0]
                if line.endswith(" (test)"):
                    continue
                if name not in seen and name not in todo:
                    todo.append(name)
    _sort_uniq(driver, found)
    return 0


#  the plug-in definitions read by --rdepends:plugins
_DEFINITIONS: dict[Path, object] = {}


def _rdepends_plugins(driver, module: str) -> list[str]:
    """The plug-ins whose hooks name ``module`` (get-rdepends)."""
    plugins = Path(driver.get("SCBI_PLUGINS"))
    found: list[str] = []
    try:
        grep = re.compile(f"echo *{module} *$")
    except re.error:
        return found
    try:
        files = sorted(f for f in os.listdir(plugins) if not f.startswith("."))
    except OSError:
        files = []
    for name in files:
        path = plugins / name
        if not path.is_file():
            continue
        if formats.format_of(name) is not None:
            definition_depends_hooks(module, path, found, _DEFINITIONS)
            continue
        if formats.find(plugins, name) is not None:
            #  the definition file is the one in use
            continue
        try:
            lines = path.read_text(errors="surrogateescape").splitlines()
        except OSError:
            continue
        for line in lines:
            if grep.search(line):
                deps_hooks(module, path, found)
    return found
