"""scbi show --plan-diff=<plan>: the differences between the build of the
current build plan and the one of another plan.

Both builds are walked as for --json (scbi.tools.planwalk): the modules
given, or else the modules of each plan, and their dependencies, with the
auto variants resolved. The modules with another reference (variant,
version) and the ones in one build only are listed; the status is 0
when the builds are the same, 1 when they differ, 2 on error.
"""

from __future__ import annotations

import sys
from pathlib import Path

from scbi.bashcompat import words
from scbi.errors import Exit
from scbi.plan import PlanError, PlanLoader, PlanState
from scbi.tools.planwalk import Node, format_ref, plan_modules, walk

#  no build plan
NO_PLAN = "none"

def node_key(node: Node) -> str:
    if node.external:
        return f"os:{node.module}"
    return ("host@" if node.host else "") + (node.plan_key or node.module)


def node_ref(node: Node):
    """(variant, kind, ref), None for an OS package."""
    if node.external:
        return None
    return (node.variant or "default", node.kind, node.ref)


def ref_label(ref) -> str:
    """``/variant:version`` of a reference, ``default`` for the default
    one."""
    if ref is None:
        return ""
    return format_ref("", *ref) or "default"


def build_of(driver, roots: list[str], skip_errors: bool) -> tuple[dict, int]:
    """{key: ref} of the build of the current plan of the driver."""
    from scbi.build import Builder

    nodes, status = walk(driver, Builder(driver), roots, skip_errors=skip_errors)
    build: dict = {}
    for node in nodes:
        build.setdefault(node_key(node), node_ref(node))
    return build, status


def load_plan(driver, name: str) -> int:
    """Replace the plan of the driver by ``name`` (none: no plan), the
    module references of the command line and the auto variants
    resolved (as the driver does at start-up)."""
    driver.plan = PlanState()
    #  the registry and the hook runner see the aliases of the plan
    driver._registry = None
    driver._runner = None
    plan = "" if name == NO_PLAN else name
    driver.set("SCBI_PLAN", plan)
    if plan:
        loader = PlanLoader(driver.plan, Path(driver.get("SCBI_PLUGINS")), driver.discriminants,
                            Path.cwd(), driver.is_built)
        try:
            loader.load(plan)
        except PlanError as e:
            driver.log.elog(e.module, e.message)
            return 1
    if driver.cli_refs_in_plan:
        for module in words(" ".join(driver.modules)):
            driver.set_module_ref(module)
    return driver.rewrite_module_plan(quiet=True)


def diff(driver, other: str) -> int:
    given = words(" ".join(driver.modules))
    #  the modules of the command line, else the ones of each plan: the
    #  walk of a module of a plan failing (no plug-in...) is ignored
    skip_errors = not given
    saved = (driver.plan, driver.get("SCBI_PLAN"), driver._registry, driver._runner)
    name_a = saved[1] or NO_PLAN
    try:
        if load_plan(driver, other) != 0:
            return 2
        build_b, status_b = build_of(driver, given or plan_modules(driver), skip_errors)
    except Exit:
        return 2
    finally:
        driver.plan, plan_a, driver._registry, driver._runner = saved
        driver.set("SCBI_PLAN", plan_a)
    build_a, status_a = build_of(driver, given or plan_modules(driver), skip_errors)
    if status_a or status_b:
        return 2

    changed, only_a, only_b = [], [], []
    for key in sorted(set(build_a) | set(build_b)):
        if key not in build_b:
            only_a.append(key)
        elif key not in build_a:
            only_b.append(key)
        elif build_a[key] != build_b[key]:
            changed.append(key)

    out = []
    if changed:
        width = max(len(k) for k in changed)
        lwidth = max(len(ref_label(build_a[k])) for k in changed)
        for k in changed:
            out.append(f"  {k:<{width}}  {ref_label(build_a[k]):<{lwidth}}  -> {ref_label(build_b[k])}")
    for marker, keys, build in (("-", only_a, build_a), ("+", only_b, build_b)):
        for k in keys:
            ref = build[k]
            out.append(f"{marker} {k}{format_ref('', *ref) if ref else ''}")
    if out:
        print(f"--- plan {name_a}")
        print(f"+++ plan {other}")
        sys.stdout.write("\n".join(out) + "\n")
        sys.stdout.flush()
        return 1
    return 0
