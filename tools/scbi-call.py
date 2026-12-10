#!/usr/bin/env python3
"""SCBI API demo: calling a function of the plug-ins.

Calls FUNCTION (a function of the functions: key of the plug-ins, e.g.
ctest-dir) for each MODULE (default: every plug-in of the plug-ins
directory) able to call it: defined by its plug-in, a plug-in it inherits
or the environment file (a default the plug-ins can override). Prints
the output of each call, prefixed with the module name.

    tools/scbi-call.py [--plugins=DIR] [-e ENV] [--arg=ARG...] FUNCTION [MODULE...]
"""

from __future__ import annotations

import sys

from scbidemo import Error, parser, session


def main() -> None:
    p = parser(__doc__.splitlines()[0])
    p.add_argument("--arg", action="append", default=[], help="an argument of the function (repeatable)")
    p.add_argument("function", help="the function name")
    p.add_argument("modules", nargs="*", help="the modules (default: all)")
    args = p.parse_args()

    status = 0
    with session(args) as s:
        for module in args.modules or s.available_modules():
            try:
                if not s.has_function(module, args.function):
                    continue
                res, out = s.call_function(module, args.function, args.arg)
            except Error as e:  # a plug-in which does not load
                sys.stdout.flush()
                print(f"{module}: error: {e}", file=sys.stderr)
                status = 1
                continue
            for line in out.splitlines() or [""]:
                print(f"{module}: {line}")
            if res != 0:
                sys.stdout.flush()
                print(f"{module}: {args.function} failed (status {res})", file=sys.stderr)
                status = 1
    sys.exit(status)


if __name__ == "__main__":
    main()
