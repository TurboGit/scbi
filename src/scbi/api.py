"""Using SCBI from a Python script.

A :class:`Session` sets the driver up as ``scbi`` does for a sub-command
(plug-ins directory, environment file, ini files, OS discriminants, build
plan resolved), quietly, then gives access to the settings, the plug-ins,
their dependencies, the functions of the plug-ins, the build plan and the
records of the builds of the sandbox::

    from scbi.api import Session

    with Session(plugins="~/dev/scbi/scripts.d", plan="dev") as s:
        print(s.version, s.os_name, s.discriminants)
        for dep in s.dependencies("c-gtk3"):
            print(dep.name, dep.kind, dep.variant, dep.version)
        for node in s.walk(["c-gtk3"]):
            print(node.module, node.version)
        status, out = s.call_function("c-gtk3", "ctest-dir")

Nothing is built: the session only reads. The demos of the tools
directory of the repository use this module (doc/scbi.tex, Python API).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from scbi.bashcompat import assoc_keys, words
from scbi.errors import Exit
from scbi.modref import ModuleRef, parse_module_ref, strip_host
from scbi.state import SourceRef
from scbi.tools.planwalk import Node

__all__ = ["BuildInfo", "Dependency", "Error", "ModuleRef", "Node", "PluginInfo", "Session", "SourceRef"]

#  the dependency hooks and the kind of their dependencies
DEPENDS_KINDS = {"depends": "default", "build-depends": "build", "tests-depends": "tests"}


class Error(Exception):
    """A session could not be set up, or a request failed (the driver
    messages are already reported)."""


@dataclass(frozen=True)
class PluginInfo:
    """A plug-in (scbi.plugin.model), as loaded by the driver."""

    name: str
    #  the definition file
    file: Path
    #  the plug-ins it inherits, recursively (not itself)
    inherits: tuple[str, ...]
    #  the hooks it defines (inherited ones included), sorted
    hooks: tuple[str, ...]
    #  the variants named in its hooks or composite variants, sorted
    variants: tuple[str, ...]
    #  the functions callable from its hooks (functions:)
    functions: tuple[str, ...]
    #  its variables (vars:), as written
    variables: dict[str, str | tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Dependency:
    """A direct dependency of a module."""

    #  the module name, or the os@- alias of an OS package
    name: str
    #  default (depends), build (build-depends) or tests (tests-depends)
    kind: str
    #  an OS package (no plug-in)
    external: bool = False
    #  a plug-in: its variant and version in the build plan (NONE: none
    #  given); an OS package: "" and the installed versions of its
    #  packages ("" when one is not installed)
    variant: str = ""
    version: str = ""
    #  host@: a module built for the host (cross builds)
    host: bool = False
    #  an OS package: the distribution packages (several for an os@-
    #  alias, none for an alias without package on this distribution)
    #  and their installed versions ("": not installed)
    packages: tuple[str, ...] = ()
    installed: tuple[str, ...] = ()
    #  the reference as written in the plug-in
    ref: str = ""


@dataclass(frozen=True)
class BuildInfo:
    """The records of the last build of a module (its build directory)."""

    module: str
    variant: str
    target: str
    #  all the steps are done; else the ids are the ones of the build
    #  which failed or was stopped
    complete: bool
    source_id: str = ""
    build_id: str = ""
    #  its sources, several for an aggregate meta-module
    sources: tuple[SourceRef, ...] = ()
    #  the build ids of its dependencies: (module, build id)
    dependencies: tuple[tuple[str, str], ...] = ()
    #  the steps run: name -> done, failed or skipped
    steps: dict[str, str] = field(default_factory=dict)
    #  the global prefix this build is installed in, "" when it is not
    prefix: str = ""


#  qualifiers of a hook which are not variants
_NOT_VARIANTS = ("", "_", "common", "default")


class Session:
    """The driver set up for a script.

    ``plugins``: the plug-ins directory (default: $SCBI_PLUGINS, else
    ~/.config/scbi), ``env``: the environment file name (``-e``),
    ``plan``: the build plan (``--plan=``), ``target``, ``build_dir``;
    ``modules``: module references setting their variant/version in the
    plan (as on the command line); ``options``: other options of the
    command line (``--ini=...``, ``--enable-...``); ``environ``: the
    process environment (default: os.environ).
    """

    def __init__(self, plugins: str | os.PathLike | None = None, env: str | None = None,
                 plan: str | None = None, target: str | None = None,
                 build_dir: str | os.PathLike | None = None, modules: Iterable[str] = (),
                 options: Iterable[str] = (), environ: dict[str, str] | None = None):
        from scbi.driver import Driver

        args: list[str] = []
        if plugins is not None:
            args.append(f"--plugins={os.path.abspath(os.path.expanduser(plugins))}")
        if env:
            args.append(f"--env={env}")
        if plan:
            args.append(f"--plan={plan}")
        if target:
            args.append(f"--target={target}")
        if build_dir is not None:
            args.append(f"--build-dir={os.path.abspath(os.path.expanduser(build_dir))}")
        args += list(options)
        args += list(modules)
        self.driver = Driver(os.environ.get("SCBI_ARGV0", "scbi"), environ)
        self._builder = None
        try:
            self.driver.setup_session(args)
        except Exit as e:
            self.close()
            raise Error(f"cannot set up SCBI (status {e.status})") from None

    # ----------------------------------------------------------- life time

    def close(self) -> None:
        """Remove the temporary files of the driver."""
        self.driver.clean_up()

    def __enter__(self) -> Session:  # noqa: PYI034 (typing.Self is Python 3.11)
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def builder(self):
        """The builder (scbi.build.Builder) of the session."""
        if self._builder is None:
            from scbi.build import Builder

            self._builder = Builder(self.driver)
        return self._builder

    # ------------------------------------------------------------ settings

    def get(self, name: str) -> str:
        """A driver variable (SCBI_PREFIX, SCBI_JOBS...), "" if not set."""
        return self.driver.get(name)

    @property
    def version(self) -> str:
        return self.get("SCBI_VERSION")

    @property
    def host(self) -> str:
        return self.get("SCBI_HOST")

    @property
    def target(self) -> str:
        return self.get("SCBI_TARGET")

    @property
    def os_name(self) -> str:
        """The OS short name (deb, ubt, fed...)."""
        return self.get("SCBI_OS_NAME")

    @property
    def os_version(self) -> str:
        return self.get("SCBI_OS_VERSION")

    @property
    def discriminants(self) -> list[str]:
        """The discriminants (conditions of the plans and of the guards)."""
        return list(assoc_keys(self.driver.discriminants))

    @property
    def dirs(self) -> dict[str, str]:
        """The directories used (as scbi --stat shows them); "" when not
        set."""
        envfile = self.driver.envfile.path
        return {
            "build": self.get("SCBI_BDIR"),
            "prefix": self.get("SCBI_PREFIX"),
            "archives": self.get("SCBI_ARCHIVES"),
            "patches": self.get("SCBI_PATCH"),
            "logs": self.get("SCBI_LOGS"),
            "plugins": self.get("SCBI_PLUGINS"),
            "plan": self.get("SCBI_PLAN"),
            #  with / (a Windows Python writes \)
            "env-file": Path(envfile).as_posix() if envfile is not None else "",
        }

    def available_modules(self) -> list[str]:
        """The modules having a plug-in in the plug-ins directory, sorted."""
        from scbi.plugin import formats

        plugins = Path(self.get("SCBI_PLUGINS"))
        return sorted({formats.module_name(p.name) for p in plugins.glob("[!0-9_]*")
                       if not p.name.startswith(".") and p.is_file()})

    def available_plans(self) -> list[str]:
        """The build plans of the plug-ins directory (.plan-<name>), sorted."""
        plugins = Path(self.get("SCBI_PLUGINS"))
        return sorted(p.name[len(".plan-"):] for p in plugins.glob(".plan-*"))

    # ------------------------------------------------------------ plug-ins

    def has_plugin(self, module: str) -> bool:
        return self.driver.registry.plugin_file(strip_host(module)) is not None

    def load(self, module: str) -> None:
        """Load the plug-in of ``module`` (and the ones it inherits)."""
        from scbi.plugin.formats import PluginFormatError
        from scbi.plugin.registry import LegacyPluginError, PluginError

        try:
            loaded = self.driver.registry.load_module(module)
        except (PluginFormatError, LegacyPluginError, PluginError) as e:
            raise Error(str(e)) from None
        if not loaded:
            raise Error(f"{module}: no plug-in")

    def plugin(self, module: str) -> PluginInfo:
        """The plug-in of ``module``, loaded."""
        self.load(module)
        reg = self.driver.registry
        chain = reg.chain(module)
        hooks: set[str] = set()
        variants: set[str] = set()
        for pdef in chain:
            for key in pdef.hooks:
                hooks.add(key.hook)
                if key.qualifier not in _NOT_VARIANTS:
                    variants.add(key.qualifier)
            variants.update(pdef.variants)
        path = reg.plugin_file(module)
        assert path is not None
        return PluginInfo(
            name=module, file=path,
            inherits=tuple(p.name for p in chain[1:]),
            hooks=tuple(sorted(hooks)), variants=tuple(sorted(variants)),
            functions=tuple(sorted(reg.plugin_functions(module))),
            variables=dict(reg.plugin_variables(module)))

    # ---------------------------------------------------------------- plan

    def module_ref(self, module: str, formodule: str = "@root") -> ModuleRef:
        """The variant, kind and version of ``module`` in the build plan
        (for a dependency of ``formodule``: its @for entries apply)."""
        info = (self.driver.plan.module_ref(strip_host(module), formodule) + [""] * 4)[:4]
        return ModuleRef(info[0], info[1] or "default", info[2] or "NONE", info[3] or "NONE")

    def plan_entries(self) -> list[ModuleRef]:
        """The modules of the build plan (not the skipped ones nor the @for
        entries), in plan order."""
        from scbi.tools.planwalk import plan_modules

        return [self.module_ref(m) for m in plan_modules(self.driver)]

    def plan_modules(self) -> list[str]:
        """The modules to walk by default: the ones of ``modules`` given to
        the session, else the ones of the build plan."""
        from scbi.tools.planwalk import root_modules

        return root_modules(self.driver)

    # -------------------------------------------------------- dependencies

    def dependencies(self, module: str, variant: str | None = None,
                     kinds: Iterable[str] = ("depends", "build-depends", "tests-depends")) -> list[Dependency]:
        """The direct dependencies of ``module`` (variant: the one of the
        plan by default) given by the hooks ``kinds``, in order."""
        from scbi.walker import array, get_pkg_name, target_side

        self.load(module)
        if variant is None:
            variant = self.module_ref(module).variant
        result = []
        for hook in kinds:
            kind = DEPENDS_KINDS[hook]
            for dep in self.builder.get_all_depends(module, variant, hook):
                host = dep.startswith("host@")
                if self.has_plugin(parse_module_ref(dep).module):
                    ref = self.module_ref(dep, module)
                    result.append(Dependency(name=ref.module, kind=kind, variant=ref.variant,
                                             version=ref.version, host=host, ref=dep))
                else:
                    #  in a cross build, the packages of the target
                    #  distribution, the host ones for the build-depends
                    target = target_side(self.driver, hook)
                    packages = tuple(words(get_pkg_name(self.driver, dep, target)))
                    pkgs = array(self.driver, "SCBI_TARGET_PKGS" if target else "SCBI_PKGS")
                    installed = tuple(pkgs.get(p, "") for p in packages)
                    version = " ".join(installed) if all(installed) else ""
                    result.append(Dependency(name=dep.removesuffix(":[v]"), kind=kind, external=True,
                                             version=version, packages=packages, installed=installed,
                                             ref=dep))
        return result

    def walk(self, roots: Iterable[str] | None = None, tests: bool = False) -> list[Node]:
        """The modules needed to build ``roots`` (default: plan_modules),
        themselves included, the dependencies first: meta-modules and OS
        packages (``external``) included, each with its variant/version in
        the plan and its parents (module, kind). With ``tests`` the
        tests-depends of each module are added (not walked)."""
        from scbi.tools.planwalk import walk

        roots = list(roots) if roots is not None else self.plan_modules()
        nodes, status = walk(self.driver, self.builder, roots, tests=tests)
        if status != 0:
            raise Error(f"cannot walk the dependencies of {' '.join(roots)}")
        return nodes

    # -------------------------------------------------------------- builds

    def build_info(self, module: str, variant: str | None = None) -> BuildInfo | None:
        """The records of the last build of ``module`` for the target of
        the session (variant: the one of the plan by default), None when
        it was never built."""
        from scbi import state

        module = strip_host(module)
        if variant is None:
            variant = self.module_ref(module).variant
        states = self.builder.states
        built = states.build(module, variant)
        if built == state.BuildState(module, built.target, variant):
            return None
        install = states.module(module).installs.get(built.target)
        return BuildInfo(
            module=module, variant=variant, target=built.target, complete=built.complete,
            source_id=built.source_id, build_id=built.build_id,
            sources=tuple(states.source_refs(module, variant)),
            dependencies=tuple(built.build_deps), steps=dict(built.steps),
            prefix=install.prefix if install is not None and install.variant == variant else "")

    def source_refs(self, module: str, variant: str | None = None) -> list[SourceRef]:
        """The sources of the last build of ``module``, several for an
        aggregate meta-module; empty when it was never built."""
        info = self.build_info(module, variant)
        return list(info.sources) if info is not None else []

    # ----------------------------------------------------------- functions

    def has_function(self, module: str, name: str) -> bool:
        """Whether the function ``name`` (``functions:``) can be called from
        the hooks of ``module`` (its plug-in, an inherited one, the
        environment file)."""
        from scbi.plugin.model import Function
        from scbi.steps.interp import scoped_functions

        self.load(module)
        return isinstance(scoped_functions(self.driver, module).get(name), Function)

    def call_function(self, module: str, name: str, args: Iterable[str] = (), variant: str | None = None,
                      cwd: str | os.PathLike | None = None) -> tuple[int, str]:
        """Run the function ``name`` as the hooks of ``module`` see it, its
        parameters set to ``args``, from ``cwd`` (default: the current
        directory); returns (status, output)."""
        from scbi.steps import interp

        self.load(module)
        if variant is None:
            variant = self.module_ref(module).variant
        try:
            hook = interp.Hook.function(self.builder, module, variant, name, list(args),
                                        str(cwd if cwd is not None else os.getcwd()))
        except KeyError:
            raise Error(f"{module}: no function {name}") from None
        out: list[str] = []
        status = hook.run(out.append)
        return status, "".join(out)
