"""Handling of a module: sources, up-to-date check, environment, steps,
global install (port of handle-module and its helpers from the scbi
driver).

Everything runs in Python (no Bash): the sources (scbi.sources), the
environment of the module and its dependencies (scbi.steps.modenv), the
steps and their logs (scbi.steps.wrapper, scbi.steps.generic, the
command hooks interpreted by scbi.steps.interp).
"""

from __future__ import annotations

import contextlib
import copy
import fnmatch
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from scbi import state, steptime
from scbi.bashcompat import words
from scbi.bashenv import ShellVars
from scbi.env import Environment
from scbi.errors import Exit
from scbi.hooks import sandbox
from scbi.hooks.context import HookContext
from scbi.modref import is_host_prefixed, strip_host
from scbi.plugin.model import Commands
from scbi.plugin.resolve import get_hook
from scbi.sources import handle as sources
from scbi.sources.buildid import build_id
from scbi.sources.data import archive_exists, vcs_data
from scbi.steps import generic as generic_steps
from scbi.steps import interp
from scbi.steps import wrapper as step_wrapper
from scbi.steps.final import FinalStep
from scbi.textio import write_text
from scbi.vercmp import VERSION_ERROR, VERSION_OK, check_versions, get_version_number
from scbi.walker import Walker
from scbi.winexec import which

#  is-module-up-to-date statuses
V_MATCHING, SRC_CHANGED, V_NOT_MATCHING, V_CANNOT_GET, V_ERROR = 0, 1, 2, 3, 4
B_FORCED, B_NOTYET, B_NOT_UPTODATE, V_NATIVE, V_NATIVE_MATCHING = 5, 6, 7, 8, 9

UPTODATE_MESSAGES = {
    SRC_CHANGED: ("trigger: sources changed", True),
    V_NOT_MATCHING: ("trigger: versions not matching", True),
    V_CANNOT_GET: ("trigger: cannot get version", True),
    V_ERROR: ("trigger: version error", True),
    B_FORCED: ("trigger: forced", False),
    B_NOTYET: ("trigger: not yet built", True),
    B_NOT_UPTODATE: ("trigger: build not up-to-date", True),
}


