"""Module replacement.

A plug-in can stand for another module in the dependencies of all the
modules: ``e-hdf5`` replacing ``s-hdf5``, a dependency on ``s-hdf5`` (in any
plug-in, in the modules of a meta-module) is a dependency on ``e-hdf5``. A
replaced module named on the command line disables all the replacements of
the run (the driver): ``scbi s-hdf5`` builds the public module with the
public dependencies. The replacements come from, by precedence:

1. the build plan, ``@replace s-hdf5 use e-hdf5`` (``@replace s-hdf5 use
   s-hdf5``: no replacement);
2. the plug-ins, ``replaces: s-hdf5`` in ``e-hdf5.yaml``: active when the
   plug-in is installed;
3. the build plan, ``@replace s-* use e-*``: ``s-<x>`` replaced by
   ``e-<x>`` when that plug-in exists.

A replacement can be replaced in turn (chains are followed, a cycle is an
error). The inheritance is not affected: ``e-hdf5`` inherits from
``s-hdf5``.

The plug-ins declaring ``replaces`` are found by a scan of the plug-ins
directory: a text check of each file (``Format.declares``), the plug-ins
passing it read. It is done once per run, never cached (a plug-in
installed is taken into account at the next run).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from scbi.plugin import formats
from scbi.plugin.model import PluginDef


class ReplaceError(Exception):
    """An inconsistent set of replacements."""


def declared(plugins_dir: Path) -> dict[str, list[str]]:
    """The modules replaced by the plug-ins of ``plugins_dir``: module ->
    the plug-ins declaring it (``replaces``), sorted."""
    result: dict[str, list[str]] = {}
    try:
        names = sorted(os.listdir(plugins_dir))
    except OSError:
        return result
    for fname in names:
        fmt = formats.format_of(fname)
        if fmt is None or fmt.declares is None:
            continue
        path = Path(plugins_dir) / fname
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not fmt.declares(text, "replaces"):
            continue
        try:
            pdef: PluginDef = formats.load(path)
        except (formats.PluginFormatError, OSError):
            #  reported when the plug-in is used
            continue
        for module in pdef.replaces:
            result.setdefault(module, []).append(pdef.name)
    return result


def _pattern(pattern: str) -> re.Pattern:
    before, _, after = pattern.partition("*")
    return re.compile(f"{re.escape(before)}(.+){re.escape(after)}")


def build_map(explicit: dict[str, str], plugins_dir: Path) -> dict[str, str]:
    """The replacements: module -> the plug-in replacing it (chains
    followed), from the ``@replace`` of the plan (``explicit``, in order)
    and the ``replaces`` of the plug-ins."""
    direct: dict[str, str] = {}
    patterns: list[tuple[str, str]] = []
    for name, use in explicit.items():
        if "*" in name:
            patterns.append((name, use))
        else:
            direct[name] = use

    for module, plugins in sorted(declared(plugins_dir).items()):
        if module in direct:
            continue
        if len(plugins) > 1:
            raise ReplaceError(f"{module} is replaced by several plug-ins ({', '.join(plugins)}):"
                               f" choose one with @replace {module} use <plug-in> in the build plan")
        direct[module] = plugins[0]

    if patterns:
        names = sorted({formats.module_name(f) for f in os.listdir(plugins_dir)
                        if formats.format_of(f) is not None})
        for name, use in patterns:
            rx = _pattern(use)
            for plugin in names:
                m = rx.fullmatch(plugin)
                if m is None:
                    continue
                module = name.replace("*", m.group(1), 1)
                if module != plugin and module not in direct:
                    direct[module] = plugin

    result: dict[str, str] = {}
    for module in direct:
        chain = [module]
        current = module
        while True:
            nxt = direct.get(current)
            if nxt is None or nxt == current:
                break
            if nxt in chain:
                raise ReplaceError(f"replacement cycle: {' -> '.join([*chain, nxt])}")
            chain.append(nxt)
            current = nxt
        if current != module:
            result[module] = current
    return result
