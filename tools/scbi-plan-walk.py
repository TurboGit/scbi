#!/usr/bin/env python3
"""SCBI API demo: walking a build plan.

Shows the modules of the build plan with their variant and version, then
the modules of the build of MODULEs (default: the modules of the plan) in
build order, dependencies first: meta-modules and OS packages included,
each with the modules needing it and the kind of the dependency.

    tools/scbi-plan-walk.py [--plugins=DIR] [--plan=PLAN] [MODULE...]
"""

from __future__ import annotations

from scbidemo import Error, parser, session


def main() -> None:
    p = parser(__doc__.splitlines()[0])
    p.add_argument("--tests", action="store_true", help="add the tests dependencies")
    p.add_argument("modules", nargs="*", help="module references (default: the modules of the plan)")
    args = p.parse_args()

    with session(args, args.modules) as s:
        print(f"plan: {s.dirs['plan'] or 'none'}")
        for ref in s.plan_entries():
            print(f"  {ref.module:<24} {ref.variant:<12} {ref.kind:<8} {ref.version}")
        print()

        roots = s.plan_modules()
        if not roots:
            print("nothing to walk")
            return
        print(f"build order of {' '.join(roots)}")
        try:
            nodes = s.walk(roots, tests=args.tests)
        except Error as e:
            raise SystemExit(f"error: {e}") from None
        for i, node in enumerate(nodes, 1):
            if node.external:
                what = f"{node.module} (os)"
            else:
                host = "host@" if node.host else ""
                meta = " (meta)" if node.meta else ""
                what = f"{host}{node.module}/{node.variant}:{node.version}{meta}"
            parents = ", ".join(f"{m} ({k})" for m, k in node.parents)
            print(f"{i:3}. {what} <- {parents}")


if __name__ == "__main__":
    main()
