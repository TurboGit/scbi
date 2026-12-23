"""Running a command hook of a plug-in definition (a body in the command
language) with the interpreter (scbi.hooks.cmdlang): its context
(parameters, plug-in variables, config-options, callable functions),
its isolated environment (steps.hookenv) and its replay file."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from scbi import state
from scbi.bashcompat import words
from scbi.bashenv import ShellVars
from scbi.env import Environment
from scbi.hooks.cmdlang import Runner, State
from scbi.hooks.evaluate import set_plugin_vars
from scbi.hooks.expand import ExpandError
from scbi.plugin import catalog
from scbi.plugin.lift import parse_hook_name
from scbi.plugin.model import Commands, Function
from scbi.steps import replay
from scbi.steps.hookenv import hook_environment


def is_commands(builder, fct: str) -> bool:
    """The hook function ``fct`` is a body of the command language."""
    return isinstance(builder.d.registry.functions.get(fct), Commands)


def _owner(registry, name: str):
    """(module, HookKey) of a hook function name, the longest loaded module
    name first (a module name may contain dashes)."""
    loaded: list[str] = sorted(registry.loaded, key=len, reverse=True)
    for m in loaded:
        key = parse_hook_name(m, name)
        if key is not None:
            return m, key
    return None, None


def scoped_functions(driver, module: str, origins: tuple[str, ...] = ()) -> dict[str, object]:
    """The definitions (Function, Commands) callable by name from the
    hooks of ``module`` (Hook.scoped_functions); ``origins``: the plug-ins
    whose functions an inherited hook sees."""
    reg = driver.registry
    table: dict[str, object] = dict(driver.envfile.functions)
    for name, obj in reg.functions.items():
        if isinstance(obj, Commands):
            table[name] = obj
    table.update(reg.plugin_functions(module, origins))
    return table


def function_table(driver, table: dict[str, object]) -> dict[str, tuple[tuple[str, ...], tuple]]:
    """The definitions of ``table`` (scoped_functions) as the
    interpreter calls them: name -> (parameters, body)."""
    reg = driver.registry
    funcs = {}
    for name, obj in table.items():
        if isinstance(obj, Function):
            funcs[name] = (obj.params, obj.ast)
        elif isinstance(obj, Commands):
            _, key = _owner(reg, name)
            params = catalog.spec(key.hook).params if key else catalog.STD_PARAMS
            funcs[name] = (params, obj.ast)
    return funcs


class Hook:
    """A command hook of module ``module`` / ``variant`` called as
    ``fct args`` from ``cwd``; ``sv``: the driver variables of the module
    (its environment included)."""

    def __init__(self, builder, module: str, variant: str, fct: str, args: list[str], cwd: str,
                 sv: ShellVars | None = None, function: bool = False):
        self.b = builder
        self.d = builder.d
        self.module = module
        self.variant = variant
        self.fct = fct
        self.args = args
        self.cwd = cwd
        self.sv = sv if sv is not None else self.d.sv
        #  after run: the line of the failing step which stopped the hook
        self.stop_line: int | None = None
        #  an inherited hook: the plug-in it comes from (Registry.origin)
        self.origin = ""
        reg = self.d.registry
        if function:
            #  a function callable by name from the hooks of the module
            #  (scoped_functions), its parameters set to ``args``
            obj = self.scoped_functions().get(fct)
            if not isinstance(obj, Function):
                raise KeyError(fct)
            self.body = obj
            self.hook = fct
            self.plugin = module
            self.params = dict(zip(obj.params, args))
            return
        self.body = reg.functions[fct]
        self.origin = reg.origin.get(fct, "")
        owner, key = _owner(reg, fct)
        self.hook = key.hook if key else fct[len(module) + 1:]
        self.plugin = owner or module
        self.params = dict(zip(catalog.spec(self.hook).params, args)) if key else {}

    @classmethod
    def function(cls, builder, module: str, variant: str, name: str, args: list[str], cwd: str,
                 sv: ShellVars | None = None) -> Hook:
        """The function ``name`` (``functions:``) as seen from the hooks of
        ``module``: of its plug-in, of a plug-in it inherits, of a
        meta-module aggregating it (during a build) or of the environment
        file; KeyError when there is none."""
        return cls(builder, module, variant, name, args, cwd, sv, function=True)

    # ------------------------------------------------------------ context

    def config_options(self) -> list[str]:
        prefix, target, variant = (self.args + ["", "", ""])[:3]
        #  an empty value is no option (as the word splitting of the Bash driver)
        return [v for v in self.d.runner().variant_values(self.module, variant or self.variant, "config-options",
                                                          [prefix, target, variant], self.d.plan, self.b.modules_list)
                if v != ""]

    def variables(self, ctx=None) -> dict[str, str | list[str]]:
        """The variables of the plug-in (``vars``) expanded in the context
        of the hook (``ctx``, default: the one of the run)."""
        if ctx is None:
            ctx = self.b.ctx(self.module, self.variant, self.hook)
            ctx.env = Environment(ShellVars(dict(self.sv.values), set(self.sv.exported)))
            ctx.params = dict(self.params)
            ctx.cwd = Path(self.cwd)
        return dict(set_plugin_vars(ctx, self.d.registry.plugin_variables(self.module)))

    def scoped_functions(self) -> dict[str, object]:
        """The definitions (Function, Commands) callable by name from the
        hook, the lowest priority first: the functions of the environment
        file, the command hooks of the loaded plug-ins (e.g. inherited
        with --name), then the functions of the meta-modules aggregating
        the module, of the plug-in an inherited hook comes from and of its
        plug-in (Registry.plugin_functions)."""
        return scoped_functions(self.d, self.module, (self.origin,) if self.origin else ())

    def functions(self) -> dict[str, tuple[tuple[str, ...], tuple]]:
        """The functions callable by name (scoped_functions): name ->
        (parameters, body)."""
        return function_table(self.d, self.scoped_functions())

    def module_functions(self, module: str) -> dict[str, tuple[tuple[str, ...], tuple]]:
        """``function-output MODULE ...``: the functions of the plug-in of
        ``module`` and the ones it inherits by name (Registry.own_functions;
        not those of the meta-modules or of the environment file), as
        functions() gives them; empty when the module has no plug-in."""
        name = (self.d.plan.module_ref(module) + [""])[0] or module
        reg = self.d.registry
        if not reg.load_module(name):
            return {}
        return function_table(self.d, dict(reg.own_functions(name) or {}))

    def all_modules(self) -> dict[str, dict[str, str]]:
        """``all-modules``: the modules of the build of the module, in
        build order (for-all-modules-with-meta: dependencies, meta-modules
        and the modules they aggregate) with their status: depends-kind
        (default, build, tests), is-meta, is-aggregate (a meta-module
        aggregating its modules), is-aggregated (installed in an
        aggregate). A module met several times keeps its first status,
        except that a default dependency wins over a build/tests one."""
        from scbi.walker import Walker

        walker = Walker(self.b)
        result: dict[str, dict[str, str]] = {}

        def callback(argv: list[str]) -> int:
            a = argv + [""] * 7
            formodule, modref, _level, kind, _ext, is_meta, is_agg = a[:7]
            module = walker.module_info(modref, formodule)[0]
            aggregate = "true" if is_meta == "true" and walker.aggregate_mode(modref) else "false"
            status = {"depends-kind": kind, "is-meta": is_meta, "is-aggregate": aggregate,
                      "is-aggregated": is_agg}
            old = result.get(module)
            if old is None or (old["depends-kind"] != "default" and kind == "default"):
                result[module] = status
            return 0

        walker.walk("for-all-modules-with-meta", callback, self.module)
        return result

    def record(self, modref: str) -> state.BuildState | None:
        """The records of the build of a module (build-info, source-refs):
        this one, or another one with its variant in the build plan; None
        when not built."""
        from scbi.modref import strip_host

        b, target = self.b, ""
        if modref in ("", self.module):
            module, variant = self.module, self.variant
        else:
            module, variant = (self.d.plan.module_ref(strip_host(modref), self.module) + ["", ""])[:2]
            if b.is_host_dep(modref):
                target, variant = self.d.get("SCBI_HOST"), b.host_variant(modref, module, variant)
        built = b.states.build(module, variant or "default", target)
        built.refs = built.refs or b.states.module(module).refs
        return built if built.build_id or built.refs else None

    def hook_values(self, module: str, hook: str, args: list[str]) -> list[str] | None:
        """The values of value hook ``hook`` of ``module`` (all qualifiers,
        as plugin-call-variant-hooks), None when ``hook`` is not a value
        hook."""
        try:
            if catalog.spec(hook).kind != catalog.VALUE:
                return None
        except KeyError:
            return None
        info = self.d.plan.module_ref(module)
        name, variant = (info + ["", ""])[:2]
        variant = variant or "default"
        if not self.d.registry.load_module(name):
            return []
        prefix, target = self.d.get("SCBI_PREFIX"), self.d.get("SCBI_TARGET")
        values = self.d.runner().variant_values(name, variant, hook, args or [prefix, target, variant],
                                                self.d.plan, self.b.modules_list)
        return words("\n".join(values))

    def hook_function(self, module: str, hook: str) -> str:
        """The function of hook ``hook`` of ``module`` (variant from the
        build plan), "" when it has none."""
        from scbi.plugin.resolve import get_hook

        info = self.d.plan.module_ref(module)
        name, variant = (info + ["", ""])[:2]
        if not self.d.registry.load_module(name):
            return ""
        return get_hook(self.d.registry, name, variant or "default", hook, self.d.runner().cross)

    def environment(self) -> dict[str, str]:
        return hook_environment(self.sv.environ(), self.d.environ, self.d.envfile.passthrough)

    def file_name(self) -> str:
        """The name of the plug-in file of the hook."""
        path = self.d.registry.plugin_file(self.plugin)
        return path.name if path else self.plugin

    def where(self) -> str:
        return f"{self.file_name()}: {self.hook}"

    # ---------------------------------------------------------------- run

    def log_message(self, level: int, message: str) -> str:
        """``log LEVEL MESSAGE``: a message of the driver for the module
        (time-stamp, indented by 2 x LEVEL spaces) to the console and the
        report log; returns the line."""
        return self.d.log.ilog_raw(self.module, "  " * level + message)

    def run(self, out: Callable[[str], object], trace: Callable[[str], object] | None = None,
            err: Callable[[str], object] | None = None,
            log: Callable[[int, str], None] | None = None) -> int:
        """Run the hook, its output (text chunks) to ``out`` (and its errors
        to ``err``, default ``out``); the ``log`` command calls ``log``
        (default: the driver message, log_message)."""
        ctx = self.b.ctx(self.module, self.variant, self.hook)
        ctx.env = Environment(ShellVars(dict(self.sv.values), set(self.sv.exported)))
        ctx.params = dict(self.params)
        ctx.cwd = Path(self.cwd)
        try:
            variables = self.variables(ctx)
        except ExpandError as e:
            (out if err is None else err)(f"{self.where()}: vars: {e}\n")
            return 1
        runner = Runner(ctx, self.where(), config_options=self.config_options,
                        functions=self.functions(), trace=trace, all_modules=self.all_modules,
                        hook_function=self.hook_function, hook_values=self.hook_values,
                        refresh_functions=self.functions, module_functions=self.module_functions,
                        record=self.record,
                        log=log if log is not None else self.log_message,
                        fatal=lambda m: self.d.log.elog_raw(self.module, m))
        state = State(variables, self.environment(), self.cwd, out,
                      out if err is None else err)
        status = runner.run(self.body.ast, state)
        self.stop_line = runner.stop_line
        return status

    def write_replay(self, path: str) -> None:
        reg = self.d.registry
        functions = {}
        for name, obj in self.scoped_functions().items():
            if isinstance(obj, Function):
                functions[name] = {"params": list(obj.params), "run": obj.script, "line": obj.line}
            elif isinstance(obj, Commands) and name != self.fct and not obj.is_nop():
                _, key = _owner(reg, name)
                params = catalog.spec(key.hook).params if key else catalog.STD_PARAMS
                functions[name] = {"params": list(params), "run": obj.script, "line": obj.line}
        file = reg.plugin_file(self.plugin)
        version = ""
        info = self.d.plan.module_ref(self.module)
        if len(info) > 3:
            version = info[3]
        r = replay.Replay(
            module=self.module, variant=self.variant, hook=self.hook, function=self.fct,
            plugin_file=str(file) if file else "", cwd=self.cwd,
            host=self.d.get("SCBI_HOST"), target=self.d.get("SCBI_TARGET"),
            run=self.body.script, line=self.body.line, params=dict(self.params),
            variables=self.variables(),
            driver={k: v for k, v in self.sv.values.items() if k.startswith("SCBI_")},
            environment=self.environment(), config_options=self.config_options(),
            functions=functions, version=version)
        replay.write(path, r)
