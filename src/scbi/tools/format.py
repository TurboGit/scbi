"""scbi format: write YAML plug-ins in the canonical form
(scbi.plugin.yamlwrite): canonical order of the keys, block style,
comments kept. So are the layers of the OS packages table (scbi.ostable:
aliases sorted, in an alias the families then the distributions).

Bash plug-ins are not formatted: they are converted to YAML once with
``python3 -m scbi.convert`` (whose output is canonical).
"""

from __future__ import annotations

import sys
from pathlib import Path

from scbi import ostable
from scbi.bashcompat import words
from scbi.getopt import getopt
from scbi.plugin.yamlfmt import FormatError
from scbi.plugin.yamlwrite import WriteError, format_text
from scbi.textio import write_text
from scbi.tools.plugins import resolve

USAGE = """
SCBI-FORMAT {version}

{argv0} format [options] plug-in1 [plug-in2...]
{argv0} format [options] .os-packages.yaml

Formats YAML plug-ins (<name>.yaml) and the OS packages tables
(.os-packages.yaml...) in the canonical form: the hooks and their
qualifiers in a fixed order, the OS packages first in the dependencies,
the same indentation and quoting everywhere. The comments are kept.

The formatted text is displayed, the file is changed only with --replace.
A plug-in is given by name or by path; an invalid one is not formatted
(see {argv0} lint).

Options:

   -h | --help             this help message
   -v | --version          display driver & plug-ins versions
      | --plugins=<dir>    specify the plugins' directory
      | --replace          replace the plug-in by its formatted version
      | --stdin            the text of the (single) plug-in from the
                           standard input, the formatted text written to
                           the standard output (e.g. an unsaved buffer)
      | --stat             display some status of current setup

Examples:

   {argv0} format c-gmp                      display c-gmp formatted
   {argv0} format --replace ./c-gmp.yaml     format the file in place"""


def _format(driver, path: Path, text: str) -> str:
    """The canonical text of a plug-in or of a layer of the OS packages
    table (the distributions in the order of the main table)."""
    if not ostable.is_table_file(path):
        return format_text(path.name.removesuffix(".yaml"), text)
    order = None
    main = Path(driver.get("SCBI_PLUGINS")) / ostable.FILE
    if path.name != ostable.FILE and main.is_file():
        table, _ = ostable.load([main])
        order = list(table.distributions)
    return ostable.format_text(text, path.name, order)


def main(driver, args: list[str]) -> int:
    opts, _ = getopt(words(" ".join(args)), "ehv", "replace,stdin,help,version,plugins:")
    replace = "--replace" in opts
    stdin = "--stdin" in opts

    if driver.get("DO_HELP") == "yes":
        print(USAGE.format(version=driver.get("SCBI_VERSION"), argv0=driver.prog))
        return 1

    if stdin:
        #  the name gives the plug-in name only (the file may not exist)
        names = words(" ".join(driver.modules))
        if len(names) != 1:
            print("error: --stdin needs a single plug-in", file=sys.stderr)
            return 1
        base = names[0].rsplit("/", 1)[-1]
        try:
            text = _format(driver, Path(base if base.endswith(".yaml") else f"{base}.yaml"), sys.stdin.read())
        except (FormatError, WriteError, ostable.TableError) as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        sys.stdout.write(text)
        sys.stdout.flush()
        return 0

    status = 0
    for name in words(" ".join(driver.modules)):
        path, reason = resolve(driver, name)
        if path is None:
            print()
            print(driver.home_text(f"========== Skip {name}: {reason}"))
            if reason != "not found":
                status = 1
            continue
        try:
            text = _format(driver, path, path.read_text())
        except (FormatError, WriteError, ostable.TableError) as e:
            print(f"error: {e}")
            status = 1
            continue
        if replace:
            print(driver.home_text(f"========== Reformat {name}"))
            if text != path.read_text():
                write_text(path, text)
        else:
            sys.stdout.write(text)
    sys.stdout.flush()
    return status
