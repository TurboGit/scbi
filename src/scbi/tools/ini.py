"""scbi ini: the sections of the ini files (``$HOME/.scbi``,
``./.scbi``, ``$SCBI_INI_FILE``), each one started with
``scbi --ini=<section>``: for the editors (a task per section)."""

from __future__ import annotations

import json
import sys

from scbi.bashcompat import words
from scbi.getopt import getopt

USAGE = """
SCBI-INI {version}

{argv0} ini [options]

Lists the sections of the ini files (~/.scbi, ./.scbi and
$SCBI_INI_FILE) which can be started with {argv0} --ini=<section>. The
sections common and scbi-<sub-command> are not listed: they are used
without being named.

Each section is displayed with its command to run or its modules. With
--json the output is a JSON list of objects with the keys name, file,
modules, run and tests (as written).

Options:

   -h | --help             this help message
   -v | --version          display driver & plug-ins versions
      | --json             the sections as JSON (for the editors)

Examples:

   {argv0} ini                               list the sections
   {argv0} --ini=<section>                   start one of them"""

KEYS = ("modules", "run", "tests")


def sections(ini) -> list[dict]:
    """The sections of the ini database ``ini`` (scbi.ini.IniDB)."""
    result = []
    for name, path in ini.sections.items():
        if name == "common" or name.startswith("scbi-"):
            continue
        entry = {"name": name, "file": path.resolve().as_posix()}
        for key in KEYS:
            value = ini.db.get(f"{name}.{key}", "")
            #  modules: accumulated over the files (words); run: a command
            entry[key] = " ".join(value.split()) if key == "modules" else value.strip()
        result.append(entry)
    return result


def main(driver, args: list[str]) -> int:
    opts, _ = getopt(words(" ".join(args)), "hv", "json,help,version")
    as_json = "--json" in opts
    if driver.get("DO_HELP") == "yes":
        print(USAGE.format(version=driver.get("SCBI_VERSION"), argv0=driver.prog))
        return 1
    found = sections(driver.ini)
    if as_json:
        sys.stdout.write(json.dumps(found, indent=1) + "\n")
    else:
        for s in found:
            what = f"run: {s['run']}" if s["run"] else f"modules: {s['modules']}"
            print(f"{s['name']:20} {what}")
    sys.stdout.flush()
    return 0