def _read_first_line(path: Path) -> str:
    """read-content: first line of a file ("" if missing)."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.readline().rstrip("\n")
    except OSError:
        return ""


#  set in the environment of a run for the host of a host@ dependency
HOST_BUILD_ENV = "SCBI_HOST_BUILD"


class Builder:
    def __init__(self, driver):
        self.d = driver
        #  the build records of the sandbox
        self.states = state.of(driver)
        #  (module, variant) -> the ids computed by this run
        self._wanted: dict[tuple[str, str], state.Wanted] = {}
        self.modules_list: list[str] = []
        self.handled: set[str] = set()
        #  the host@ dependencies built for the host in this run
        self.host_built: set[str] = set()
        #  the variant of the build for the host of the host@ dependencies
        self.host_variants: dict[str, str] = {}
        #  a run for the host of a host@ dependency (run_host_build): the
        #  modules already handled by the runs for the host before it in the
        #  same run (host_handled_file), skipped as if handled by itself
        self.host_build = driver.environ.get(HOST_BUILD_ENV) == "yes"
        self.host_handled: set[str] = set(self.read_host_handled()) if self.host_build else set()
        self.modules_dir: dict[str, str] = {}
        #  the value hooks see the directories of the modules too
        driver.runner().modules_dir = lambda: self.modules_dir
        self.flatdir: dict[str, str] = {}
        self.ftdir = 1
        #  the sources fetched ahead (--update:prefetch: scbi.sources.prefetch)
        self.prefetcher = None
        #  a worker of a parallel build: only its module is built
        from scbi import parallel

        self.worker = parallel.is_worker(driver)
        #  the meta-modules aggregating the modules being handled, the
        #  innermost first (Registry.agg_scope); for a worker, the ones
        #  aggregating its module
        self.agg_metas: tuple[str, ...] = parallel.worker_agg_metas(driver)
        #  the modules (module+variant+ref) which are a default dependency
        #  of a module of a sequential build (scbi.walker, default_modules),
        #  for the final step
        self.default_modules: set[str] = set()

    # ------------------------------------------------------------ helpers

    def wanted(self, module: str, variant: str) -> state.Wanted:
        """The ids of the module computed by this run."""
        return self._wanted.setdefault((module, variant), state.Wanted())

    def get(self, name: str) -> str:
        return self.d.get(name)

    def set(self, name: str, value: str) -> None:
        self.d.set(name, value)

    def out(self, line: str) -> None:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()

    def ilog(self, module: str, *msg: str, tee: str | None = None) -> None:
        self.d.log.ilog(module, *msg, tee=tee)

    def elog(self, module: str, *msg: str) -> None:
        self.d.log.elog(module, *msg)

    def chdir_root(self) -> None:
        """The plug-ins are loaded in $SCBI_ROOT, or in $SCBI_BDIR (created
        by the driver) when the build directory is not under the root
        directory and this one does not exist."""
        root = self.get("SCBI_ROOT")
        os.chdir(root if os.path.isdir(root) else self.get("SCBI_BDIR"))

    def ctx(self, module: str, variant: str, hook: str = "config") -> HookContext:
        """Context of the driver shell: the driver variables are the
        environment (changes are applied back by env_code)."""
        d = self.d
        return HookContext(
            module=module, variant=variant, hook=hook,
            env=Environment(d.sv), plan=d.plan, modules_list=list(self.modules_list),
            host=self.get("SCBI_HOST"), target=self.get("SCBI_TARGET"),
            discriminants=frozenset(d.discriminants), cwd=Path.cwd(),
            arrays={"SCBI_MODULES_DIR": dict(self.modules_dir)},
            scbi_bdir=self.get("SCBI_BDIR"),
        )

    def final_step(self, hook, ctx) -> None:
        """``module-final-step`` of the environment file (an
        error in it is reported, the build goes on as with Bash)."""
        sys.stdout.flush()
        try:
            hook(ctx)
        except Exception as e:  # noqa: BLE001 - the user's code
            self.elog(ctx.module, "module_final_step:", f"{type(e).__name__}:", str(e))
        sys.stdout.flush()

    def module_environment(self, module: str, variant: str, calls, hook: str = "config") -> int:
        """The environment setup of a module applied to the driver
        variables: ``calls`` of scbi.steps.modenv.ModuleEnv.run (a
        ``module-env`` call ending with ``record`` has its output appended
        to $SCBI_ENV_MODULE, which is then unset). Returns the status."""
        from scbi.steps import modenv

        d = self.d
        sys.stdout.flush()
        me = modenv.ModuleEnv(self)
        rc = me.run(calls)
        d.sv = me.env.vars
        if any(c[-1] == "record" for c in calls):
            d.sv.values.pop("SCBI_ENV_MODULE", None)
            d.sv.exported.discard("SCBI_ENV_MODULE")
        return rc

    def module_env(self, calls) -> ShellVars:
        """The driver variables after the environment setup ``calls`` (see
        module_environment) run on a copy: the driver is not changed (a
        sub-shell in Bash)."""
        from scbi.steps import modenv

        me = modenv.ModuleEnv(self, Environment(self.d.sv.copy()))
        saved = dict(self.modules_dir)
        try:
            me.run(calls, out=lambda line: None)
        finally:
            self.modules_dir = saved
        return me.env.vars

    def fn_exists(self, name: str) -> bool:
        """A function of the loaded plug-ins."""
        return name in self.d.registry.functions

    def target_dir(self, module: str, variant: str, file: str = "") -> str:
        """Port of ``get-target-dir``."""
        bdir, target = self.get("SCBI_BDIR"), self.get("SCBI_TARGET")
        tdf = f"{bdir}/{module}/{target}-{variant}"
        lnk = self.get("SCBI_LNK")
        if self.get("DO_FLAT") == "yes":
            key = f"{module}-{variant}"
            val = self.flatdir.get(key, "")
            if val:
                pass
            elif sandbox.is_link(tdf):
                val = os.path.realpath(tdf)
                self.flatdir[key] = val
            elif os.path.isfile(tdf + lnk):
                val = os.path.realpath(f"{bdir}/{module}/{_read_first_line(Path(tdf))}")
                self.flatdir[key] = val
            else:
                while os.path.isdir(f"{bdir}/{self.ftdir}"):
                    self.ftdir += 1
                val = f"{bdir}/{self.ftdir}"
                os.makedirs(f"{bdir}/{module}", exist_ok=True)
                shutil.rmtree(tdf, ignore_errors=True)
                #  Windows: a junction to an existing directory
                os.makedirs(val, exist_ok=True)
                sandbox.make_link(f"../{self.ftdir}", tdf)
                self.flatdir[key] = val
        else:
            val = tdf
            if sandbox.is_link(tdf):
                real = os.path.realpath(tdf)
                shutil.rmtree(real, ignore_errors=True)
                sandbox.remove_link(tdf)
        return val + (f"/{file}" if file else "")

    def dep_build_id(self, module: str, variant: str) -> str:
        """The build id of a dependency for the target of this
        run (of its last build, also when it is not complete), "" when it
        was never built."""
        return self.states.build(module, variant).build_id

    def is_host_dep(self, modref: str) -> bool:
        """A ``host@`` dependency in a cross build: the build of the module
        for the host is used (in a native build it is the module itself)."""
        return is_host_prefixed(modref) and self.get("SCBI_HOST") != self.get("SCBI_TARGET")

    def host_dir(self, module: str, variant: str) -> str:
        """The target directory of the build of ``module`` for the host (no
        change made, the flat link followed)."""
        tdf = self.states.build_dir(module, variant, self.get("SCBI_HOST"))
        return os.path.realpath(tdf) if sandbox.is_link(tdf) else tdf

    def host_state(self, module: str, variant: str) -> state.BuildState:
        """The records of the build of ``module`` for the host."""
        return self.states.build(module, variant, self.get("SCBI_HOST"))

    def hook_value(self, module: str, variant: str, hook: str) -> str | None:
        tvdir = self.target_dir(module, variant)
        return self.d.runner().hook_value(module, variant, hook,
                                          [f"{tvdir}/install", self.get("SCBI_TARGET"), variant],
                                          self.d.plan, self.modules_list)

    def is_hook_true(self, module: str, variant: str, hook: str, default: str) -> bool:
        value = self.hook_value(module, variant, hook) or ""
        value = (value or default).upper()
        return value in ("TRUE", "YES")

    def target_error(self, formodule: str, module: str, variant: str) -> str:
        """The error when MODULE cannot be built for the target (its
        ``targets`` hook), "" when it can. Never one when nothing is built
        (--purge:only, --clean-install)."""
        if self.get("DO_PURGE") == "only" or self.get("DO_CLEAN_INSTALL") == "yes":
            return ""
        patterns = (self.hook_value(module, variant, "targets") or "").split()
        target = self.get("SCBI_TARGET")
        if not patterns or any(fnmatch.fnmatchcase(target, p) for p in patterns):
            return ""
        needed = "" if formodule == "@root" else f", needed by {re.split('[/:]', formodule)[0]}"
        return f"cannot be built for {target} (supported targets: {' '.join(patterns)}){needed}"

    def load_module(self, module: str, variant: str) -> None:
        """Port of ``load-module``: plug-in loaded, meta/final recorded."""
        reg = self.d.registry
        reg.load_module(module)
        key = f"{module}.{variant}"
        if key not in reg.loaded:
            mods = self.d.runner().variant_values(
                module, variant, "modules", [self.get("SCBI_PREFIX"), self.get("SCBI_TARGET"), variant],
                self.d.plan, self.modules_list)
            if not "".join(mods).strip():
                reg.loaded[key] = "final"
            else:
                reg.loaded[key] = "meta"
                if get_hook(reg, module, variant, "aggregate", self.d.runner().cross):
                    #  $FCT $SCBI_PREFIX $SCBI_TARGET $variant
                    reg.loaded[f"{key}.agg"] = self.d.runner().hook_value(
                        module, variant, "aggregate",
                        [self.get("SCBI_PREFIX"), self.get("SCBI_TARGET"), variant],
                        self.d.plan, self.modules_list) or ""

    # -------------------------------------------------------- up-to-date

    def is_module_up_to_date(self, modref: str, formodule: str, module: str, variant: str, ref: str) -> int:
        """Port of ``is-module-up-to-date``."""
        #  check-archive-exists ... && kind=VERSION (kind is not used after)
        archive_exists(self, module, variant, ref)

        fct = get_hook(self.d.registry, module, variant, "version", self.d.runner().cross)
        if fct:
            tdir = tempfile.mkdtemp()
            cwd = os.getcwd()
            os.chdir(tdir)
            try:
                sv = self.module_env([
                    ("handle-build-depends-env", "@root", modref),
                    ("module-env", "@root", modref, "env"),
                    ("module-env", "@root", modref, "build-env")])
                chunks: list[str] = []
                interp.Hook(self, module, variant, fct,
                            [self.get("SCBI_PREFIX"), self.get("SCBI_TARGET"), variant], tdir, sv).run(
                    chunks.append, err=lambda text: None)
                mver = "".join(chunks).rstrip("\n")
            finally:
                os.chdir(cwd)
                shutil.rmtree(tdir, ignore_errors=True)
        else:
            mver = VERSION_OK

        wanted = self.wanted(module, variant)
        built = self.states.build(module, variant)
        rsid = bool(built.source_id) and built.source_id != wanted.source_id

        #  get-version-number VAR $value: unquoted, first word only
        mver = get_version_number((words(mver) or [""])[0])
        nref = "0" if ref.upper() == "NONE" else get_version_number((words(ref) or [""])[0])

        #  --force, force@<module> (not a module kept)
        forced = self.d.is_forced(module, variant)
        if forced:
            self.states.update_build(module, variant, lambda s: s.steps.clear())
            rbid = ebid = True
        else:
            ebid = not built.complete
            rbid = ebid or built.build_id != wanted.build_id

        cver = check_versions(nref, ">", mver)

        if variant == "native":
            return V_NATIVE if ebid else V_NATIVE_MATCHING
        if rsid and not ebid:
            return SRC_CHANGED
        if cver:
            return V_NOT_MATCHING
        if not mver:
            return V_CANNOT_GET
        if mver == VERSION_ERROR:
            return V_ERROR
        if rbid:
            if forced:
                return B_FORCED
            return B_NOTYET if ebid else B_NOT_UPTODATE
        return V_MATCHING

    def fresh_build_dir(self, module: str, variant: str, ref: str, tvdir: str) -> None:
        """The build directory of an out-of-tree module, configured and built
        again, is removed when the reference it was built from (version,
        branch: build-ref of its state) is not the one built now: what an
        earlier configuration left there (a CMake cache...) is for other
        sources. A new commit of the same branch keeps it (incremental
        build). Not without a record (builds of a former driver) nor when
        the configuration is not run."""
        if (self.get("SCBI_ISOOT") != "true" or self.get("DO_CONFIG") != "yes"
                or self.get("DO_BUILD") != "yes"):
            return
        #  the reference as the build displays it (NONE: the default branch)
        ref = self.display_ref(module, variant, ref)
        before = self.states.build(module, variant).build_ref
        build = f"{tvdir}/build{self.get('SCBI_LNK')}"
        if before and before != ref and os.path.lexists(build):
            self.ilog(module, f"build directory removed: built from {before}, now {ref}")
            _rm(build)
        self.states.update_build(module, variant, lambda s: setattr(s, "build_ref", ref))

    # ------------------------------------------------------------ records

    def has_step(self, module: str, variant: str, step: str) -> bool:
        """The module has something to run for the step (its pre- and post-
        hooks included)."""
        for hook in (f"pre-{step}", step, f"post-{step}"):
            fct = get_hook(self.d.registry, module, variant, hook, self.d.runner().cross)
            if fct and not step_wrapper.is_nop(self.d.registry.functions.get(fct)):
                return True
        return False

    def restart_step(self, module: str, variant: str, tvdir: str) -> tuple[str, str]:
        """For a module not up to date, the step to restart from when what
        its build made can be kept: (install or wrapup, message), ("", "")
        for a full build. Only when all the steps are asked for; not with
        --check-deps (it needs all the steps)."""
        from scbi import depcheck

        wanted, built = self.wanted(module, variant), self.states.build(module, variant)
        if (variant == "native" or built.complete and built.build_id == wanted.build_id
                or not self.binary_store_upload() or built.source_id != wanted.source_id
                or depcheck.modes(self.d)):
            return "", ""
        same = bool(wanted.build_id) and built.build_id == wanted.build_id
        if same and built.steps.get("install") == state.DONE:
            return "wrapup", "trigger: wrapup not completed"
        if (wanted.compile_id and built.compile_id == wanted.compile_id and built.resumable
                and all(built.steps.get(s) == state.DONE for s in ("setup", "config", "build"))
                and os.path.isdir(f"{tvdir}/build")):
            return "install", "trigger: install not completed" if same else "trigger: install hooks changed"
        return "", ""

    def start_build(self, module: str, variant: str, restart: str = "") -> None:
        """The records of a build starting (from the step ``restart``): its
        ids; the steps to run are no more done, the ones before them are
        only if they were for the same ids."""
        wanted = self.wanted(module, variant)
        steps = words(self.get("STEPS"))
        wrapup = self.has_step(module, variant, "wrapup")

        def start(s: state.BuildState) -> None:
            same = bool(restart) or wanted.build_id in ("", s.build_id)
            before, s.steps = s.steps, {}
            for step in state.STEPS:
                if step in steps:
                    break
                if same and before.get(step) == state.DONE:
                    s.steps[step] = state.DONE
            #  the steps not run by choice
            if "build" in steps:
                for step in ("setup", "config"):
                    if step not in steps:
                        s.steps.setdefault(step, state.SKIPPED)
                s.resumable = False
            if not wrapup or "wrapup" not in steps and ("install" in steps or restart):
                s.steps["wrapup"] = state.SKIPPED
            if wanted.compile_id:
                s.compile_id = wanted.compile_id
            s.binary_key, s.binary_components = "", None
            #  none for a native variant: the one of its first installation
            if wanted.build_id:
                s.build_id = wanted.build_id
            if wanted.build_deps is not None:
                s.build_deps = wanted.build_deps

        self.states.update_build(module, variant, start)

    def record_build_plan(self, module: str, variant: str) -> None:
        """Port of ``record-build-plan``."""
        from scbi.planview import list_build_plan

        path = Path(self.target_dir(module, variant)) / "logs" / "build-plan"
        write_text(path, "# build plan\n" + "".join(f"{ln}\n" for ln in list_build_plan(self.d.plan)))

    def record_module_env(self, module: str, variant: str) -> None:
        """Port of ``record-module-env``."""
        log = Path(self.get("SCBI_LOGS"), self.get("TODAY"),
                   f"{self.get('SCBI_TARGET')}-{module}-{variant}-env.log")
        env = self.d.base_env()
        with open(log, "w", encoding="utf-8", newline="\n") as f:
            f.write("==================== env \n")
            f.writelines(f"{k}={v}\n" for k, v in env.items())
        for tool, args in (("gprls", ["-v"]), ("gcc", ["-v"])):
            if which(tool, env.get("PATH")):
                with open(log, "a", encoding="utf-8", newline="\n") as f:
                    f.write(f"==================== {tool} \n")
                    f.flush()
                    subprocess.run([tool, *args], stdout=f, stderr=f if tool == "gcc" else subprocess.DEVNULL,
                                   env=env)

    def write_env_cmd(self, module: str, variant: str, envtmp: Path) -> None:
        tvdir = self.target_dir(module, variant)
        logs_dir = f"{tvdir}/logs"
        path = Path(logs_dir, "env.cmd")
        path.unlink(missing_ok=True)
        out: list[str] = []
        if os.path.isdir(tvdir):
            out += ["", "# SCBI global settings"]
            for name, value in self.d.base_env().items():
                if not name.startswith("SCBI_"):
                    continue
                if name in ("SCBI_JOBS", "SCBI_HALF_JOBS"):
                    line = f"export {name}=${{{name}:-{value}}}"
                elif name == "SCBI_PLUGINS":
                    line = f"export {name}='{logs_dir}'"
                else:
                    line = f"export {name}='{value}'"
                out.append(" ".join(words(line)))
        text = "\n".join(out) + ("\n" if out else "")
        text += envtmp.read_text(encoding="utf-8") if envtmp.exists() else ""
        target, bdir = self.get("SCBI_TARGET"), self.get("SCBI_BDIR")
        lines = ["", "# SCBI_MODULES_DIR", "declare -A SCBI_MODULES_DIR=("]
        for key, v in self.modules_dir.items():
            v = v.replace(target, "$SCBI_TARGET", 1)
            v = v.removeprefix(bdir)
            lines.append(f'  ["{key}"]="$SCBI_BDIR{v}"')
        lines.append(")")
        write_text(path, text + "\n".join(lines) + "\n")

    def triggered_by(self, module: str, variant: str, built: state.BuildState) -> None:
        """Port of ``triggered-by``: dependencies whose build id changed."""
        if not built.build_deps:
            return
        old = {bid for _, bid in built.build_deps}
        for name, bid in sorted(self.wanted(module, variant).build_deps or []):
            if bid not in old:
                self.ilog(module, f"  ↳ {name} changed")

    # -------------------------------------------------------------- prefix

    def handle_prefix(self, module: str, variant: str, ref: str, log: str) -> tuple[bool, str]:
        """Port of ``handle-prefix``: (success, install dir)."""
        tvdir = self.target_dir(module, variant)
        fct = get_hook(self.d.registry, module, variant, "prefix", self.d.runner().cross)
        if fct and self.get("SCBI_DEFAULT_PREFIX") == "yes":
            idir = self.hook_value(module, variant, "prefix") or ""
        else:
            idir = self.get("SCBI_PREFIX")
        if idir.upper() == "NONE":
            self.ilog(module, "skip global install")
            return True, idir
        if (not self.d.is_kept(module, variant) and self.get("DO_INSTALL") != "no"
                and os.path.isdir(f"{tvdir}/install")):
            bdir = self.get("SCBI_BDIR")
            idest = idir.replace(bdir, "<sandbox>", 1) if bdir else idir
            idest = self.d.home_text(idest)
            self.ilog(module, "copy install into", idest)
            target = self.get("SCBI_TARGET")
            self.states.update_module(
                module, lambda s: s.installs.update({target: state.Install(variant, idir)}))
            sudo = []
            try:
                os.makedirs(idir, exist_ok=True)
            except OSError:
                sudo = ["sudo"]
            if not os.access(idir, os.W_OK):
                sudo = ["sudo"]
            if sudo:
                #  created by os.makedirs otherwise
                subprocess.run([*sudo, "mkdir", "-p", f"{idir}/"])
            from scbi import parallel

            #  appended to the report log (not truncated); one global
            #  install at a time in a parallel build
            lock = (parallel.file_lock(f"{bdir}/.install.lock") if parallel.in_build(self.d)
                    else contextlib.nullcontext())
            #  rsync -a --force install/. <idir>/. in Python (scbi.fsync),
            #  run with sudo when needed
            from scbi import fsync

            with lock, open(log, "a", encoding="utf-8", newline="\n") as f:
                if self.install_conflicts(module, tvdir, idir):
                    raise Exit(1)
                if sudo:
                    rc = subprocess.run([*sudo, *fsync.command(f"{tvdir}/install/.", f"{idir}/.", force=True)],
                                        stdout=f, stderr=f).returncode
                else:
                    rc = fsync.sync(f"{tvdir}/install/.", f"{idir}/.", force=True, out=f.write)
            return rc == 0, idir
        return True, idir

    def install_conflicts(self, module: str, tvdir: str, idir: str) -> bool:
        """The files of the module already installed in IDIR by other
        modules (a warning, an error with --check-deps:error), or by no
        module of the sandbox (a note); True on error."""
        from scbi import conflicts, depcheck

        owners, unowned = conflicts.install_conflicts(self.d, module, tvdir, idir)
        error = "error" in depcheck.modes(self.d)
        log = self.elog if error else self.ilog
        for other in sorted(owners):
            files = owners[other]
            log(module, *words(f"{'error' if error else 'warning'}: install conflict with {other}"
                               f" ({len(files)} file{'s' if len(files) > 1 else ''}):"), depcheck.shown(files))
        if unowned:
            self.ilog(module, *words(f"note: overwrites files installed by no module of the sandbox"
                                     f" ({len(unowned)}):"), depcheck.shown(unowned))
        return bool(owners) and error

    def aggregate_conflicts(self, meta: str, agg) -> bool:
        """Two modules of an aggregate meta-module installing the same
        file: a warning, an error with --check-deps:error; True on error."""
        from scbi import depcheck

        error = "error" in depcheck.modes(self.d)
        log = self.elog if error else self.ilog
        for (module, other), files in sorted(agg.conflicts.items()):
            log(meta, *words(f"{'error' if error else 'warning'}: aggregate conflict, {module} overwrites"
                             f" {other} ({len(files)} file{'s' if len(files) > 1 else ''}):"),
                depcheck.shown(sorted(files)))
        return bool(agg.conflicts) and error

    # ------------------------------------------------------------- module

    def handle_module(self, formodule: str, modref: str, depends_kind: str, is_aggregated: str) -> None:
        d = self.d
        if self.worker and formodule != "@root":
            #  parallel build: the dependencies and the modules of a
            #  meta-module are built by other workers, before this one;
            #  the caller records their build id
            return
        info = d.plan.module_ref(modref, formodule)
        if len(info) > 4:
            self.elog(info[0], *info[4:])
            raise Exit(1)
        module, variant, kind, ref = (info + [""] * 4)[:4]

        d.set("SCBI_CURRENT_MODULE", module)

        key = f"{module}+{variant}+{ref}"
        if any(h.startswith(key) for h in self.handled) or key in self.host_handled:
            return
        self.handled.add(key)
        with open(self.get("SCBI_HANDLED"), "a", encoding="utf-8", newline="\n") as f:
            f.write(key + "\n")
        if self.host_build:
            self.record_host_handled(key)
        #  the second scope of the functions and variables of its hooks
        d.registry.agg_scope[module] = self.agg_metas if is_aggregated not in ("", "no") else ()

        if ref == "skip":
            self.ilog(module, "%BModule", f"%t{module}%c", "marked to be skipped")
            return

        #  the report log of the module (the driver messages, the output of
        #  the VCS and generic commands): one file per module and day
        log = d.log.report(module).as_posix()
        d.set("log", log)
        self.chdir_root()

        if d.registry.plugin_file(module) is None:
            self.out(f"error: no description for module {module}")
            raise Exit(1)

        self.load_module(module, variant)

        d.set("SCBI_ISOOT", "true")
        if not self.is_hook_true(module, variant, "out-of-tree", "TRUE"):
            d.set("SCBI_ISOOT", "false")

        if formodule != "@root" and self.is_hook_true(module, variant, "only-explicit-build", "FALSE"):
            self.progress_next(module, variant)
            self.ilog(module, "%BModule", f"%t{module}%c", "built only if explitly specified")
            return

        #  found before the build (driver.check_targets), except a module of
        #  a meta-module with a plan hook
        error = self.target_error(formodule, module, variant)
        if error:
            d.log.elog_raw(module, error)
            raise Exit(1)

        self.modules_list.append(module if variant == "default" else f"{module}/{variant}")
        try:
            self._handle_module(formodule, modref, depends_kind, is_aggregated,
                                module, variant, kind, ref, log)
        finally:
            self.modules_list.pop()

    def progress_next(self, module: str, variant: str) -> None:
        """The progress ``[n/N] module`` (scbi.log.Progress) when the module
        starts its own work: after its dependencies, so the module shown is
        the one being built."""
        progress = getattr(self.d, "progress", None)
        if progress is not None:
            progress.next(module if variant == "default" else f"{module}/{variant}")

    def _handle_module(self, formodule, modref, depends_kind, is_aggregated,
                       module, variant, kind, ref, log) -> None:
        d = self.d
        bdir = self.get("SCBI_BDIR")
        tvdir = self.target_dir(module, variant)
        if self.get("DRY_RUN") != "yes":
            os.makedirs(f"{tvdir}/logs", exist_ok=True)
            if self.get("DO_FLAT") == "yes":
                os.makedirs(f"{bdir}/{module}", exist_ok=True)
            self.states.upgrade(module)

        if d.registry.loaded.get(f"{module}.{variant}") == "meta":
            #  in a sub-shell in Bash
            saved = (copy.deepcopy(d.sv), copy.deepcopy(d.plan), os.getcwd(), dict(self.modules_dir))
            try:
                res = self.handle_meta_module(formodule, module, variant, ref, depends_kind,
                                              is_aggregated, log)
            except Exit as e:
                res = e.status
            finally:
                d.sv, d.plan, cwd, self.modules_dir = saved
                os.chdir(cwd)
            if res != 0:
                raise Exit(1)
            return

        self.wanted(module, variant).build_deps = None

        if self.get("DEPS") == "yes":
            #  in a sub-shell in Bash
            saved = (copy.deepcopy(d.sv), os.getcwd())
            try:
                self.handle_all_depends(modref, module, variant, is_aggregated)
            finally:
                d.sv, cwd = saved
                os.chdir(cwd)
        else:
            self.check_host_depends(module, variant)

        self.progress_next(module, variant)

        if self.get("DRY_RUN") == "yes":
            self.out(modref)
            return

        d.log.clog(module)

        purge = self.get("DO_PURGE")
        #  purge@<module>: this module purged; with --purge:only, only the
        #  purge@ modules are purged (none is built)
        if getattr(d, "purge_modules", None):
            selected = d.is_purged(module, variant)
            do_purge = selected or purge == "yes"
        else:
            do_purge = purge in ("yes", "only")
        #  checked before the build: a module built by this run is not kept
        if d.is_kept(module, variant):
            do_purge = False
        if do_purge:
            self.ilog(module, "%BPurging", f"%t{module}%c", "for", f"{self.get('SCBI_TARGET')}/{variant}")
            if os.path.isdir(f"{bdir}/{module}"):
                sys.stdout.flush()
                generic_steps.Generic(self, formodule, module, variant,
                                      self.target_dir(module, variant)).step("purge", None)

        if self.get("DO_CLEAN_INSTALL") == "yes":
            self.ilog(module, "Clean", module, "install for", f"{self.get('SCBI_TARGET')}/{variant}")
            if os.path.isdir(f"{bdir}/{module}"):
                sys.stdout.flush()
                generic_steps.Generic(self, formodule, module, variant, str(tvdir)).clean_install(
                    f"{tvdir}/install", self.get("SCBI_TARGET"))
            return

        if purge == "only":
            return

        disp = self.display_ref(module, variant, ref)

        d.log.line_sep()
        self.ilog(module, "%BBuilding", f"%t{module}%c", f"[%g{' '.join(variant.split('.'))}%c]",
                  f"(%g{disp}%c)")

        start = time.monotonic()

        if formodule != "@root" or self.worker:
            self.needed_by(module, log)

        if self.get("SCBI_HOST") == self.get("SCBI_TARGET"):
            self.ilog(module, "native", self.get("SCBI_TARGET"))
        else:
            self.ilog(module, "cross", self.get("SCBI_TARGET"))

        os.makedirs(tvdir, exist_ok=True)

        #  the module sub-shell: state restored afterwards
        saved = (copy.deepcopy(d.sv), dict(self.modules_dir), os.getcwd())
        try:
            res, _is_uptodate = self.module_subshell(formodule, modref, depends_kind, is_aggregated,
                                                    module, variant, kind, ref, log, tvdir)
        finally:
            d.sv, self.modules_dir, cwd = saved
            os.chdir(cwd)
        if res != 0:
            raise Exit(1)

        if self.get("DO_ARCHIVE") == "yes":
            os.chdir(tvdir)
            for p in Path(tvdir).glob(f"{module}-bin.tar*"):
                p.unlink()
            #  tar cf <module>-bin.tar --directory=install . then bzip2 -9
            from scbi import archives

            _, msgs = archives.create_tar(f"{module}-bin.tar.bz2", [("install", ".")], "bz2", 9)
            if msgs:
                sys.stderr.write(msgs)
                sys.stderr.flush()

        ok, idir = self.handle_prefix(module, variant, ref, log)
        if not ok:
            self.elog(module, "fail to copy to", idir)

        secs = int(time.monotonic() - start)
        if secs >= 5:
            self.ilog(module, "timing:", time.strftime("%H:%M:%S", time.gmtime(secs)))

        self.ilog(module, "End", "Building", module, f"[{' '.join(variant.split('.'))}]", f"({disp})")
        d.log.line_sep()

    # -------------------------------------------------------- meta-module

    def handle_meta_module(self, formodule: str, meta: str, variant: str, ref: str,
                           depends_kind: str, is_aggregated: str, log: str) -> int:
        """Port of ``handle-meta-module``; returns the status."""
        from scbi.plan import PlanError, PlanLoader

        d = self.d
        bdir = self.get("SCBI_BDIR")
        reg = d.registry
        cross = d.runner().cross
        vdisp = " ".join(variant.split("."))

        if get_hook(reg, meta, variant, "plan", cross):
            name = d.runner().hook_value(meta, variant, "plan", [self.get("SCBI_PLAN")], d.plan,
                                         self.modules_list) or ""
            first = (words(name) or [""])[0]
            try:
                PlanLoader(d.plan, Path(self.get("SCBI_PLUGINS")), d.discriminants,
                           Path.cwd()).load(first)
            except PlanError as e:
                d.log.elog(e.module, e.message)
                raise Exit(1) from None

        dry = self.get("DRY_RUN") == "yes"
        if not dry:
            self.record_build_plan(meta, variant)

        fct_setup = get_hook(reg, meta, variant, "setup", cross)
        fct_wrapup = get_hook(reg, meta, variant, "wrapup", cross)
        fct_agg = get_hook(reg, meta, variant, "aggregate", cross)

        agg_mode = "no"
        if fct_agg:
            #  $FCT_AGG $SCBI_PREFIX $TARGET $VARIANT ($TARGET: caller's global)
            agg_mode = d.runner().hook_value(
                meta, variant, "aggregate", [self.get("SCBI_PREFIX"), self.get("TARGET"), variant],
                d.plan, self.modules_list) or ""

        #  a parallel build: the setup of the meta-module (before its
        #  modules) and its wrapup (after them) are two workers
        from scbi import parallel

        phase = parallel.worker_meta_phase(d)

        if self.get("DEPS") == "yes" and phase != "setup":
            #  The build dependencies of the meta-module are not in its
            #  modules: never aggregated
            for dmodule in self.get_all_depends(meta, variant, "build-depends"):
                if self.handle_depends(meta, dmodule, "build", "no") != 0:
                    return 1

        if dry:
            #  the modules listed only: no hook run, the installation of an
            #  aggregate and the records kept
            if self.get("DEPS") == "yes" or (not fct_setup and not fct_wrapup):
                for m in words("\n".join(d.runner().variant_values(
                        meta, variant, "modules", [self.get("SCBI_PREFIX"), self.get("SCBI_TARGET"), variant],
                        d.plan, self.modules_list))):
                    self.handle_module(meta, m, "default", agg_mode)
            self.progress_next(meta, variant)
            self.out(meta if variant == "default" else f"{meta}/{variant}")
            return 0

        def internal_wrapper(fct: str) -> int:
            if not fct:
                return 0
            return step_wrapper.StepWrapper(self, meta, variant).internal(f"{bdir}/install", fct)

        start = time.monotonic()
        if not self.worker or phase == "setup":
            self.progress_next(meta, variant)
            d.log.line_sep()
            self.ilog(meta, "%BMetamodule", f"%t{meta}%c", f"[%g{vdisp}%c]", "setup")
            if formodule != "@root" or self.worker:
                self.needed_by(formodule, log)

            if internal_wrapper(fct_setup) != 0:
                return 1
            self.ilog(meta, "End", "metamodule", meta, f"[{vdisp}]", "setup")
            d.log.line_sep()
            if phase == "setup":
                return 0

        do_agg_prefix = False
        tvmdir = ""
        wanted = self.wanted(meta, variant)
        if self.get("DEPS") == "yes" or (not fct_setup and not fct_wrapup):
            refs: list[state.SourceRef] = []
            tvmdir = self.target_dir(meta, variant)
            shutil.rmtree(f"{tvmdir}/install", ignore_errors=True)
            wanted.build_deps = None
            mods = d.runner().variant_values(
                meta, variant, "modules", [self.get("SCBI_PREFIX"), self.get("SCBI_TARGET"), variant],
                d.plan, self.modules_list)
            from scbi.conflicts import Aggregate

            agg = Aggregate()
            saved_metas = self.agg_metas
            metas = (meta,) + reg.agg_scope.get(meta, ()) if agg_mode not in ("", "no") else ()
            for m in words("\n".join(mods)):
                self.agg_metas = metas
                try:
                    self.handle_module(meta, m, "default", agg_mode)
                finally:
                    self.agg_metas = saved_metas
                info = (d.plan.module_ref(m, meta) + [""] * 4)[:4]
                mname, mvariant, mref = info[0], info[1], info[3]
                self.record_dref(m, mvariant, wanted)
                if mref == "skip":
                    continue
                if fct_agg:
                    idir = self.target_dir(m, mvariant, "install")
                    if agg_mode != "no" and os.path.isdir(idir):
                        if agg_mode == "recursive":
                            self.sync_recursive(meta, variant, m, tvmdir, refs, agg)
                        else:
                            agg.add(mname, self.target_dir(m, mvariant))
                            self.sync_dir(meta, variant, idir, f"{tvmdir}/.")
                    refs += self.states.source_refs(mname, mvariant)
            if self.aggregate_conflicts(meta, agg):
                return 1
            self.states.update_module(meta, lambda s: setattr(s, "refs", refs))
            self.states.update_build(meta, variant, lambda s: setattr(s, "refs", refs))
            do_agg_prefix = True

        is_utd = "no"
        tvdir = self.target_dir(meta, variant)
        os.chdir(f"{bdir}/{meta}")
        wanted.build_id = build_id(self, self.get("SCBI_PREFIX"), self.get("SCBI_TARGET"), formodule, meta, variant)
        built = self.states.build(meta, variant)
        forced = d.is_forced(meta, variant)
        if built.complete and built.build_id == wanted.build_id and not forced:
            is_utd = "yes"
        else:
            #  complete when the wrapup is done: an interrupted or failed
            #  wrapup is run again at the next run
            def start_wrapup(s: state.BuildState) -> None:
                s.steps.clear()
                s.build_id = wanted.build_id

            self.states.update_build(meta, variant, start_wrapup)

        d.log.line_sep()
        self.ilog(meta, "%BMetamodule", f"%t{meta}%c", f"[%g{vdisp}%c]", "wrapup")
        if formodule != "@root" or self.worker:
            self.needed_by(formodule, log)

        if is_utd == "no":
            if forced:
                self.ilog(meta, "trigger: forced")
            elif built.build_deps:
                self.ilog(meta, "trigger: build not up-to-date")
                self.triggered_by(meta, variant, built)
            elif wanted.build_deps:
                self.ilog(meta, "trigger: not yet built")
            if internal_wrapper(fct_wrapup) != 0:
                return 1
            self.states.update_build(meta, variant, lambda s: s.set_complete())

        deps = wanted.build_deps
        if deps is not None and deps != built.build_deps:
            self.states.update_build(meta, variant, lambda s: setattr(s, "build_deps", deps))

        from scbi.binstore import flow as binflow

        if binflow.enabled(d):
            #  the key of the meta-module, for the modules depending on it
            binflow.record_meta(self, meta, variant, tvdir)

        if agg_mode != "no" and do_agg_prefix:
            _ok, idir = self.handle_prefix(meta, variant, ref, log)

        final = self.d.envfile.hook("module_final_step")
        if final is not None:
            mmode = "aggregate" if agg_mode != "no" else "yes"
            self.ilog(meta, "final", "step", "starting")
            self.final_step(final, FinalStep(self, f"{tvmdir}/install", self.get("SCBI_TARGET"), variant, meta,
                                             formodule, meta, self.final_kind(meta, variant, ref, depends_kind),
                                             mmode, is_aggregated, is_utd))
            self.ilog(meta, "final", "step", "completed")

        secs = int(time.monotonic() - start)
        if secs >= 5:
            self.ilog(meta, "timing:", time.strftime("%H:%M:%S", time.gmtime(secs)))
        self.ilog(meta, "End", "metamodule", meta, f"[{vdisp}]", "wrapup")
        d.log.line_sep()
        return 0

    # -------------------------------------------------------- dependencies

    def final_kind(self, module: str, variant: str, ref: str, depends_kind: str) -> str:
        """The depends kind given to the final step: ``depends_kind``, the
        one of the first dependency on the module met, but ``default``
        when the module is also a default dependency (as all-modules)."""
        return "default" if f"{module}+{variant}+{ref}" in self.default_modules else depends_kind

    def get_all_depends(self, module: str, variant: str, hook: str) -> list[str]:
        """Port of ``get-all-depends``."""
        reg = self.d.registry
        result = []
        values = self.d.runner().variant_values(
            module, variant, hook, [self.get("SCBI_PREFIX"), self.get("SCBI_TARGET"), variant],
            self.d.plan, self.modules_list)
        for m in words("\n".join(values)):
            if reg.plugin_file(m) is not None:
                result.append(m)
            else:
                ma = self.d.plan.module_alias.get(m)
                result.append(ma if ma and reg.plugin_file(ma) is not None else m)
        return result

    def handle_all_depends(self, modref: str, module: str, variant: str, is_aggregated: str) -> None:
        """Dependencies of a module (handle-module with --deps)."""
        dry = self.get("DRY_RUN") == "yes"
        #  In a direct aggregate only the modules of the meta-module are
        #  aggregated, not their dependencies (a recursive aggregate
        #  includes them), as the walker does (scbi.walker)
        if is_aggregated == "direct":
            is_aggregated = "no"
        for dmodule in self.get_all_depends(module, variant, "build-depends"):
            if self.handle_depends(modref, dmodule, "build", is_aggregated) != 0:
                raise Exit(1)
        if not dry:
            self.d.log.line_sep()
        for dmodule in self.get_all_depends(module, variant, "depends"):
            if self.handle_depends(modref, dmodule, "default", is_aggregated) != 0:
                raise Exit(1)
        if not dry:
            self.d.log.line_sep()
        if self.get("DO_TEST") != "no":
            for dmodule in self.get_all_depends(module, variant, "tests-depends"):
                if self.handle_depends(modref, dmodule, "tests", is_aggregated) != 0:
                    raise Exit(1)
            if not dry:
                self.d.log.line_sep()

    # ------------------------------------------------------------ host@

    def host_depends(self, module: str, variant: str) -> list[str]:
        """The host@ dependencies of a module in a cross build."""
        hooks = ["build-depends", "depends"] + (["tests-depends"] if self.get("DO_TEST") != "no" else [])
        return [m for hook in hooks for m in self.get_all_depends(module, variant, hook) if self.is_host_dep(m)]

    def check_host_depends(self, module: str, variant: str) -> None:
        """Without --deps: the host@ dependencies must be built for the host."""
        for modref in self.host_depends(module, variant):
            hmodule, hvariant = (self.d.plan.module_ref(modref, module) + ["", ""])[:2]
            hvariant = self.host_variant(modref, hmodule, hvariant)
            if not self.host_state(hmodule, hvariant).complete:
                self.elog(module, f"{modref}: not built for {self.get('SCBI_HOST')},",
                          f"run scbi {strip_host(modref)} or use --deps")
                raise Exit(1)

    def host_handled_file(self) -> str:
        """The modules handled by the runs for the host of the host@
        dependencies of this run (shared by its workers and its runs for
        the host, which have its run id): a run for the host, or a module
        needing it, does not handle them again."""
        return f"{self.get('SCBI_BDIR')}/.host-handled-{steptime.run_id(self.d)}"

    def read_host_handled(self) -> list[str]:
        try:
            with open(self.host_handled_file(), encoding="utf-8") as f:
                return [line.rstrip("\n") for line in f if line.strip()]
        except OSError:
            return []

    def record_host_handled(self, key: str) -> None:
        #  one write of a short line: atomic with several writers
        with open(self.host_handled_file(), "a", encoding="utf-8", newline="\n") as f:
            f.write(key + "\n")

    def is_host_handled(self, modref: str, module: str, variant: str) -> bool:
        """``module`` already handled by a run for the host of this run
        (the one of another host@ dependency, as a dependency of it): no
        run for the host needed."""
        handled = [h for h in self.read_host_handled() if h.startswith(f"{module}+")]
        if not handled:
            return False
        prefix = f"{module}+{self.host_variant(modref, module, variant)}+"
        return any(h.startswith(prefix) for h in handled)

    def handle_host_depends(self, modref: str, module: str, variant: str, wanted: state.Wanted) -> int:
        """A host@ dependency with --deps in a cross build: the module built
        for the host by a driver run without --target (once per run), its
        build id recorded for the dependent. Returns the status."""
        key = f"{module}/{variant}"
        #  a parallel build: built by its own job, before this one
        if key not in self.host_built and not self.worker:
            self.host_built.add(key)
            if self.build_for_host(modref, module, variant) != 0:
                return 1
        built = self.host_state(module, self.host_variant(modref, module, variant))
        if built.complete:
            wanted.build_deps = [*(wanted.build_deps or []), (module, built.build_id)]
        elif self.get("DRY_RUN") != "yes":
            self.elog(module, f"not built for {self.get('SCBI_HOST')}")
            return 1
        return 0

    def build_for_host(self, modref: str, module: str, variant: str) -> int:
        """The build of a host@ dependency for the host, none if a run for
        the host of this run has already handled it. Returns the status."""
        if self.is_host_handled(modref, module, variant):
            return 0
        self.ilog(module, "%BBuilding", f"%t{strip_host(modref)}%c", "for the host", self.get("SCBI_HOST"))
        if self.run_host_build(strip_host(modref)) != 0:
            self.elog(module, "build for the host failed")
            return 1
        return 0

    def host_job(self, modref: str) -> None:
        """A worker of a parallel build given a host@ dependency: its build
        for the host (scbi.parallel, host_job)."""
        module, variant = (self.d.plan.module_ref(modref) + ["", ""])[:2]
        if self.build_for_host(modref, module, variant) != 0:
            raise Exit(1)

    def host_run(self, *args: str) -> tuple[list[str], dict[str, str]]:
        """The command and the environment of a run of the driver for the
        host: the options of this run that select what is built (plug-ins,
        build directory, environment, plan), without the target and the
        ini sections (their modules), then ``args``."""
        import scbi

        d = self.d
        argv = [sys.executable, "-m", "scbi", f"--plugins={self.get('SCBI_PLUGINS')}",
                f"--build-dir={self.get('SCBI_BDIR')}"]
        if d.cmdline.get("ENV_NAME"):
            argv.append(f"--env={d.cmdline['ENV_NAME']}")
        if self.get("SCBI_PLAN"):
            argv.append(f"--plan={self.get('SCBI_PLAN')}")
        env = dict(os.environ)
        pkg = str(Path(scbi.__file__).resolve().parent.parent)
        env["PYTHONPATH"] = pkg + (f"{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else "")
        #  a nested run: no ini modules, no stats
        env["SCBI_NESTED"] = "yes"
        #  started by a worker of a parallel build: a run of its own (its
        #  plan, its dependencies), only the build slots kept
        from scbi import parallel

        for var in (parallel.WORKER_ENV, parallel.STATE_ENV, parallel.NEEDED_BY_ENV, parallel.KIND_ENV,
                    parallel.AGG_METAS_ENV, parallel.META_PHASE_ENV):
            env.pop(var, None)
        return argv + list(args), env

    def host_variant(self, modref: str, module: str, variant: str) -> str:
        """The variant of the build for the host of a host@ dependency: the
        one of the plan of the run for the host, which may differ from the
        one of this plan (a group of the plan for the target discriminants,
        e.g. target-<distribution>, gives the module another variant); asked
        to the driver for the host, ``variant`` (this plan) if it fails."""
        ref = strip_host(modref)
        if ref not in self.host_variants:
            argv, env = self.host_run("show", "--module-ref:variant", ref)
            try:
                out = subprocess.run(argv, capture_output=True, text=True, errors="replace",
                                     cwd=os.getcwd(), env=env)
                lines = [w for w in out.stdout.split() if w]
                self.host_variants[ref] = lines[-1] if out.returncode == 0 and lines else variant
            except OSError:
                self.host_variants[ref] = variant
        return self.host_variants[ref] or variant

    def run_host_build(self, modref: str) -> int:
        """``scbi --deps MODREF`` for the host: the options of this run
        that select what is built (plug-ins, build directory, environment,
        plan, jobs, update...), without the target and the ini sections
        (their modules). Its output is the one of this run."""
        d = self.d
        opts = ["--deps", "--progress:no", f"--jobs={self.get('SCBI_JOBS')}",
                f"--color:{self.get('DO_COLOR') or 'no'}"]
        if self.get("DO_UPDATE") == "yes":
            opts.append("--update")
        if self.get("DO_WARNING_EXTERNAL") == "yes":
            opts.append("--deps:warning")
        if self.get("DRY_RUN") == "yes":
            opts.append("--dry-run")
        args, env = self.host_run(*opts, modref)
        #  its steps are part of this run (scbi.steptime), its handled
        #  modules too (host_handled_file)
        env["SCBI_RUN_ID"] = steptime.run_id(d)
        env[HOST_BUILD_ENV] = "yes"
        sys.stdout.flush()
        if self.worker:
            #  parallel build: one build of a module for the host at a time
            from scbi import parallel

            name = strip_host(modref).split(":", 1)[0].split("/", 1)[0]
            with parallel.file_lock(f"{self.get('SCBI_BDIR')}/.host-{name}.lock"):
                return self._host_build(args, env)
        return self._host_build(args, env)

    def _host_build(self, args: list[str], env: dict[str, str]) -> int:
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                cwd=os.getcwd(), env=env)
        assert proc.stdout is not None
        #  the blank lines at the end (separator) are the ones of this run
        blanks = 0
        for line in proc.stdout:
            if not line.strip():
                blanks += 1
                continue
            sys.stdout.write("\n" * blanks + line)
            blanks = 0
        sys.stdout.flush()
        return proc.wait()

    def record_dref(self, module: str, variant: str, wanted: state.Wanted) -> None:
        """Port of ``record-dref``: the build id of a dependency."""
        bid = self.dep_build_id(module, variant)
        if bid:
            wanted.build_deps = [*(wanted.build_deps or []), (module, bid)]

    def module_name(self, modref: str, formodule: str) -> str:
        """Port of ``get-module-name`` (FORMODULE of the caller)."""
        info = (self.d.plan.module_ref(modref, formodule or "@root") + [""] * 4)[:4]
        name = info[0]
        if info[1] != "default":
            name += f"/{info[1]}"
        if info[3] != "NONE":
            name += f":{info[3]}"
        return name

    def handle_depends(self, formodule: str, modref: str, depends_kind: str, is_aggregated: str) -> int:
        """Port of ``handle-depends``; returns the status."""
        d = self.d
        info = d.plan.module_ref(modref, formodule)
        if len(info) > 4:
            self.elog(info[0], *info[4:])
            raise Exit(1)
        module, variant, kind, ref = (info + [""] * 4)[:4]
        is_module = d.registry.plugin_file(module) is not None

        if ref == "skip":
            what = "%BModule" if is_module else "%BDependency"
            self.ilog(module, what, f"%t{module}%c", "marked to be skipped")
            return 0

        finfo = (d.plan.module_ref(formodule) + [""] * 4)[:4]
        fmodule, fvariant = finfo[0], finfo[1]
        wanted = self.wanted(fmodule, fvariant)

        if self.is_host_dep(modref):
            return self.handle_host_depends(modref, module, variant, wanted)

        if kind == "DEV":
            self.handle_module(formodule, modref, depends_kind, is_aggregated)
            self.record_dref(module, variant, wanted)
            return 0

        self.chdir_root()

        if not is_module:
            from scbi.walker import target_side

            #  an OS package of the target distribution or of the host
            if self.check_pkg(fmodule, fvariant, f"{module}:{ref}", quiet=True,
                              target=target_side(d, depends_kind)) == 0:
                return 0
            mname = fmodule if fvariant == "default" else f"{fmodule}/{fvariant}"
            msg = "warning" if self.get("DO_WARNING_EXTERNAL") == "yes" else "error"
            self.out(f"{msg}: missing dependencies for building {mname}")
            for m in reversed(self.modules_list[:-1]):
                self.out(f"{msg}    required by {self.module_name(m, formodule)}")
            hooks = ["build-depends", "depends"] + (["tests-depends"] if self.get("DO_TEST") != "no" else [])
            from scbi.ospkg import plan_version

            for hook in hooks:
                for dmodule in self.get_all_depends(fmodule, fvariant, hook):
                    #  a host@ module is a plug-in, not an OS package
                    if d.registry.plugin_file(strip_host(dmodule)) is None:
                        #  os@-<name>:[v]: the version of the module in the plan
                        #  shown, not checked (as when building)
                        dep, shown = plan_version(dmodule, finfo[3])
                        self.check_pkg(fmodule, fvariant, dep, shown=shown, target=target_side(d, hook))
            return 0 if self.get("DO_WARNING_EXTERNAL") == "yes" else 1

        self.handle_module(fmodule, modref, depends_kind, is_aggregated)
        self.record_dref(module, variant, wanted)
        return 0

    def sync_dir(self, module: str, variant: str, src: str, dst: str) -> int:
        """``sync-dir SRC DST`` (output to the console)."""
        sys.stdout.flush()
        return generic_steps.Generic(self, "@root", module, variant, "").sync_dir(src, dst)

    def sync_recursive(self, meta: str, variant: str, module: str, tvmdir: str,
                       refs: list[state.SourceRef], agg=None) -> None:
        """``do-sync`` of a recursive aggregate: the installation of
        ``module`` and of its dependencies copied into the meta-module, their
        source references added to ``refs``."""

        def do_sync(argv: list[str]) -> None:
            a = argv + ["", ""]
            smodule, svariant, _kind, sref = (self.d.plan.module_ref(a[1], a[0]) + [""] * 4)[:4]
            if sref == "skip":
                return
            idir = self.target_dir(smodule, svariant, "install")
            if os.path.isdir(idir):
                if agg is not None:
                    agg.add(smodule, self.target_dir(smodule, svariant))
                self.sync_dir(meta, variant, idir, f"{tvmdir}/.")
            refs.extend(self.states.source_refs(smodule, svariant))

        Walker(self).walk("for-all-modules-depends-with-meta", do_sync, module, name="do-sync")

    def check_pkg(self, module: str, variant: str, pkg: str, quiet: bool = False, shown: str = "",
                  target: bool = False) -> int:
        """``check-pkg PKG`` (its messages to the console unless ``quiet``;
        ``shown``: the version in the messages, see ospkg.plan_version;
        ``target``: a package of the target distribution)."""
        from scbi import ospkg

        sys.stdout.flush()
        return ospkg.OsPackages(self.d, target).check_pkg(pkg, (lambda line: None) if quiet else self.out, shown)

    def display_ref(self, module: str, variant: str, ref: str) -> str:
        """Port of ``get-module-display-ref``."""
        vcs, _ = vcs_data(self, module, variant)
        vcs_name = vcs[3] if len(vcs) > 3 else ""
        if variant == "native":
            return ref.replace("NONE", "os", 1)
        if not vcs_name:
            return ref.replace("NONE", "n/a", 1)
        if ref == "dev":
            return ref
        default = {"git": "master", "hg": "default", "mercurial": "default",
                   "svn": "trunk", "subversion": "trunk"}.get(vcs_name)
        return ref.replace("NONE", default, 1) if default else ref

    def binary_store_lookup(self, module: str, variant: str) -> bool:
        """A build to look up in the binary stores: a full build (not
        forced, not partial steps), without testsuite (it needs the build
        tree)."""
        return (self.get("SCBI_CHECK_BUILD_CACHE") == "yes" and not self.d.is_forced(module, variant)
                and self.get("DO_TEST") == "no" and self.binary_store_upload())

    def binary_store_upload(self) -> bool:
        """A build to write to the binary stores: all the steps run."""
        return all(self.get(v) == "yes" for v in ("DO_SETUP", "DO_CONFIG", "DO_BUILD", "DO_INSTALL"))

    def needed_by(self, module: str, log: str) -> None:
        """The modules being built which need this one, the closest
        first; in a worker of a parallel build, after the ones of the main
        process (scbi.parallel, NEEDED_BY_ENV)."""
        chain = self.modules_list[:-1]
        if self.worker:
            from scbi import parallel

            chain = self.d.environ.get(parallel.NEEDED_BY_ENV, "").split() + chain
        if chain:
            self.ilog(module, "needed by:")
            for m in reversed(chain):
                self.ilog(module, f"  ↳ {m}")

    def module_subshell(self, formodule, modref, depends_kind, is_aggregated,
                        module, variant, kind, ref, log, tvdir) -> tuple[int, str]:
        d = self.d
        bdir = self.get("SCBI_BDIR")
        keep = d.is_kept(module, variant)
        if keep:
            steps = self.get("STEPS")
            for s in ("setup", "config", "build", "install", "wrapup"):
                steps = steps.replace(s, "", 1)
            d.set("STEPS", steps)
            for v in ("DO_SETUP", "DO_CONFIG", "DO_BUILD", "DO_INSTALL", "DO_WRAPUP"):
                d.set(v, "no")

        self.ilog(module, "steps:", *words(self.get("STEPS")))

        if keep:
            self.ilog(module, "no update, keep current build")
        else:
            os.chdir(f"{bdir}/{module}")
            lnk = self.get("SCBI_LNK")
            for p in ("src", f"src{lnk}", f"vcs{lnk}"):
                _rm(p)
            rc = sources.handle_sources(self, formodule, modref)
            if rc != 0:
                return 1, "no"

        self.modules_dir = {}
        is_uptodate, msg = "no", ""
        status = self.is_module_up_to_date(modref, formodule, module, variant, ref)
        d.set("SCBI_CHECK_BUILD_CACHE", "no")
        if keep:
            is_uptodate, msg = "yes", "no build needed: keep module"
        elif self.get("DO_TEST") == "yes-only":
            is_uptodate, msg = "yes", ""
        elif status == V_MATCHING:
            is_uptodate, msg = "yes", "no build needed: versions matching"
        elif status == V_NATIVE:
            pass
        elif status == V_NATIVE_MATCHING:
            is_uptodate = "yes"
        elif status in UPTODATE_MESSAGES:
            msg, check = UPTODATE_MESSAGES[status]
            if check:
                d.set("SCBI_CHECK_BUILD_CACHE", "yes")
        else:
            msg = f"unknown status {status}"

        restart = ""
        if is_uptodate == "no":
            restart, why = self.restart_step(module, variant, tvdir)
            if restart:
                msg = why
                d.set("SCBI_CHECK_BUILD_CACHE", "no")
                steps = words(self.get("STEPS"))
                #  the testsuite is run before the wrapup
                first = "tests" if restart == "wrapup" and "tests" in steps else restart
                d.set("STEPS", " ".join(steps[steps.index(first):]) if first in steps else "")

        d.set("SCBI_IS_FROM_CACHE", "no")
        #  set for a build installed from a binary store (one module)
        d.registry.functions.pop(f"{module}-cached", None)

        fd, name = tempfile.mkstemp(dir="/dev/shm" if os.path.isdir("/dev/shm") else None)
        os.close(fd)
        envtmp = Path(name)
        if is_uptodate == "no" or self.get("DO_TEST") != "no":
            d.set("SCBI_ENV_MODULE", str(envtmp))
            #  an exit (e.g. recursive dependencies) ends the module sub-shell
            env_rc = self.module_environment(module, variant, [
                ("handle-build-depends-env", formodule, modref),
                ("handle-env", formodule, modref),
                ("module-env", formodule, modref, "build-env", "record")])
            d.sv.values.pop("SCBI_ENV_MODULE", None)
            if env_rc != 0:
                envtmp.unlink(missing_ok=True)
                return env_rc, is_uptodate

        #  the binary store (scbi.binstore): the build looked up, or the key
        #  of a module up to date recorded for the modules depending on it
        from scbi.binstore import flow as binflow

        session = None
        if (binflow.enabled(d) and not keep and variant != "native" and kind != "DEV"
                and module not in binflow.tree_users(d)):
            session = binflow.Session(self, formodule, modref, module, variant, ref, tvdir)
            if is_uptodate == "no":
                if session.compute() and self.binary_store_lookup(module, variant) and session.lookup():
                    msg = f"trigger: from binary store {session.store_name}"
                    d.registry.functions[f"{module}-cached"] = Commands("true")
            elif (built := self.states.build(module, variant)).complete and not built.binary_key:
                if self.module_environment(module, variant, [
                        ("handle-build-depends-env", formodule, modref),
                        ("handle-env", formodule, modref),
                        ("module-env", formodule, modref, "build-env")]) == 0 and session.compute():
                    session.record()
                session = None

        #  the build link points to the variant
        os.chdir(f"{bdir}/{module}") if os.path.isdir(f"{bdir}/{module}") else None
        lnk = self.get("SCBI_LNK")
        if os.path.isdir("build") and not sandbox.is_link("build"):
            shutil.rmtree("build")
        elif sandbox.is_link("build"):
            sandbox.remove_link("build")
        elif os.path.isfile(f"build{lnk}") and lnk:
            os.unlink(f"build{lnk}")
        sandbox.make_link(os.path.relpath(os.path.realpath(tvdir), os.getcwd()), "build")

        if is_uptodate == "yes":
            if msg:
                self.ilog(module, *msg.split(" "))
            d.set("STEPS", "tests" if self.get("DO_TEST") != "no" else "")
        else:
            #  The sandbox is about to change: the steps of the previous
            #  build are no more done, each one is recorded when it ends. An
            #  interrupted or failed build is then redone at the next run,
            #  even with the same build id: all of it, or from the install
            #  or the wrapup when they are the only ones to redo.
            built = self.states.build(module, variant)
            self.start_build(module, variant, restart)
            if msg:
                self.ilog(module, *msg.split(" "))
            if status == B_NOT_UPTODATE and not restart:
                self.triggered_by(module, variant, built)
            self.record_build_plan(module, variant)
            self.record_module_env(module, variant)
            self.write_env_cmd(module, variant, envtmp)
            if (self.get("DO_INSTALL") != "no" and restart != "wrapup"
                    and self.get("SCBI_IS_FROM_CACHE") == "no"):
                shutil.rmtree(f"{tvdir}/install", ignore_errors=True)
                target = self.get("SCBI_TARGET")
                self.states.update_module(module, lambda s: s.installs.pop(target, None))
            if (self.get("SAFE_MODE") == "yes" and self.get("SCBI_ISOOT") == "true"
                    and self.get("DO_BUILD") == "yes" and not restart):
                _rm(f"{tvdir}/build{lnk}")
            if not restart:
                self.fresh_build_dir(module, variant, ref, tvdir)
        envtmp.unlink(missing_ok=True)

        if session is not None and session.hit is not None:
            if session.install():
                d.set("SCBI_IS_FROM_CACHE", "yes")
            else:
                d.registry.functions.pop(f"{module}-cached", None)
                session.hit = None

        def generic(step: str) -> int:
            if step not in generic_steps.STEPS:
                return 0
            sys.stdout.flush()
            #  appended to the report log of the module (never truncated)
            return generic_steps.Generic(self, formodule, module, variant, tvdir).step(
                step, self.get("log"), append=True)

        def wrapper(step: str) -> int:
            #  module-variant-wrapper does nothing without a hook or for a
            #  nop hook ({ true }): no shell needed then
            fct = get_hook(d.registry, module, variant, step, d.runner().cross)
            if not fct or step_wrapper.is_nop(d.registry.functions.get(fct)):
                return 0
            #  --build-target=<target>: the build-<target> hook
            tfct, hook = step_wrapper.build_target_hook(d, module, variant, fct)
            if hook and not tfct:
                self.elog(module, "build", "failed:", "no", hook, "hook")
                return 1
            fct = tfct or fct
            return step_wrapper.StepWrapper(self, module, variant).internal(f"{tvdir}/install", fct)

        def end_step(step: str, res: int) -> None:
            """The status of the step recorded (not the testsuite: it does
            not change what is built)."""
            if step not in state.STEPS or is_uptodate == "yes":
                return
            clean = not os.path.isdir(f"{tvdir}/install") or not os.listdir(f"{tvdir}/install")

            def change(s: state.BuildState) -> None:
                s.end_step(step, res == 0)
                if step == "build":
                    s.resumable = clean

            self.states.update_build(module, variant, change)

        def run_step(step: str) -> int:
            """The pre-, hook and post- parts of a step: its status."""
            if step == "tests" and self.module_environment(module, variant, [
                    ("handle-tests-depends-env", formodule, modref),
                    ("module-env", formodule, modref, "tests-env"),
                    ("module-env", formodule, modref, "env")], hook="tests") != 0:
                return 1
            res = generic(f"pre-{step}")
            if res != 0:
                self.elog(module, "generic", "module", f"pre-{step}", "failed", "with", "error", str(res))
                return res
            if wrapper(f"pre-{step}") != 0 or wrapper(step) != 0:
                return 1
            res = generic(step)
            if res != 0:
                self.elog(module, "generic", "module", step, "failed", "with", "error", str(res))
                return res
            if wrapper(f"post-{step}") != 0:
                return 1
            res = generic(f"post-{step}")
            if res != 0:
                self.elog(module, "generic", "module", f"post-{step}", "failed", "with", "error", str(res))
            return res

        from scbi import depcheck, isolate, parallel

        check_modes = depcheck.modes(d)
        check_deps = bool(check_modes) and is_uptodate == "no" and self.get("DO_BUILD") != "no" and not keep
        trace = False
        if check_deps and "trace" in check_modes:
            #  the files of the previous trace removed
            trace = depcheck.start_trace(self, tvdir)
            depcheck.stop_trace()
            if not trace:
                self.ilog(module, *words("warning: strace not found, --check-deps:trace without trace"))
        iso = None
        iso_opts = isolate.options(self, module, variant, tvdir) if check_deps else isolate.Options()
        if check_deps and "isolate" in check_modes:
            if kind == "DEV":
                self.ilog(module, *words("note: a developer checkout, built without isolation"))
            else:
                iso = isolate.setup(self, formodule, modref, module, variant, tvdir, iso_opts)

        try:
            progress = getattr(d, "progress", None)
            for step in words(self.get("STEPS")):
                if progress is not None and not self.worker:
                    progress.step(step)
                with parallel.heavy_step(d, step):
                    begin = steptime.start()
                    if trace and step in depcheck.TRACED_STEPS:
                        depcheck.start_trace(self, tvdir, keep=True, step=step)
                    if iso is not None and step in depcheck.TRACED_STEPS:
                        #  the network cut but for the tests
                        iso.start(network=iso_opts.network or step == "tests")
                    try:
                        res = run_step(step)
                    finally:
                        depcheck.stop_trace()
                    steptime.record(d, module, variant, step, begin, res)
                    end_step(step, res)
                if res != 0:
                    if iso is not None and trace:
                        depcheck.check(self, formodule, modref, module, variant, tvdir, failed=True,
                                       network=iso_opts.network)
                    elif iso is not None:
                        self.ilog(module, *words("note: built isolated (--check-deps:isolate): the files of the"
                                                 " modules which are not dependencies are hidden, the network"
                                                 " is cut; --check-deps:trace with it reports what is looked"
                                                 " for"))
                    return res, is_uptodate
        finally:
            if iso is not None:
                iso.cleanup()

        if check_deps and depcheck.check(self, formodule, modref, module, variant, tvdir,
                                         network=iso_opts.network) != 0:
            return 1, is_uptodate

        if session is not None:
            if session.hit is None and self.binary_store_upload():
                session.upload()
            elif session.hit is None:
                session.record()
            session.cleanup()
            d.registry.functions.pop(f"{module}-cached", None)
        elif (variant == "native" and not keep and kind != "DEV" and binflow.enabled(d)
                and module not in binflow.tree_users(d)):
            #  nothing built: the key of the OS packages, for the modules
            #  depending on it
            binflow.record_native(self, formodule, modref, module, variant, tvdir)

        final = self.d.envfile.hook("module_final_step")
        if final is not None:
            self.ilog(module, "final", "step", "starting")
            self.final_step(final, FinalStep(self, f"{tvdir}/install", self.get("SCBI_TARGET"), variant, module,
                                             formodule, modref, self.final_kind(module, variant, ref, depends_kind),
                                             "no", is_aggregated, is_uptodate))
            self.ilog(module, "final", "step", "completed")
        return 0, is_uptodate


def _rm(path: str) -> None:
    if sandbox.is_link(path):
        #  a symbolic link or (Windows) a junction: not its target
        sandbox.remove_link(path)
    elif os.path.isfile(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
