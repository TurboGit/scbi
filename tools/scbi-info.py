#!/usr/bin/env python3
"""SCBI API demo: the settings of a set-up.

The version, host and target, OS, discriminants, the directories used and
the plug-ins and build plans available.

    tools/scbi-info.py [--plugins=DIR] [-e ENV] [--plan=PLAN]
"""

from __future__ import annotations

import textwrap

from scbidemo import parser, session


def main() -> None:
    args = parser(__doc__.splitlines()[0]).parse_args()
    with session(args) as s:
        def row(name: str, value: str) -> None:
            print(f"{name:<14} : {value}")

        row("SCBI", s.version)
        row("host", s.host)
        if s.target != s.host:
            row("target", s.target)
        row("OS", f"{s.os_name} {s.os_version}".strip())
        lines = textwrap.wrap(" ".join(s.discriminants), 56) or [""]
        row("discriminants", lines[0])
        for line in lines[1:]:
            print(f"{'':<17}{line}")
        row("plug-ins", str(len(s.available_modules())))
        row("plans", " ".join(s.available_plans()) or "none")
        print()
        print("directories")
        for name, value in s.dirs.items():
            row(f"  {name}", value or "-")


if __name__ == "__main__":
    main()
