"""scbi schema: the JSON Schema of the YAML plug-ins (scbi.plugin.schema),
for the editors (completion, help on hover, structure checks)."""

from __future__ import annotations

import json
import sys

USAGE = """
SCBI-SCHEMA {version}

{argv0} schema [options]

Displays the JSON Schema (draft-07) of the YAML plug-ins: the hooks, their
qualifiers and the keys of the plug-in, with their description.

An editor using it (e.g. with the YAML language server) completes these
names, displays their description and checks the structure of a plug-in.
The content of the hooks is checked by {argv0} lint.

Options:

   -h | --help             this help message
   -v | --version          display driver & plug-ins versions

Examples:

   {argv0} --color:no schema > scbi-plugin.schema.json"""


def main(driver, args: list[str]) -> int:
    from scbi.plugin.schema import schema

    if driver.get("DO_HELP") == "yes":
        print(USAGE.format(version=driver.get("SCBI_VERSION"), argv0=driver.prog))
        return 1
    sys.stdout.write(json.dumps(schema(), indent=1) + "\n")
    sys.stdout.flush()
    return 0
