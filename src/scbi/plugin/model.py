"""Plug-in definition: the in-memory form of a plug-in recipe.

A :class:`PluginDef` is what a plug-in file declares, independently of its
format (legacy Bash lifted by scbi.plugin.lift, or a file read by the reader
of its format, scbi.plugin.formats). It is read-only input: the driver never writes it
back. The registry turns it into the namespace of hook functions used by
the resolution (scbi.plugin.resolve), applying inheritance and OS variants
in memory.

Hook bodies:

- :class:`Commands` command hooks (config, build...): a body in the
                   command language (scbi.hooks.cmdlang), parameters bound
                   by name from the catalog; custom functions
                   (:class:`Function`) use the same language.
- :class:`Values`  value hooks (depends, vcs, patches...): one item per
                   output line, possibly guarded by a condition.
- :class:`EnvOps`  env hooks: environment actions (add-to-var, set-var...).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#  Qualifier of the plain hook (no variant): <plugin>-<hook>
PLAIN = ""


@dataclass(frozen=True)
class Guarded:
    """Items applied only when ``cond`` (scbi.plugin.expr syntax) is true,
    ``orelse`` when it is false (an ``elif`` is an ``orelse`` of a single
    Guarded)."""

    cond: str
    items: tuple
    orelse: tuple = ()


def guarded_branches(it: Guarded) -> tuple:
    """The items of all the branches of a guarded item (for the walkers
    which do not evaluate the conditions)."""
    return it.items + it.orelse


@dataclass(frozen=True)
class Commands:
    """A body in the command language; ``line``: its first line in the
    plug-in file (for the messages, not compared)."""

    script: str
    line: int = field(default=1, compare=False)

    @property
    def ast(self) -> tuple:
        return _parse(self.script, self.line)

    def is_nop(self) -> bool:
        return self.script.strip() in ("", "true")


def _parse(script: str, line: int) -> tuple:
    from scbi.hooks.cmdlang import parse

    key = (script, line)
    if key not in _ASTS:
        _ASTS[key] = parse(script, line)
    return _ASTS[key]


_ASTS: dict[tuple[str, int], tuple] = {}


@dataclass(frozen=True)
class Values:
    #  str (a line, may use $VAR and built-in $(function ...)), Guarded or
    #  LocalAssign; SourceEntry for the source-tree hook
    items: tuple


@dataclass(frozen=True)
class SourceEntry:
    """An entry of the source-tree hook: the sources of ``from_`` (a
    dependency; empty: the module itself) copied to ``to`` in the source
    tree of the build, without the paths ``exclude`` (relative to the
    root of the sources)."""

    from_: str = ""
    to: str = "."
    exclude: tuple[str, ...] = ()


@dataclass(frozen=True)
class LocalAssign:
    """``NAME = <value>`` in a value or environment list: a variable for the
    following items of the hook (no output, not in the environment). The
    value is a built-in function call (``get-build-type CMAKE Release``)
    or a text expanded as a value."""

    name: str
    value: str  # as written

    @property
    def text(self) -> str:
        """The value to expand: ``$(<call>)`` for a built-in call."""
        first = self.value.split(None, 1)[0] if self.value.strip() else ""
        return f"$({self.value.strip()})" if first in BUILTINS else self.value

    def __str__(self) -> str:
        return f"{self.name} = {self.value}".rstrip()


#  Command substitutions allowed in values and environment actions; they are
#  evaluated by the driver (no arbitrary shell outside command hooks)
BUILTINS = (
    "get-version",
    "get-build-type",
    "is-enabled",
    "last-modified-directory",
    "get-os-inc-dir",
    "get-os-lib",
    "get-os-lib-dir",
    "get-os-bin",
    "get-os-bin-dir",
    "dirname",
    "replace",
    "output",
    "command-path",
    "store-key",
    "basename",
    "ls",
    "module-dir",
    "uppercase",
    "lowercase",
    "timestamp",
    "calc",
    "format",
    "if",
)

_SUBST = re.compile(r"\$\(\s*([^\s)]*)")


def unknown_builtins(text: str) -> list[str]:
    """Names of the command substitutions of ``text`` not in BUILTINS."""
    return [n for n in _SUBST.findall(text) if n not in BUILTINS]


#  Environment actions: verb and arguments
ENV_VERBS = {
    "add-to-var": 2,
    "prepend-to-var": 2,
    "append-to-var": 2,
    "remove-from-var": 2,
    "set-var": 2,
    "define-var": 3,
    "unset-var": 1,
    "export": 2,  # export VAR=VALUE
    "make-dir": -1,  # make-dir DIR...: created with their parents, in the sandbox
    "import": -1,  # import <command>: run and import printed variables
}


@dataclass(frozen=True)
class EnvOp:
    verb: str
    args: tuple[str, ...]


@dataclass(frozen=True)
class EnvOps:
    #  EnvOp or Guarded
    ops: tuple


@dataclass(frozen=True)
class Function:
    """Custom function callable from hooks (or used as a custom hook)."""

    params: tuple[str, ...]
    script: str
    line: int = field(default=1, compare=False)

    @property
    def ast(self) -> tuple:
        return _parse(self.script, self.line)


@dataclass(frozen=True)
class Inherit:
    parent: str
    hooks: tuple[str, ...] = ()
    custom_hooks: tuple[str, ...] = ()
    variants: bool = True  # False: only the plain hooks are inherited (variants: no)
    name: str | None = None
    #  the functions (functions:) of the parent callable from the hooks of
    #  the plug-in; none when empty
    functions: tuple[str, ...] = ()


@dataclass(frozen=True)
class WithVariant:
    """Variant using OS packages (legacy ``with-variant``)."""

    name: str
    packages: tuple[str, ...]
    env: tuple = ()  # EnvOp / Guarded


@dataclass(frozen=True)
class HookKey:
    hook: str  # catalog name, including pre-/post- steps
    qualifier: str = PLAIN  # PLAIN, "common", "default" or a variant name
    cross: bool = False

    def function_name(self, plugin: str) -> str:
        parts = [plugin]
        if self.qualifier:
            parts.append(self.qualifier)
        if self.cross:
            parts.append("cross")
        parts.append(self.hook)
        return "-".join(parts)


@dataclass
class PluginDef:
    name: str
    #  vars: a text, or a list of texts (a list variable: a word per item)
    variables: dict[str, str | tuple[str, ...]] = field(default_factory=dict)
    #  The modules this plug-in stands for in the dependencies of all the
    #  modules (scbi.plugin.replace); not inherited
    replaces: tuple[str, ...] = ()
    inherits: list[Inherit] = field(default_factory=list)
    with_variants: list[WithVariant] = field(default_factory=list)
    #  Variants including other variants: {"all": ("ai", "hdr", "jxl")}.
    #  Only the hook lookup is affected (see scbi.plugin.resolve), the
    #  variant keeps its own name (sandbox, build id, logs, plans).
    variants: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #  name -> Function; names are full function names (may not start with
    #  the plug-in name)
    functions: dict[str, Function] = field(default_factory=dict)
    hooks: dict[HookKey, Commands | Values | EnvOps] = field(default_factory=dict)

    def function_names(self) -> set[str]:
        return {k.function_name(self.name) for k in self.hooks} | set(self.functions)
