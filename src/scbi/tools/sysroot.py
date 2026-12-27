"""scbi sysroot: the packages of the target distribution of a cross build,
installed in its sysroot (scbi.sysroot).

The packages needed by modules are the os@ dependencies of their depends
and tests-depends (the build-depends are packages of the host) resolved
for the target distribution, for the modules and all their dependencies,
the plug-ins of their tests-depends included (not the host@ ones, built
for the host). For a module whose variant was
chosen by ``auto``, the packages of its native variant are added: once
installed, the next build uses the native variant.
"""

from __future__ import annotations

import sys
from pathlib import Path

from scbi.bashcompat import words
from scbi.getopt import getopt

USAGE = """
SCBI-SYSROOT {version}

{argv0} sysroot [options] [modules...]

Installs in the sysroot of the target distribution of a cross build
($SCBI_SYSROOT) the packages needed by the modules (the os@ dependencies
of their depends and tests-depends, for the target distribution) which are
not installed, with their dependencies. This command is experimental.

The list of the installed packages and their versions, the lock list, is
then written in $SCBI_SYSROOT/packages.lock: give it to --lock to install
the same packages again. The install scriptlets of the packages not run
yet are interpreted, their programs run by the emulator of the target
($SCBI_SYSROOT_EMULATOR, default wine for Windows). The CMake toolchain
file of the cross build is written in $SCBI_SYSROOT/toolchain.cmake.

Options:

   -h | --help             this help message
   -v | --version          display driver & plug-ins versions
      | --plugins=<dir>    specify the plugins' directory
      | --target=<target>  the target of the cross build (mandatory)
   -e | --env=<name>       the environment file to use
      | --list             list the packages of the target distribution
                           needed by the modules and their installed
                           version (- not installed)
      | --upgrade          upgrade all the packages of the sysroot
      | --lock=<file>      install the packages of a lock list at their
                           version
      | --stat             display some status of current setup

Examples:

   {argv0} --target=x86_64-w64-mingw32ucrt sysroot --list c-gmp
   {argv0} --target=x86_64-w64-mingw32ucrt sysroot c-gmp"""


def needed_packages(driver, modules: list[str]) -> dict[str, list[str]]:
    """The packages of the target distribution needed by the modules: package
    -> the modules needing it, in order."""
    from scbi.build import Builder
    from scbi.walker import Walker, get_pkg_name

    builder = Builder(driver)
    reg, plan = driver.registry, driver.plan
    seen: list[tuple[str, str]] = []

    def callback(argv: list[str]) -> None:
        #  the OS packages listed by the walker (not checked) are skipped:
        #  an alias of several packages shifts the arguments, the plug-ins
        #  only are kept below
        a = argv + [""] * max(0, 2 - len(argv))
        formodule, modref = a[0], a[1]
        if builder.is_host_dep(modref):
            return
        module, variant = (plan.module_ref(modref, formodule) + ["", ""])[:2]
        if reg.plugin_file(module) is not None and (module, variant) not in seen:
            seen.append((module, variant))

    def walk(entry: str, modref: str) -> None:
        Walker(builder).walk(entry, callback, modref, name="sysroot-callback")

    def ref(module: str, variant: str) -> str:
        return f"{module}/{variant}" if variant else module

    for modref in modules:
        walk("for-all-modules-with-meta-ext", modref)
    #  the plug-ins of the tests-depends of the modules found, and all
    #  their dependencies in turn
    walked = {ref(m, v) for m, v in seen}
    tested: set[str] = set()
    i = 0
    while i < len(seen):
        r = ref(*seen[i])
        i += 1
        if r in tested:
            continue
        tested.add(r)
        before = len(seen)
        walk("for-all-modules-tests-depends-with-meta-ext", r)
        for m, v in seen[before:]:
            if ref(m, v) not in walked:
                walked.add(ref(m, v))
                walk("for-all-modules-with-meta-ext", ref(m, v))

    result: dict[str, list[str]] = {}
    for module, variant in seen:
        variants = [variant]
        if ";auto," in plan.plan_hist.get(module, "") and variant != "native" \
                and builder.fn_exists(f"{module}-native-depends"):
            variants.append("native")
        for v in variants:
            for hook in ("depends", "tests-depends"):
                for dep in builder.get_all_depends(module, v, hook):
                    #  os@-<name>[:version|:[v]] or <package>[:version]
                    #  (a plug-in, maybe with a variant: <module>/<variant>)
                    name = dep.split(":", 1)[0]
                    if dep.startswith("host@") or reg.plugin_file(name.split("/", 1)[0]) is not None:
                        continue
                    for pkg in words(get_pkg_name(driver, name, True)):
                        users = result.setdefault(pkg, [])
                        if module not in users:
                            users.append(module)
    return result


def main(driver, args: list[str]) -> int:
    from scbi.sysroot import Sysroot, SysrootError

    opts, _ = getopt(words(" ".join(args)), "hv", "help,version,plugins:,list,upgrade,lock:")
    if driver.get("DO_HELP") == "yes":
        print(USAGE.format(version=driver.get("SCBI_VERSION"), argv0=driver.prog))
        return 0
    do_list, do_upgrade, lock = False, False, ""
    for i, o in enumerate(opts):
        if o == "--list":
            do_list = True
        elif o == "--upgrade":
            do_upgrade = True
        elif o == "--lock" and i + 1 < len(opts):
            lock = opts[i + 1]
        elif o.startswith("--lock="):
            lock = o.split("=", 1)[1]
    modules = words(" ".join(driver.modules))
    if not modules and not do_upgrade and not lock:
        print(f"usage: {driver.prog} sysroot [--list|--upgrade|--lock=<file>] [modules...]", file=sys.stderr)
        return 1

    try:
        sysroot = Sysroot(driver)
        needed = needed_packages(driver, modules) if modules else {}
        if do_list:
            have = sysroot.installed()
            for pkg in sorted(needed):
                print(f"{pkg} {have.get(pkg, '-')} ({' '.join(needed[pkg])})")
            return 0
        sysroot.check()
        sysroot.setup()
        status = 0
        if lock:
            status = sysroot.install_lock(Path(lock))
        if status == 0 and do_upgrade:
            status = sysroot.upgrade()
        if status == 0 and needed:
            have = sysroot.installed()
            missing = [p for p in sorted(needed) if p not in have]
            if missing or not lock:
                status = sysroot.install(missing, refresh=not lock)
        sysroot.run_scriptlets()
        sysroot.fixup()
        sysroot.write_header_aliases()
        toolchain = sysroot.write_toolchain()
        sysroot.write_lock()
        count = len(sysroot.installed())
        print(driver.home_text(f"CMake toolchain file: {toolchain.as_posix()}"))
        print(driver.home_text(f"{count} packages in {driver.get('SCBI_SYSROOT')} (packages.lock)"))
        return 1 if status else 0
    except SysrootError as e:
        sys.stdout.flush()
        print(driver.home_text(f"error: {e}"), file=sys.stderr)
        return 1
