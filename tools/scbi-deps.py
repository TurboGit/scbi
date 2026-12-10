#!/usr/bin/env python3
"""SCBI API demo: a plug-in and its dependencies.

Loads the plug-in of MODULE, shows it (file, inherited plug-ins, variants,
functions), then its direct dependencies, OS packages included: name,
kind (default, build, tests), variant and version in the build plan (for
an OS package: the installed version and the distribution packages).
With --closure, all the modules needed to build MODULE, in build order.

    tools/scbi-deps.py [--plugins=DIR] [--plan=PLAN] [--closure] MODULE [REF...]
"""

from __future__ import annotations

from scbidemo import Error, parser, session


def main() -> None:
    p = parser(__doc__.splitlines()[0])
    p.add_argument("--closure", action="store_true", help="all the modules needed, in build order")
    p.add_argument("module", help="a module reference (module[/variant][:version])")
    p.add_argument("refs", nargs="*", help="other module references setting their variant/version in the plan")
    args = p.parse_args()

    with session(args, [args.module, *args.refs]) as s:
        module = s.module_ref(args.module).module
        try:
            info = s.plugin(module)
        except Error as e:
            raise SystemExit(f"error: {e}") from None
        print(f"plug-in   : {info.name} ({info.file.name})")
        print(f"inherits  : {' '.join(info.inherits) or '-'}")
        print(f"variants  : {' '.join(info.variants) or '-'}")
        print(f"functions : {' '.join(info.functions) or '-'}")
        ref = s.module_ref(module)
        print(f"plan      : {ref.module}/{ref.variant}:{ref.version}")
        print()

        print("dependencies")
        for dep in s.dependencies(module, ref.variant):
            if dep.external:
                version = dep.version or "not installed"
                packages = " ".join(dep.packages) or "-"
                print(f"  {dep.name:<24} {dep.kind:<8} os       {version}  [{packages}]")
            else:
                host = "host@" if dep.host else ""
                print(f"  {host + dep.name:<24} {dep.kind:<8} {dep.variant:<8} {dep.version}")

        if args.closure:
            print()
            print("closure")
            for node in s.walk([args.module]):
                mark = " (os)" if node.external else " (meta)" if node.meta else ""
                name = node.module if node.external else f"{node.module}/{node.variant}:{node.version}"
                parents = ", ".join(f"{p} ({k})" for p, k in node.parents)
                print(f"  {name}{mark} <- {parents}")


if __name__ == "__main__":
    main()
