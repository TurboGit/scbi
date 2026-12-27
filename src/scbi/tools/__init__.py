"""Sub-commands of the driver ported to Python (scbi <sub-command>).

A sub-command without a Python implementation here runs the reference
Bash script scbi-<sub-command> (see Driver.run_tool); so does a Python
implementation returning None (options not ported yet).
"""

from __future__ import annotations

TOOLS = {
    "store": "scbi.tools.store",
    "show": "scbi.tools.show",
    "shell": "scbi.tools.shell",
    "source-archive": "scbi.tools.source_archive",
    "lint": "scbi.tools.lint",
    "format": "scbi.tools.format",
    "replay": "scbi.tools.replay",
    "schema": "scbi.tools.schema",
    "ini": "scbi.tools.ini",
    "binary-store": "scbi.tools.binstore",
    "package": "scbi.tools.package",
    "sysroot": "scbi.tools.sysroot",
}

#  the sub-commands as listed by scbi and scbi --help, in this order, with a
#  short description (the long one is in the USAGE of the tool)
COMMANDS = {
    "show": "display the build plan, dependencies and module references",
    "shell": "start a shell or run a command in the environment of modules",
    "lint": "check plug-ins and report the errors",
    "format": "write plug-ins in their canonical form",
    "schema": "display the JSON Schema of the plug-ins, for the editors",
    "ini": "list the sections of the ini files",
    "store": "handle the private store (license keys...)",
    "binary-store": "inspect and clean the binary stores",
    "replay": "rerun a step of a module, to debug it",
    "source-archive": "create a source archive from the repository of a module",
    "package": "draft an entry of the OS packages table",
    "sysroot": "install the target packages needed by a cross build",
}

#  sub-commands without a Bash script (scbi-<sub-command>)
PYTHON_ONLY = ("replay", "schema", "ini", "binary-store", "package", "sysroot")
