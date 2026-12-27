"""scbi shell: a shell or a command in the environment of modules (port
of scbi-shell).

The environment is computed by the driver (scbi.steps.modenv); then the
user's $SHELL is spawned (or ``$SHELL -c CMD`` for ``--run=CMD``). The
``run`` hooks of a module (``--run`` without a command) are interpreted
(command language).
"""

from __future__ import annotations

import os
import subprocess
import sys

from scbi.bashcompat import words
from scbi.errors import strerror
from scbi.getopt import error_text, getopt
from scbi.winexec import native_path

USAGE = """
SCBI-SHELL {version}

{argv0} shell [options] plug-in1 [plug-in2...]

Starts a shell ($SHELL), or runs a command, in the environment SCBI sets
for the modules: to use a program or a library of the sandbox, or to
build, test and debug a module by hand.

The mode gives the environment and the directory of the shell:

   use      the environment needed to use the modules, in the current
            directory (default)
   build    the environment of the config, build and install steps, in the
            build directory of the module
   tests    the environment of the tests step, in the build directory of
            the module

With the version dev (<module>:dev) the build and tests modes go to the
user's checkout of the module.

Options:

   -h | --help             this help message
   -v | --version          display driver & plug-ins versions
      | --plugins=<dir>    specify the plugins' directory
   -e | --env=<name>       environment file .env-<name>.yaml
      | --build-dir=<dir>  the root build directory
      | --mode:n           the mode: use, build or tests
      | --run[="cmd arg"]  run a command instead of a shell; without a
                           command, the run hook of the module
      | --stat             display some status of current setup

Examples:

   {argv0} shell c-gmp                       a shell to use c-gmp
   {argv0} shell --mode:build c-gmp          a shell to debug its build
   {argv0} shell --run="app --version" app   run a program of a module"""

#  --mode:<m>: (mode, letter of $SCBI_SHELL)
MODES = {"--mode:build": ("build", "b"), "--mode:tests": ("tests", "t"), "--mode:use": ("use", "u")}


def setup_env(modref: str, modules: list[str], mode: str) -> list[tuple]:
    """The environment calls of ``shl-setup-env`` (scbi.steps.modenv)."""
    calls: list[tuple] = []
    for m in modules:
        calls += [("handle-env", "@root", m), ("module-env", "@root", m, "env")]
    if mode == "build":
        calls.append(("handle-build-depends-env", "@root", modref))
    if mode == "tests":
        calls += [("handle-tests-depends-env", "@root", modref), ("module-env", "@root", modref, "tests-env")]
    calls.append(("handle-env", "@root", modref))
    if mode == "build":
        calls.append(("module-env", "@root", modref, "build-env"))
    if mode in ("use", "tests"):
        calls.append(("module-env", "@root", modref, "env"))
    return calls


def main(driver, args: list[str]) -> int:
    #  the run option of an ini section (DO_RUN, DO_RUN_CMD set by the
    #  driver), overridden by --run on the command line
    do_run, run_cmd = driver.get("DO_RUN") or "no", driver.get("DO_RUN_CMD") or ""
    opts: list[str] = []
    for a in args:
        if a.startswith("--run="):
            #  ${1/*=/}: up to the last "="
            do_run, run_cmd = "yes", a.rsplit("=", 1)[1]
        elif a == "--run":
            do_run, run_cmd = "yes", ""
        elif a.startswith("-"):
            opts += words(a)

    parsed, errors = getopt(words(" ".join(opts)), "kld", "mode:use,mode:build,mode:tests")
    if errors:
        sys.stdout.write(error_text(errors))
        print('try "scbi shell --help" for more information.')
        return 1

    mode, letter = "use", "u"
    for a in parsed:
        if a in MODES:
            mode, letter = MODES[a]

    if driver.get("DO_HELP") == "yes":
        print(USAGE.format(version=driver.get("SCBI_VERSION"), argv0=driver.prog))
        return 0

    modules = words(" ".join(driver.modules))
    if not modules:
        print("error: shell/run commands need a plug-in, see scbi shell --help")
        return 0

    #  state of the Bash tool
    driver.set("DO_WARNING_EXTERNAL", "yes")
    shell = driver.get("SHELL")
    if not shell:
        print("$SHELL is not defined, cannot spawn a shell")
        return 1

    from scbi.build import Builder
    from scbi.env import Environment
    from scbi.steps import interp
    from scbi.steps.modenv import ModuleEnv

    builder = Builder(driver)
    target = driver.get("SCBI_TARGET")
    modref = modules[-1]
    shl_module, shl_variant, shl_kind = (driver.plan.module_ref(modref) + [""] * 4)[:3]
    curcd = os.getcwd()

    env = Environment(driver.sv.copy())
    me = ModuleEnv(builder, env)
    me.env.export("SCBI_SHELL", f"{letter}:{shl_module}")
    rc = me.run(setup_env(modref, modules[:-1], mode))
    if rc != 0:
        return rc
    sv = me.env.vars
    environ = sv.environ()
    sys.stdout.flush()

    if do_run == "yes":
        if run_cmd:
            return _spawn([shell, "-c", run_cmd], environ, curcd)
        prefix = f"{driver.get('SCBI_BDIR')}/{shl_module}/{target}-{shl_variant}/install"
        from scbi.plugin.resolve import variant_hooks

        fcts = variant_hooks(driver.registry, shl_module, "run", shl_variant, driver.runner().cross)
        if not fcts:
            driver.log.elog(shl_module, "no", "command", "specified", "for", "run", "option")
            return 0
        for fct in fcts:
            hook = interp.Hook(builder, shl_module, shl_variant, fct, [prefix, target, shl_variant], curcd, sv)
            hook.run(lambda text: (sys.stdout.write(text), sys.stdout.flush()),
                     err=lambda text: (sys.stderr.write(text), sys.stderr.flush()))
        return 0

    #  use: the current directory; build, tests: the build directory of the
    #  module in the sandbox, or the user's checkout for module:dev
    cwd = curcd
    if mode != "use":
        if shl_kind == "DEV":
            if me.is_meta_module(modref):
                tdir = curcd
            else:
                from scbi.sources.data import vcs_dir

                tdir, _ = vcs_dir(builder, f"{shl_module}:dev")
                if not os.path.isdir(tdir):
                    #  (Bash: DIR is emptied before the message)
                    tdir = ""
                    driver.log.elog(shl_module, "no", "user", "checkout", "directory")
        else:
            tdir = f"{builder.target_dir(shl_module, shl_variant)}/build"
        #  stay in a sub-directory of the module's directory
        if tdir and not curcd.startswith(tdir):
            if os.path.isdir(tdir):
                cwd = tdir
            else:
                #  cd fails, the shell starts in the current directory
                sys.stdout.flush()
                print(driver.home_text(f"cd: {tdir}: No such file or directory"), file=sys.stderr)
    return _spawn([shell], environ, cwd)


def _spawn(argv: list[str], environ: dict[str, str], cwd: str) -> int:
    #  Windows: $SHELL is an MSYS2 path (/usr/bin/bash); the directory its
    #  real location, as the kernel of Linux gives it (build of an in-tree
    #  module: the sources)
    argv = [native_path(argv[0]), *argv[1:]]
    if sys.platform == "win32" and cwd:
        cwd = os.path.realpath(cwd)
    try:
        subprocess.run(argv, env=environ, cwd=cwd)
    except OSError as e:
        print(f"{argv[0]}: {strerror(e)}")
        return 1
    return 0
