"""scbi lint: checks of YAML plug-ins (scbi.plugin.lint) and of the
layers of the OS packages table (scbi.ostable).

Bash plug-ins are not checked: they are converted to YAML once with
``python3 -m scbi.convert``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

from scbi import ostable
from scbi.bashcompat import words
from scbi.getopt import getopt
from scbi.plugin import yamlfmt
from scbi.plugin.lint import ERROR, dependency_vars, lint_text
from scbi.tools.plugins import display, resolve

USAGE = """
SCBI-LINT {version}

{argv0} lint [options] plug-in1 [plug-in2...]
{argv0} lint [options] .os-packages.yaml

Checks YAML plug-ins (<name>.yaml), given by name or by path: unknown
hooks and keys, structure and values, conditions, environment actions;
warnings for empty hooks and variables not known in a hook. Checks the OS
packages tables (.os-packages[-<id>].yaml, .scbi-os-packages[-<id>].yaml):
keys, families, distributions; warnings for a value repeating the one of
its family.

The exit status is 1 when an error is found. With --json the output is a
JSON list of the issues, each one an object with the keys file, line,
column (1-based), level (error or warning), hook and message.

Options:

   -h | --help             this help message
   -v | --version          display driver & plug-ins versions
      | --plugins=<dir>    specify the plugins' directory
      | --error            report only errors
      | --json             report as JSON (for the editors)
      | --stdin            the text of the (single) plug-in from the
                           standard input (e.g. an unsaved buffer)
      | --stat             display some status of current setup

Examples:

   {argv0} lint c-gmp                        check an installed plug-in
   {argv0} lint --error ./c-*.yaml           only the errors of some files"""


def main(driver, args: list[str]) -> int:
    opts, _ = getopt(words(" ".join(args)), "ehv", "error,json,stdin,help,version,plugins:")
    warnings = "--error" not in opts
    as_json = "--json" in opts
    stdin = "--stdin" in opts

    if driver.get("DO_HELP") == "yes":
        print(USAGE.format(version=driver.get("SCBI_VERSION"), argv0=driver.prog))
        return 1

    names = words(" ".join(driver.modules))
    if stdin and len(names) != 1:
        print("error: --stdin needs a single plug-in", file=sys.stderr)
        return 1
    status = 0
    found: list[dict] = []
    for name in names:
        path, reason = resolve(driver, name)
        if path is None and stdin and name.endswith(".yaml"):
            #  a new file, not saved yet
            path, reason = Path(name), ""
        if path is None:
            if as_json:
                found.append({"file": name, "line": 0, "column": 0, "level": ERROR, "hook": "",
                              "message": f"skipped: {reason}"})
            else:
                print()
                print(driver.home_text(f"========== Skip {name}: {reason}"))
            if reason != "not found":
                status = 1
            continue
        if warnings and not as_json:
            print()
            print(f"========== Handle {display(driver, path)}")
        plugin = path.name[: -len(".yaml")]
        text = sys.stdin.read() if stdin else path.read_text(errors="replace")
        if ostable.is_table_file(path):
            for line, level, message in lint_table(driver, path, text):
                if level == ERROR:
                    status = 1
                elif not warnings:
                    continue
                if as_json:
                    found.append({"file": str(path), "line": line, "column": 1 if line else 0,
                                  "level": level, "hook": "", "message": message})
                else:
                    print(f"   {level + ':':<8} {message}" + (f" (line {line})" if line else ""))
            continue
        #  the variables given to the hooks by the environment file and by
        #  the plug-ins used (env of the dependencies, inherited plug-ins)
        known = frozenset(driver.envfile.settings) | frozenset(driver.envfile.passthrough)
        try:
            data = yaml.load(text, Loader=yamlfmt._Loader)
        except yaml.YAMLError:
            data = None
        if isinstance(data, dict):
            known |= dependency_vars(plugin, data, lambda n: resolve(driver, n)[0])
        for issue in lint_text(plugin, text, str(path), known, lambda n: resolve(driver, n)[0]):
            if issue.level == ERROR:
                status = 1
            elif not warnings:
                continue
            if as_json:
                found.append({"file": path.as_posix(), "line": issue.line, "column": issue.column,
                              "level": issue.level, "hook": issue.where, "message": issue.message})
            elif issue.level == ERROR:
                print(f"   error:   ({issue.where}) {issue.message}")
            else:
                print(f"   warning: ({issue.where}) {issue.message}")
    if as_json:
        print(json.dumps(found, indent=1))
    sys.stdout.flush()
    return status


def lint_table(driver, path: Path, text: str) -> list[tuple[int, str, str]]:
    """The issues (line, level, message) of a layer of the OS packages
    table; a layer other than the main table is checked against it (its
    distributions are known)."""
    known = None
    main = Path(driver.get("SCBI_PLUGINS")) / ostable.FILE
    if path.name != ostable.FILE and main.is_file() and main.resolve() != path.resolve():
        known, _ = ostable.load([main])
    try:
        data = ostable.load_data(text, path.name)
    except ostable.TableError as e:
        return [(0, ERROR, str(e))]
    out = []
    for issue in ostable.check_data(data, text, path.name, known):
        _, _, line = issue.where.rpartition(":")
        out.append((int(line) if line.isdigit() else 0, ERROR if issue.error else "warning", issue.message))
    return out
