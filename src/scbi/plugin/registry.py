"""In-memory plug-in model: the function namespace of the loaded plug-ins.

In the Bash driver all plug-ins are sourced in the same shell: a hook
exists when a function named ``<plugin>[-<variant>][-cross]-<hook>`` is
defined, inheritance copies functions under a new name and ``with-variant``
defines functions. The Python model reproduces this with a single
namespace (function name -> definition) per registry, filled when plug-ins
are loaded, never written back to the plug-in files.

Ports of ``load-module`` (file loading part), ``_inherit-plugin_internal``,
``inherit-plugin``, ``with-variant`` and ``copy-function``
(scripts.d/0_runtime).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from scbi.plugin import formats
from scbi.plugin.catalog import ALL_HOOKS, is_hook
from scbi.plugin.legacy import Call, PluginTrace, trace_plugin
from scbi.modref import HOST_PREFIX
from scbi.plugin.model import Commands, EnvOps, Function, PluginDef, Values, WithVariant

ALL_HOOKS_RE = "|".join(ALL_HOOKS)


class PluginError(Exception):
    pass


def copy_function(definition, new_name: str):
    """Port of ``copy-function``: same body under another name.

    Bash definitions are renamed; model objects (plug-in definitions) are shared.
    """
    if not isinstance(definition, str):
        return definition
    return f"{new_name} ({definition.split('(', 1)[1]}"


def with_variants_functions(plugin: str, variant: WithVariant) -> dict[str, object]:
    """Model equivalent of ``with-variant``: same names, model bodies."""
    vname = variant.name
    funcs: dict[str, object] = {}
    nop_cmd, nop_val, nop_env = Commands("true"), Values(()), EnvOps(())
    for h in ("config", "build", "install"):
        for s in (h, f"pre-{h}", f"post-{h}", f"cross-{h}", f"cross-pre-{h}", f"cross-post-{h}"):
            funcs[f"{plugin}-{vname}-{s}"] = nop_cmd
    for h in ("env", "build-env", "build-depends", "patches"):
        body = nop_env if h.endswith("env") else nop_val
        for s in (h, f"common-{h}", f"default-{h}", f"cross-{h}", f"common-cross-{h}", f"default-cross-{h}"):
            funcs[f"{plugin}-{vname}-{s}"] = body
    funcs[f"{plugin}-{vname}-vcs"] = Values(("NONE",) * 4)
    funcs[f"{plugin}-{vname}-archive"] = Values(("NONE",) * 5)
    funcs[f"{plugin}-{vname}-prefix"] = Values(("NONE",))
    funcs[f"{plugin}-{vname}-depends"] = Values(variant.packages)
    funcs[f"{plugin}-{vname}-env"] = EnvOps(variant.env)
    #  a cross build looks for the cross-env hook first: it is the same
    funcs[f"{plugin}-{vname}-cross-env"] = funcs[f"{plugin}-{vname}-env"]
    return funcs


@dataclass
class InheritOptions:
    parent: str
    no_variant: bool = False
    hooks: str = ""  # "a|b" as built by inherit-plugin
    custom_hooks: str = ""
    name: str | None = None


_LONG_OPTS = {"no-variant": False, "hooks": True, "custom-hooks": True, "name": True}


def parse_inherit_args(plugin: str, args: list[str]) -> InheritOptions:
    """Arguments of ``inherit-plugin`` as parsed by GNU getopt.

    Options may follow the plug-in name (getopt permutes arguments) and
    long options may be abbreviated when unambiguous.
    """
    opts: list[tuple[str, str]] = []
    positional: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            positional += args[i + 1 :]
            break
        if a.startswith("--"):
            key, _, value = a[2:].partition("=")
            matches = [o for o in _LONG_OPTS if o == key] or [
                o for o in _LONG_OPTS if o.startswith(key)
            ]
            if len(matches) != 1:
                raise PluginError(f"unknown option {a} in {plugin}")
            opt = matches[0]
            if _LONG_OPTS[opt] and "=" not in a:
                i += 1
                value = args[i] if i < len(args) else ""
            opts.append((opt, value))
        else:
            positional.append(a)
        i += 1

    res = InheritOptions(parent=positional[0] if positional else "")
    hooks: list[str] = []
    custom: list[str] = []
    for opt, value in opts:
        if opt == "no-variant":
            res.no_variant = True
        elif opt == "hooks":
            hooks.append(value)
        elif opt == "custom-hooks":
            custom.append(value)
        elif opt == "name":
            res.name = value
    res.hooks = "|".join(hooks)
    res.custom_hooks = "|".join(custom)
    return res


def with_variant_functions(plugin: str, vname: str, args: list[str]) -> dict[str, str]:
    """Functions defined by ``with-variant <vname> <args>`` (port)."""
    funcs: dict[str, str] = {}

    def define(suffix: str, body: str) -> None:
        name = f"{plugin}-{vname}-{suffix}"
        funcs[name] = f"function {name}() {body}"

    for h in ("config", "build", "install"):
        for s in (h, f"pre-{h}", f"post-{h}", f"cross-{h}", f"cross-pre-{h}", f"cross-post-{h}"):
            define(s, "{ true; }")
    for h in ("env", "build-env", "build-depends", "patches"):
        for s in (h, f"common-{h}", f"default-{h}", f"cross-{h}", f"common-cross-{h}", f"default-cross-{h}"):
            define(s, "{ true; }")
    define("vcs", "{ echo NONE; echo NONE; echo NONE; echo NONE; }")
    define("archive", "{ echo NONE; echo NONE; echo NONE; echo NONE; echo NONE; }")
    define("prefix", "{ echo NONE; }")

    #  depends, and env after --env
    hook, body, prefix = "depends", "{ ", "echo "
    for a in args:
        if a == "--env":
            define(hook, f"{body} true; }}")
            hook, body, prefix = "env", "{ ", ""
        elif a.upper() == "NONE":
            body += f" {prefix};"
        else:
            body += f" {prefix}{a};"
    define(hook, f"{body} true; }}")
    #  a cross build looks for the cross-env hook first: it is the same
    if hook == "env":
        define("cross-env", f"{body} true; }}")
    return funcs


class LegacyPluginError(Exception):
    """A Bash plug-in found by a registry reading definitions only."""


@dataclass
class Registry:
    """Plug-ins loaded from ``plugins_dir`` and their function namespace."""

    plugins_dir: Path
    module_alias: dict[str, str] = field(default_factory=dict)
    #  @replace of the build plan (scbi.plugin.replace)
    module_replace: dict[str, str] = field(default_factory=dict)
    tracer: Callable[[Path], PluginTrace] = trace_plugin

    #  function name -> Bash definition (legacy plug-in) or model object
    #  (Commands, Values, EnvOps, Function) for plug-ins read from a
    #  definition format (scbi.plugin.formats)
    functions: dict[str, object] = field(default_factory=dict)
    variables: dict[str, str | tuple[str, ...]] = field(default_factory=dict)
    loaded: dict[str, str] = field(default_factory=dict)  # SCBI_LOADED[module]
    inherits: dict[str, list[str]] = field(default_factory=dict)  # SCBI_LOADED[P.inh]
    traces: dict[str, PluginTrace] = field(default_factory=dict)
    definitions: dict[str, PluginDef] = field(default_factory=dict)
    #  Called when a legacy plug-in printing something when sourced is
    #  loaded (module, path): the driver shows that output as Bash does
    on_output: Callable[[str, Path], None] | None = None
    #  module -> {variant: included variants} (composite variants of a definition)
    variant_aliases: dict[str, dict[str, tuple[str, ...]]] = field(default_factory=dict)
    #  False: only the legacy plug-ins are read (the converter)
    read_formats: bool = True
    #  False: the legacy Bash plug-ins are not read (the driver); a module
    #  with a Bash plug-in only is an error (LegacyPluginError)
    read_legacy: bool = True
    #  module -> the meta-modules aggregating it (directly, or through a
    #  recursive aggregate), the innermost first: the second scope of the
    #  functions and variables of its hooks (plugin_functions); set by the
    #  builder when the module is handled
    agg_scope: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #  hook function -> the plug-in defining its body (an inherited hook:
    #  the plug-in it comes from), for definitions only: the hooks it
    #  inherits see the functions of their plug-in (plugin_functions)
    origin: dict[str, str] = field(default_factory=dict)
    #  module -> the plug-in replacing it (scbi.plugin.replace), built on
    #  first use (build_replacements)
    _replace: dict[str, str] | None = field(default=None, repr=False)
    _replaced_from: dict[str, list[str]] = field(default_factory=dict, repr=False)

    # ----------------------------------------------------------- replacement

    def build_replacements(self) -> dict[str, str]:
        """(Re)build the replacements of the modules: from the @replace
        of the plan and the ``replaces`` of the plug-ins. Raises
        scbi.plugin.replace.ReplaceError."""
        from scbi.plugin import replace

        self._replace = {}
        self._replaced_from = {}
        result = replace.build_map(self.module_replace, self.plugins_dir) if self.read_formats else {}
        self._replace = result
        for module, plugin in result.items():
            self._replaced_from.setdefault(plugin, []).append(module)
        return result

    def disable_replacements(self) -> None:
        """No replacement for this run (a module replaced named on the
        command line)."""
        self._replace = {}
        self._replaced_from = {}

    @property
    def replacements(self) -> dict[str, str]:
        if self._replace is None:
            self.build_replacements()
        assert self._replace is not None
        return self._replace

    def replacement(self, module: str) -> str:
        """The plug-in used for ``module`` (itself when not replaced)."""
        return self.replacements.get(module, module)

    def replaced_from(self, module: str) -> list[str]:
        """The modules ``module`` replaces."""
        self.replacements  # noqa: B018 (built on first use)
        return self._replaced_from.get(module, [])

    def replace_ref(self, ref: str, for_module: str = "") -> str:
        """A module reference with its module replaced: ``s-hdf5/mpi:1.2``
        gives ``e-hdf5/mpi:1.2``, ``host@`` kept, OS packages unchanged. A
        module is never replaced by itself in its own hooks
        (``for_module``)."""
        if not self.replacements or ref.startswith("os@"):
            return ref
        prefix = HOST_PREFIX if ref.startswith(HOST_PREFIX) else ""
        body = ref[len(prefix):]
        m = re.match(r"[^/:]+", body)
        if m is None:
            return ref
        plugin = self.replacements.get(m.group(0))
        if plugin is None or plugin == for_module:
            return ref
        return prefix + plugin + body[m.end():]

    # --------------------------------------------------------------- loading

    def plugin_file(self, module: str) -> Path | None:
        """The definition file of ``module`` (``<module><suffix>`` of a
        plug-in format, scbi.plugin.formats) or the legacy ``<module>``
        file."""
        if self.read_formats:
            path = formats.find(self.plugins_dir, module)
            if path is not None:
                return path
        path = self.plugins_dir / module
        if not path.is_file():
            return None
        if not self.read_legacy:
            raise LegacyPluginError(
                f"{path}: Bash plug-in, convert it with: python3 -m scbi.convert {path}")
        return path

    def load_module(self, module: str) -> bool:
        """Port of the plug-in loading part of ``load-module``.

        Returns False when the plug-in (or its alias) cannot be found.
        """
        if self.loaded.get(module):
            return True
        path = self.plugin_file(module)
        if path is not None:
            if formats.format_of(path) is not None:
                self._load_definition(module, path)
            else:
                self._source(module, path)
            self.loaded[module] = "yes"
            trace = self.traces.get(module)
            if trace is not None and (trace.output or trace.has_code) and self.on_output is not None:
                self.on_output(module, path)
            return True
        alias = self.module_alias.get(module)
        if alias and self.plugin_file(alias) is not None:
            self._inherit(False, ALL_HOOKS_RE, alias, module)
            return True
        return False

    def _load_definition(self, module: str, path: Path) -> None:
        pdef = self.definitions.get(module)
        if pdef is None:
            pdef = formats.load(path)
            self.definitions[module] = pdef
        self.apply_definition(pdef)

    def apply_definition(self, pdef: PluginDef) -> None:
        """Add a plug-in definition to the namespace.

        Precedence: own hooks and functions, then OS variants, then
        inherited hooks (the first inheritance wins), as obtained in Bash
        with ``inherit-plugin`` / ``with-variant`` at the top of a plug-in.
        """
        for inh in pdef.inherits:
            hooks = "|".join(inh.hooks) or ALL_HOOKS_RE
            if inh.custom_hooks:
                hooks += "|" + "|".join(inh.custom_hooks)
            self.inherits.setdefault(pdef.name, []).append(inh.parent)
            self._inherit(inh.variants, hooks, inh.parent, inh.name or pdef.name)
            self._check_inherit(pdef.name, inh)
        for variant in pdef.with_variants:
            self.functions.update(with_variants_functions(pdef.name, variant))
        if pdef.variants:
            self.variant_aliases.setdefault(pdef.name, {}).update(pdef.variants)
        for key, body in pdef.hooks.items():
            name = key.function_name(pdef.name)
            self.functions[name] = body
            self.origin[name] = pdef.name
        #  the functions (functions:) are not hooks: they stay in their
        #  definition (plugin_functions), out of the hook namespace
        self.variables.update(pdef.variables)

    def _check_inherit(self, plugin: str, inh) -> None:
        """The functions an inheritance names are functions of the parent
        (its own or the ones it inherits), its custom hooks are hooks."""
        parent_fns = self.own_functions(inh.parent) or {}
        for f in inh.functions:
            if f not in parent_fns:
                raise PluginError(f"{plugin}: inherit from {inh.parent}: no function {f}")
        for h in inh.custom_hooks:
            if not is_hook(h):
                what = "a function, use functions:" if h in parent_fns else "not a hook"
                raise PluginError(f"{plugin}: inherit from {inh.parent}: custom hook {h} is {what}")

    def _source(self, module: str, path: Path) -> None:
        trace = self.traces.get(module)
        if trace is None:
            trace = self.tracer(path)
            self.traces[module] = trace

        previous: dict[str, str] = {}

        def define_new(snapshot: dict[str, str]) -> None:
            #  functions (re)defined by the plug-in since the previous call
            for name, definition in snapshot.items():
                if previous.get(name) != definition:
                    self.functions[name] = definition

        for call in trace.calls:
            define_new(call.functions)
            previous = call.functions
            self._apply(module, call)
        define_new(trace.functions)
        self.variables.update(trace.variables)

    def _apply(self, plugin: str, call: Call) -> None:
        if call.name == "inherit-plugin":
            opts = parse_inherit_args(plugin, call.args)
            hooks = opts.hooks or ALL_HOOKS_RE
            if opts.custom_hooks:
                hooks += "|" + opts.custom_hooks
            self.inherits.setdefault(plugin, []).append(opts.parent)
            self._inherit(not opts.no_variant, hooks.replace(",", "|"), opts.parent, opts.name or plugin)
        elif call.name == "with-variant":
            if not call.args:
                raise PluginError(f"with-variant without variant name in {plugin}")
            self.functions.update(with_variant_functions(plugin, call.args[0], call.args[1:]))

    def _inherit(self, variants: bool, hooks: str, parent: str, plugin: str) -> None:
        """Port of ``_inherit-plugin_internal``."""
        self.load_module(parent)

        #  Variants including other variants are inherited with the hooks
        #  (own definitions take precedence)
        if variants and parent in self.variant_aliases:
            own = self.variant_aliases.setdefault(plugin, {})
            for v, members in self.variant_aliases[parent].items():
                own.setdefault(v, members)

        regexp = f"({hooks})$"
        if not variants:
            regexp = f"^{parent}(-pre|-post|-cross)*-({hooks})$"
        pattern = re.compile(regexp)

        #  compgen -A function "$HPLUGIN-": sorted names with this prefix
        for hook in sorted(n for n in self.functions if n.startswith(f"{parent}-")):
            if pattern.search(hook):
                new = hook.replace(parent, plugin, 1)
                #  Only copy if new function does not exists
                if new not in self.functions:
                    self.functions[new] = copy_function(self.functions[hook], new)
                    if hook in self.origin:
                        self.origin[new] = self.origin[hook]

    # ------------------------------------------------------------- queries

    def fn_exists(self, name: str) -> bool:
        return name in self.functions

    def legacy_sources(self) -> list[str]:
        """Files of the loaded legacy plug-ins, in loading order (paths as
        the Bash driver sources them: $SCBI_PLUGINS/<module>)."""
        return [f"{self.plugins_dir}/{m}" for m in self.loaded
                if "." not in m and m in self.traces]

    def scbi_loaded(self) -> dict[str, str]:
        """SCBI_LOADED entries: ``<module>`` and ``<module>.inh``."""
        res = dict(self.loaded)
        for module, parents in self.inherits.items():
            res[f"{module}.inh"] = "".join(f"{p} " for p in parents)
        return res

    def chain(self, module: str, seen: set[str] | None = None) -> list[PluginDef]:
        """The definitions of the module and of the plug-ins it inherits
        (recursively), the module first."""
        seen = set() if seen is None else seen
        if module in seen or module not in self.definitions:
            return []
        seen.add(module)
        result = [self.definitions[module]]
        for parent in self.inherits.get(module, []):
            result += self.chain(parent, seen)
        return result

    def _own_chain(self, module: str) -> list[PluginDef] | None:
        """``chain`` of the module (or of its alias), None when it has no
        plug-in definition."""
        if module not in self.definitions:
            module = self.module_alias.get(module, "")
            if module not in self.definitions:
                return None
        return self.chain(module)

    def layers(self, module: str) -> list[PluginDef] | None:
        """The definitions giving the functions and variables of the hooks
        of ``module``, the lowest priority first: the meta-modules
        aggregating it (the outermost first), then its plug-in; each one
        after the plug-ins it inherits. None when the module has no
        plug-in definition."""
        own = self._own_chain(module)
        if own is None:
            return None
        result: list[PluginDef] = []
        for meta in reversed(self.agg_scope.get(module, ())):
            #  not loaded by a worker of a parallel build (its module only)
            self.load_module(meta)
            result += reversed(self._own_chain(meta) or [])
        return result + list(reversed(own))

    def plugin_variables(self, module: str) -> dict[str, str | tuple[str, ...]]:
        """The variables (``vars``, as written) of the hooks of ``module``:
        the ones of its plug-in and of the plug-ins it inherits, then of
        the meta-modules aggregating it (layers), the first scope
        overriding the others (all the loaded ones for a module without a
        plug-in definition)."""
        layers = self.layers(module)
        if layers is None:
            return dict(self.variables)
        result: dict[str, str | tuple[str, ...]] = {}
        for d in layers:
            result.update(d.variables)
        return result

    def _visible_functions(self, plugin: str, path: frozenset[str] = frozenset()) -> dict[str, Function]:
        """The functions of the plug-in ``plugin`` and the ones it inherits
        by name (``functions`` of an inheritance, recursively), its own
        first, then the first inheritance naming a function."""
        pdef = self.definitions.get(plugin)
        if pdef is None or plugin in path:
            return {}
        path = path | {plugin}
        result: dict[str, Function] = {}
        for inh in reversed(pdef.inherits):
            if inh.functions:
                parent = self._visible_functions(inh.parent, path)
                result.update({f: parent[f] for f in inh.functions if f in parent})
        result.update(pdef.functions)
        return result

    def own_functions(self, module: str) -> dict[str, Function] | None:
        """The functions of the plug-in of ``module`` (or of its alias) and
        the ones it inherits by name; None when it has no plug-in
        definition."""
        if module not in self.definitions:
            module = self.module_alias.get(module, "")
            if module not in self.definitions:
                return None
        return self._visible_functions(module)

    def plugin_functions(self, module: str, origins: tuple[str, ...] = ()) -> dict[str, Function]:
        """The functions (``functions``) callable by name from the hooks of
        ``module``, the lowest priority first: the ones of the meta-modules
        aggregating it (the outermost first), of the plug-ins ``origins``
        (an inherited hook sees the functions of its plug-in), then of its
        plug-in (own_functions); the ones of the environment file are the
        last scope, added by the caller."""
        own = self.own_functions(module)
        if own is None:
            return {}
        result: dict[str, Function] = {}
        for meta in reversed(self.agg_scope.get(module, ())):
            #  not loaded by a worker of a parallel build (its module only)
            self.load_module(meta)
            result.update(self.own_functions(meta) or {})
        for plugin in origins:
            if plugin != module:
                result.update(self.own_functions(plugin) or {})
        result.update(own)
        return result

    def variant_members(self, module: str, variant: str) -> tuple[str, ...]:
        return self.variant_aliases.get(module, {}).get(variant, ())
