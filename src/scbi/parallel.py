"""--parallel: the modules of a build handled by several driver processes.

The main process computes the graph of the modules of the build (the
walk of handle_module / handle_depends: dependencies, build dependencies,
tests dependencies with --tests, modules of the meta-modules) and starts
a worker for each module whose dependencies are done, up to K at a time.

A worker is a run of the driver (``python -m scbi``) with the options of
the main run and the module as its only module, in the worker mode
(SCBI_PARALLEL_WORKER):

- it uses the build plan of the main process (SCBI_PLAN_STATE), not
  recomputed;
- it only builds its module: the dependencies and the modules of a
  meta-module are done, it only records their build ids
  (build-deps-<variant>, as a sequential build does);
- a meta-module is two jobs: its setup (SCBI_META_PHASE=setup), before
  its modules (and their dependencies), and its wrapup, after them, so
  that its setup is done and displayed before its modules, as in a
  sequential build;
- its build and tests steps wait for a build slot (SCBI_BUILD_SLOTS, 1 by
  default: one heavy step at a time); two testsuites never run at the
  same time; the global installs are serialized;
- a host@ dependency of a cross build is a job of its own: the run of the
  driver for the host building it (with its dependencies) once, before
  the modules needing it; the builds for the host are serialized; the
  modules of the run are printed as blocks of their own;
- its output goes to the main process, which prints it as one block when
  the module ends. Lines starting with STATUS_MARK give the step in
  progress (shown in the status bar, not printed). One module at a time is
  live: its output so far is printed, then its lines as they come; when it
  ends, the next one is the oldest module holding a build slot, otherwise
  the oldest module running not waiting for one. When the live module
  waits for a build slot, the module holding it goes live in its place:
  its output ends with "... to be continued", the rest comes later, after
  its first line repeated (continued). The blocks of the modules ending meanwhile are printed
  after the live one, so nothing is interleaved.

Two modules sharing their directory in the sandbox (two variants) or
their VCS checkout are never handled at the same time. On a failure no
new module is started, the running ones finish, the run fails.

Not handled in parallel (the build is sequential, with a message): a
meta-module with a plan hook, a build without --deps,
--dry-run, a global install directory not writable (sudo), a platform
without FIFO (other than Windows).

The build slots, the locks and the reading of the outputs of the workers
are POSIX (FIFO, flock, selectors) and, with a Windows Python, made with
the Win32 API (scbi.winpar): chosen once, at import.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import selectors
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from scbi.errors import Exit
from scbi.log import StatusBar
from scbi.plugin.resolve import get_hook
from scbi.textio import write_text

try:
    import fcntl
except ImportError:  # pragma: no cover - not on Windows
    fcntl = None  # type: ignore[assignment]

WINDOWS = sys.platform == "win32"

WORKER_ENV = "SCBI_PARALLEL_WORKER"
STATE_ENV = "SCBI_PLAN_STATE"
SLOTS_ENV = "SCBI_BUILD_SLOTS_FIFO"
#  the modules needing the module of a worker, as a sequential build
#  displays them (needed by:)
NEEDED_BY_ENV = "SCBI_NEEDED_BY"
#  the depends kind and the aggregate mode of the module of a worker, as a
#  sequential build gives them (the final step)
KIND_ENV = "SCBI_DEPENDS_KIND"
#  the meta-modules aggregating the module of a worker, the innermost
#  first (Registry.agg_scope)
AGG_METAS_ENV = "SCBI_AGGREGATED_IN"
#  the phase of the meta-module of a worker: setup (its setup only, before
#  its modules) or empty (its wrapup, after its modules)
META_PHASE_ENV = "SCBI_META_PHASE"


def worker_kind(driver) -> tuple[str, str]:
    """(depends kind, is aggregated) of the module of a worker."""
    value = driver.environ.get(KIND_ENV, "") if is_worker(driver) else ""
    kind, _, agg = value.partition(" ")
    return kind or "default", agg or "no"


def worker_agg_metas(driver) -> tuple[str, ...]:
    """The meta-modules aggregating the module of a worker, the innermost
    first."""
    if not is_worker(driver):
        return ()
    return tuple(driver.environ.get(AGG_METAS_ENV, "").split())


def worker_meta_phase(driver) -> str:
    """The phase of the meta-module of a worker: setup or empty."""
    return driver.environ.get(META_PHASE_ENV, "") if is_worker(driver) else ""


#  a status line of a worker (not part of its output)
STATUS_MARK = "\x1escbi-status "

DEFAULT_MODULES = 2
#  the steps waiting for a build slot
HEAVY_STEPS = ("build", "tests")

#  options of the main run not given to the workers (handled by the main
#  process, or meaningless for one module)
_DROPPED = ("--parallel", "--clear-cache", "--dry-run", "--standalone", "--stat", "--progress")
#  options followed by their value as a separate argument
_WITH_VALUE = ("-e", "-t", "-j", "--jobs", "--prefix", "--env", "--build-target", "--list-plan")


class Unsupported(Exception):
    """The build cannot be done in parallel (the reason)."""


# ------------------------------------------------------------ the worker


def is_worker(driver) -> bool:
    return driver.environ.get(WORKER_ENV) == "yes"


def in_build(driver) -> bool:
    """A run of a parallel build: a worker, or the run for the host of a
    host@ dependency started by one (it takes the build slots and the
    install lock too)."""
    return is_worker(driver) or bool(driver.environ.get(SLOTS_ENV))


def status(text: str) -> None:
    """A status line of a worker for the main process."""
    sys.stdout.write(f"{STATUS_MARK}{text}\n")
    sys.stdout.flush()


@contextlib.contextmanager
def _flock(path: str):
    """An exclusive lock on ``path`` (nothing without fcntl)."""
    if fcntl is None:
        yield
        return
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _fifo_acquire(path: str) -> tuple[int, bytes]:
    """A token of the FIFO ``path``, waiting for it: (fd, token) to give
    to release."""
    fd = os.open(path, os.O_RDWR)
    try:
        return fd, os.read(fd, 1)
    except BaseException:
        os.close(fd)
        raise


def _fifo_release(handle: tuple[int, bytes]) -> None:
    fd, token = handle
    try:
        os.write(fd, token or b"+")
    finally:
        os.close(fd)


class _FifoSlots:
    """The build slots of the main process: a FIFO of ``n`` tokens in
    ``tmp``; ``value`` names it for the workers (acquire)."""

    def __init__(self, tmp: str, n: int):
        self.value = os.path.join(tmp, "slots")
        os.mkfifo(self.value)
        #  kept open by the main process: the tokens stay in the FIFO
        self.fd = os.open(self.value, os.O_RDWR | os.O_NONBLOCK)
        os.write(self.fd, b"+" * n)

    def give_back(self) -> None:
        """The token of a worker ended holding it (killed)."""
        os.write(self.fd, b"+")

    def close(self) -> None:
        try:
            os.close(self.fd)
        finally:
            os.unlink(self.value)


class _SelectorReader:
    """The output of the workers: their pipes, not blocking, selected;
    poll gives the chunks read (empty at the end)."""

    def __init__(self):
        self.sel = selectors.DefaultSelector()

    def register(self, w) -> None:
        os.set_blocking(w.proc.stdout.fileno(), False)
        self.sel.register(w.proc.stdout, selectors.EVENT_READ, w)

    def unregister(self, w) -> None:
        self.sel.unregister(w.proc.stdout)

    def poll(self, timeout: float) -> list:
        out = []
        for key, _ in self.sel.select(timeout=timeout):
            w = key.data
            try:
                out.append((w, os.read(w.proc.stdout.fileno(), 65536)))
            except BlockingIOError:
                pass
        return out


def _kill(proc: subprocess.Popen) -> None:
    proc.kill()


if WINDOWS:  # pragma: no cover - Windows
    from scbi import winpar

    file_lock = winpar.file_lock
    Slots: type = winpar.SemSlots
    Reader: type = winpar.ThreadReader
    slot_acquire = winpar.acquire
    slot_release = winpar.release
    kill = winpar.kill
else:
    file_lock = _flock
    Slots = _FifoSlots
    Reader = _SelectorReader
    slot_acquire = _fifo_acquire
    slot_release = _fifo_release
    kill = _kill


@contextlib.contextmanager
def heavy_step(driver, step: str):
    """In a worker, a build or tests step holds a build slot (and the tests
    lock); nothing otherwise."""
    slots = driver.environ.get(SLOTS_ENV, "")
    if not in_build(driver):
        yield
        return
    if step not in HEAVY_STEPS or not slots:
        status(step)
        yield
        return
    status(f"{step} (waiting)")
    with contextlib.ExitStack() as stack:
        if step == "tests":
            stack.enter_context(file_lock(os.path.join(driver.get("SCBI_BDIR"), ".tests.lock")))
        handle = slot_acquire(slots)
        status("@slot+")
        status(step)
        try:
            yield
        finally:
            slot_release(handle)
            status("@slot-")


def load_state(driver, path: str) -> None:
    """The build plan of the main process."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    driver.plan.modver.clear()
    driver.plan.modver.update(data["modver"])
    driver.plan.plan_hist.update(data.get("hist", {}))
    driver.plan.module_alias.update(data.get("alias", {}))
    driver.plan.module_replace.update(data.get("replace", {}))
    driver.plan.replace_off = bool(data.get("replace_off"))


# -------------------------------------------------------------- the graph


@dataclass
class Job:
    key: str
    module: str
    variant: str
    #  the module reference given to the worker
    modref: str
    order: int = 0
    #  the modules being handled when the walk reached it, the root first
    #  (Builder.modules_list in a sequential build)
    needed_by: list[str] = field(default_factory=list)
    #  as in a sequential build (the final step of the module)
    depends_kind: str = "default"
    is_aggregated: str = "no"
    #  the meta-modules aggregating it, the innermost first
    agg_metas: tuple[str, ...] = ()
    deps: set[str] = field(default_factory=set)
    resources: set[str] = field(default_factory=set)
    state: str = "waiting"  # waiting, running, done, failed, cancelled
    #  setup: the setup of a meta-module (before its modules, not counted
    #  as a module)
    phase: str = ""
    #  a host@ dependency: its build for the host (a run of the driver for
    #  the host, with its dependencies), not counted as a module
    host: bool = False


def modules_of(jobs: list[Job]) -> list[Job]:
    """The jobs building a module (not the setup of a meta-module, not the
    build for the host of a host@ dependency)."""
    return [j for j in jobs if j.phase != "setup" and not j.host]


def _repo(builder, module: str, variant: str) -> str:
    from scbi.sources.data import vcs_data

    data, rc = vcs_data(builder, module, variant)
    if rc != 0 or len(data) < 5 or data[3].upper() == "NONE":
        return ""
    url = data[4].rstrip("/")
    name = url.rsplit("/", 1)[-1]
    return name.removesuffix(".git")


def build_graph(driver, builder) -> list[Job]:
    """The modules of the build in the order of a sequential build (the
    dependencies first)."""
    from scbi.modref import strip_host
    from scbi.tools.planwalk import format_ref

    plan, reg = driver.plan, driver.registry
    prefix, target = driver.get("SCBI_PREFIX"), driver.get("SCBI_TARGET")
    jobs: dict[str, Job] = {}
    active: set[str] = set()
    order: list[str] = []
    #  the modules being visited (Builder.modules_list)
    stack: list[str] = []
    #  the setup jobs of the meta-modules being visited, the innermost
    #  last: the jobs of their modules come after them
    setups: list[str] = []

    def host_closure(module: str, variant: str) -> list[tuple[str, str]]:
        """The modules a run for the host of ``module`` builds: the module,
        its dependencies and the modules of the meta-modules, all of them
        (a host@ one is the module itself for the host). Walked with the
        plug-ins and the plan of this run: the hooks for the target (the
        cross qualifiers) may give a few more or other modules than the
        ones of the host, as close as can be without the plan for the
        host."""
        seen: dict[str, str] = {}
        todo = [(module, variant)]
        hooks = ["build-depends", "depends", "modules"] + (["tests-depends"] if driver.get("DO_TEST") != "no" else [])
        while todo:
            m, v = todo.pop()
            if m in seen or reg.plugin_file(m) is None:
                continue
            seen[m] = v
            builder.load_module(m, v)
            for hook in hooks:
                for dep in builder.get_all_depends(m, v, hook):
                    info = plan.module_ref(strip_host(dep), m)
                    if len(info) >= 2 and info[0] not in seen:
                        todo.append((info[0], info[1]))
        return list(seen.items())

    def host_job(modref: str, module: str, variant: str) -> str:
        """A host@ dependency in a cross build: one job builds the module
        for the host (with its dependencies), before all the modules
        needing it, which then only use it (their workers do not build it:
        a build for the host while another module uses it would change its
        installation under it). The builds for the host are done one at a
        time (they may share dependencies), never with a build for the
        target of a module the run builds: they share the directory of the
        module (its build id, its sources) and its checkout."""
        key = f"host@{module}"
        if key not in jobs:
            resources = {"host"}
            for m, v in host_closure(module, variant):
                resources.add(f"module:{m}")
                repo = _repo(builder, m, v)
                if repo:
                    resources.add(f"repo:{repo}")
            job = Job(key, module, variant, modref, needed_by=list(stack), host=True,
                      resources=resources)
            jobs[key] = job
            job.order = len(order)
            order.append(key)
        return key

    def visit(formodule: str, modref: str, kind_of_dep: str = "default", is_aggregated: str = "no",
              metas: tuple[str, ...] = ()) -> str | None:
        """``kind_of_dep``, ``is_aggregated``: as given to handle_module by a
        sequential build (the depends kind, the aggregate mode of the
        meta-module aggregating it), for the worker (final step);
        ``metas``: the meta-modules aggregating it (Builder.agg_metas)."""
        info = plan.module_ref(modref, formodule)
        if len(info) > 4:
            raise Unsupported(f"{info[0]}: {' '.join(info[4:])}")
        module, variant, kind, ref = (info + [""] * 4)[:4]
        if ref == "skip" or reg.plugin_file(module) is None:
            return None
        if builder.is_host_dep(modref):
            return host_job(modref, module, variant)
        key = f"{module}+{variant}+{ref}"
        if key in jobs:
            if kind_of_dep == "default":
                #  reached as a build or tests dependency first: a default
                #  dependency wins (scbi.walker, default_modules)
                for k in (key, f"{key}@setup"):
                    if k in jobs:
                        jobs[k].depends_kind = kind_of_dep
            return key
        if key in active:
            raise Unsupported(f"{module}: recursive dependencies")
        builder.load_module(module, variant)
        parent = "@root" if formodule == "@root" else formodule.split(":", 1)[0].split("/", 1)[0]
        if parent != "@root" and builder.is_hook_true(module, variant, "only-explicit-build", "FALSE"):
            return None
        active.add(key)
        if is_aggregated in ("", "no"):
            metas = ()
        reg.agg_scope[module] = metas
        fkey = f"{parent}={module}"
        #  the reference of the build plan for the parent, or the one of the
        #  dependency itself (its variant, its version) when the plan has
        #  none for the module: a worker given the name only would resolve
        #  another one
        if plan.modver.get(fkey) or not plan.modver.get(module):
            wref = format_ref(module, variant, kind, ref.removeprefix("keep:"))
        else:
            wref = module
        job = Job(key, module, variant, wref, needed_by=list(stack), depends_kind=kind_of_dep,
                  is_aggregated=is_aggregated, agg_metas=metas)
        stack.append(module if variant == "default" else f"{module}/{variant}")
        job.resources.add(f"module:{module}")
        repo = _repo(builder, module, variant)
        if repo:
            job.resources.add(f"repo:{repo}")
        deps: set[str] = set()
        cross = driver.runner().cross
        if reg.loaded.get(f"{module}.{variant}") == "meta":
            if get_hook(reg, module, variant, "plan", cross):
                #  its modules are resolved with another build plan
                raise Unsupported(f"meta-module {module} (plan hook)")
            #  an aggregate: built after its modules (its wrapup copies their
            #  installations), as the other meta-modules (handle_meta_module)
            agg_mode = "no"
            if get_hook(reg, module, variant, "aggregate", cross):
                agg_mode = driver.runner().hook_value(
                    module, variant, "aggregate", [prefix, driver.get("TARGET"), variant], plan,
                    builder.modules_list) or ""
            for dmodule in builder.get_all_depends(module, variant, "build-depends"):
                deps.add(visit(module, dmodule, "build", "no") or "")
            #  its setup: before its modules, as in a sequential build
            skey = f"{key}@setup"
            setup = Job(skey, module, variant, wref, needed_by=list(stack[:-1]), depends_kind=kind_of_dep,
                        is_aggregated=is_aggregated, agg_metas=metas, phase="setup",
                        resources={f"module:{module}"})
            setup.deps = (deps | ({setups[-1]} if setups else set())) - {""}
            jobs[skey] = setup
            setup.order = len(order)
            order.append(skey)
            deps.add(skey)
            mods = driver.runner().variant_values(module, variant, "modules", [prefix, target, variant],
                                                  plan, builder.modules_list)
            from scbi.bashcompat import words

            sub = (module,) + metas if agg_mode not in ("", "no") else ()
            setups.append(skey)
            try:
                for m in words("\n".join(mods)):
                    deps.add(visit(module, m, "default", agg_mode, sub) or "")
            finally:
                setups.pop()
        else:
            #  handle_all_depends: in a direct aggregate, the dependencies of
            #  its modules are not aggregated
            dep_agg = "no" if is_aggregated == "direct" else is_aggregated
            hooks = [("build-depends", "build"), ("depends", "default")]
            if driver.get("DO_TEST") != "no":
                hooks.append(("tests-depends", "tests"))
            for hook, dkind in hooks:
                for dmodule in builder.get_all_depends(module, variant, hook):
                    deps.add(visit(modref, dmodule, dkind, dep_agg, metas) or "")
        stack.pop()
        if setups:
            #  a job of the modules of a meta-module: after its setup
            deps.add(setups[-1])
        deps.discard("")
        deps.discard(key)
        job.deps = deps
        active.discard(key)
        jobs[key] = job
        job.order = len(order)
        order.append(key)
        return key

    for m in driver.modules:
        visit("@root", m)
    return [jobs[k] for k in order]


# ----------------------------------------------------------- the workers


def worker_args(driver, modref: str) -> list[str]:
    """The options of the main run, without its modules, for a worker."""
    args: list[str] = []
    raw = list(getattr(driver, "raw_args", []))
    i = 0
    while i < len(raw):
        a = raw[i]
        if a == "--":
            break
        if a in _WITH_VALUE:
            args += raw[i:i + 2]
            i += 2
            continue
        if a.startswith("-"):
            if a.startswith(_DROPPED):
                pass
            elif a == "--update:prefetch":
                args.append("--update")
            else:
                args.append(a)
        i += 1
    return [*args, "--progress:no", modref]


@dataclass
class Worker:
    job: Job
    proc: subprocess.Popen
    output: list[str] = field(default_factory=list)
    partial: bytes = b""
    step: str = "starting"
    slot: bool = False
    start: float = 0.0
    #  waiting for a build slot since
    waiting: float = 0.0
    #  empty lines of a live worker not printed yet (none at the end of its
    #  block)
    blanks: int = 0
    #  its first line printed (Building ...), and its output printed in
    #  part, live, before another module went live: the rest comes after
    #  this line repeated
    header: str = ""
    paused: bool = False


class Scheduler:
    def __init__(self, driver, jobs: list[Job], width: int, slots: int):
        self.d = driver
        self.jobs = {j.key: j for j in jobs}
        self.order = jobs
        self.width = max(width, 1)
        self.slots = max(slots, 1)
        self.running: dict[int, Worker] = {}
        #  the worker whose output is printed as it comes, the blocks of
        #  the modules ended meanwhile
        self.live: Worker | None = None
        self.deferred: list[list[str]] = []
        self.failed = False
        self.reader = Reader()
        self.tmp = tempfile.mkdtemp(prefix="scbi-parallel-", dir=self._tmpdir())
        #  the build slots (prepare)
        self.slot_pool = None
        self.state = os.path.join(self.tmp, "plan.json")
        #  what the build did: the time with n modules running, with a free
        #  place but no module ready (dependencies), waiting for a slot
        self.t0 = self.last = time.monotonic()
        self.running_time: dict[int, float] = {}
        self.cur_running = 0
        self.cur_blocked = False
        self.blocked_time = 0.0
        self.slot_wait = 0.0
        self.timeline = None

    def _tmpdir(self) -> str:
        bdir = self.d.get("SCBI_BDIR")
        path = os.path.join(bdir, ".cache")
        os.makedirs(path, exist_ok=True)
        return path

    # ------------------------------------------------------------ setup

    def prepare(self) -> None:
        d = self.d
        #  displayed with / (as the report logs), also on Windows
        path = "/".join(p for p in (d.get("SCBI_LOGS"), d.get("TODAY"), f"{d.get('SCBI_TARGET')}-parallel.log")
                        if p)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            self.timeline = open(path, "w", encoding="utf-8", newline="\n")  # noqa: SIM115
            self.timeline_path = path
            self.timeline.write(f"# run {d.get('SCBI_RUN_ID')}: {len(modules_of(self.order))} module(s),"
                                f" {self.width} at a time,"
                                f" {self.slots} build slot(s)\n")
        except OSError:
            self.timeline = None
        plan = self.d.plan
        write_text(Path(self.state), json.dumps({"modver": plan.modver, "hist": plan.plan_hist,
                                                "alias": plan.module_alias,
                                                "replace": plan.module_replace,
                                                "replace_off": plan.replace_off}))
        self.slot_pool = Slots(self.tmp, self.slots)

    def event(self, w: Worker | None, text: str) -> None:
        """A line of the timeline: the time since the start, the module."""
        if self.timeline is not None:
            name = "" if w is None else (w.job.module if w.job.variant == "default"
                                         else f"{w.job.module}/{w.job.variant}")
            self.timeline.write(f"{time.monotonic() - self.t0:9.1f}  {name:<30} {text}\n")
            self.timeline.flush()

    def tick(self) -> None:
        """The time since the last change, accounted to the state the build
        was in; then the new state."""
        now = time.monotonic()
        dt = now - self.last
        self.last = now
        self.running_time[self.cur_running] = self.running_time.get(self.cur_running, 0.0) + dt
        if self.cur_blocked:
            self.blocked_time += dt
        self.cur_running = len(self.running)
        self.cur_blocked = (not self.failed and len(self.running) < self.width
                            and any(j.state == "waiting" for j in self.order))

    def summary(self) -> list[str]:
        """What the parallel build did, for the user."""
        return summary_lines(time.monotonic() - self.t0, len(modules_of(self.order)), self.width, self.running_time,
                             self.blocked_time, self.slot_wait, self.slots, self.timeline_path
                             if self.timeline is not None else None, self.d.get("HOME"))

    def cleanup(self) -> None:
        #  interrupted: the blocks not printed yet
        for block in self.deferred:
            self.print_block(block)
        self.deferred = []
        for w in self.running.values():
            with contextlib.suppress(OSError):
                kill(w.proc)
        if self.slot_pool is not None:
            with contextlib.suppress(OSError):
                self.slot_pool.close()
        with contextlib.suppress(OSError):
            os.unlink(self.state)
        if self.timeline is not None:
            self.event(None, "end")
            self.timeline.close()
        with contextlib.suppress(OSError):
            os.rmdir(self.tmp)

    # --------------------------------------------------------- workers

    def env(self, job: Job) -> dict[str, str]:
        import scbi
        from scbi import steptime

        env = dict(self.d.environ)
        #  the progress is the one of the main process
        env.pop("SCBI_TEST_PROGRESS", None)
        pkg = str(Path(scbi.__file__).resolve().parent.parent)
        env["PYTHONPATH"] = pkg + (f"{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else "")
        if WINDOWS:
            #  their output decoded as the one of the main process
            env["PYTHONIOENCODING"] = "utf-8"
        assert self.slot_pool is not None
        env.update({"SCBI_NESTED": "yes", WORKER_ENV: "yes", STATE_ENV: self.state,
                    SLOTS_ENV: self.slot_pool.value,
                    "SCBI_RUN_ID": steptime.run_id(self.d), "PYTHONUNBUFFERED": "1",
                    NEEDED_BY_ENV: " ".join(job.needed_by),
                    KIND_ENV: f"{job.depends_kind} {job.is_aggregated}",
                    AGG_METAS_ENV: " ".join(job.agg_metas), META_PHASE_ENV: job.phase})
        #  the purge@ and force@ modules of the run
        env.pop("SCBI_PURGE_MODULES", None)
        env.pop("SCBI_FORCE_MODULES", None)
        env.update(self.d.cli_modules_env())
        return env

    def launch(self, job: Job) -> None:
        args = [sys.executable, "-m", "scbi", *worker_args(self.d, job.modref)]
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, cwd=getattr(self.d, "start_cwd", os.getcwd()),
                                env=self.env(job))
        assert proc.stdout is not None
        w = Worker(job, proc, start=time.monotonic())
        self.running[proc.stdout.fileno()] = w
        self.reader.register(w)
        job.state = "running"
        name = job.module if job.variant == "default" else f"{job.module}/{job.variant}"
        progress = getattr(self.d, "progress", None)
        #  the progress lines of the testsuite: one per module started (the
        #  status bar shows the modules running, show())
        #  a meta-module: at its setup only (as progress_next in a sequential
        #  build)
        meta_wrapup = f"{job.key}@setup" in self.jobs
        if (progress is not None and type(getattr(progress, "status", None)).__name__ == "Lines"
                and not meta_wrapup and not job.host):
            progress.next(name)
        self.event(w, "start")
        self.pick_live()
        self.tick()
        self.show()

    def ready(self) -> list[Job]:
        busy = {r for w in self.running.values() for r in w.job.resources}
        out = []
        for job in self.order:
            if job.state != "waiting":
                continue
            if any(self.jobs[k].state != "done" for k in job.deps if k in self.jobs):
                continue
            if job.resources & busy:
                continue
            out.append(job)
            busy |= job.resources
        return out

    def read(self, w: Worker, data: bytes) -> bool:
        """A chunk of the output of a worker (empty at its end); False at
        its end."""
        if not data:
            if w.partial:
                self._line(w, w.partial.decode(errors="surrogateescape"))
                w.partial = b""
            return False
        data = w.partial + data
        *lines, w.partial = data.split(b"\n")
        for line in lines:
            self._line(w, line.decode(errors="surrogateescape"))
        return True

    def _line(self, w: Worker, line: str) -> None:
        if line.startswith(STATUS_MARK):
            text = line[len(STATUS_MARK):]
            now = time.monotonic()
            if text == "@slot+":
                w.slot = True
                if w.waiting:
                    self.slot_wait += now - w.waiting
                    w.waiting = 0.0
                self.event(w, "build slot taken")
                self.hand_over()
            elif text == "@slot-":
                w.slot = False
                self.event(w, "build slot given back")
            else:
                w.step = text
                if text.endswith("(waiting)"):
                    w.waiting = now
                self.event(w, text)
                if w is self.live:
                    self.hand_over()
                self.show()
            return
        if w.job.host:
            self.host_line(w, line)
        elif w is self.live:
            self.live_line(w, line)
        else:
            w.output.append(line)

    def host_line(self, w: Worker, line: str) -> None:
        """A line of the run for the host of a host@ dependency: the
        modules it builds are blocks of their own, as if each had its
        worker. The header repeated when its output was paused is the one
        of the module in progress; not live, a module ended is printed
        then (after the live one), not at the end of the run."""
        boundary = host_boundary(line)
        if boundary == "start":
            w.header = line
        if w is self.live:
            self.live_line(w, line)
            return
        w.output.append(line)
        if boundary == "end":
            if self.live is not None:
                self.deferred.append(self.rest(w))
            else:
                self.print_block(self.rest(w))

    def pick_live(self) -> None:
        """Without a live worker, the oldest one holding a build slot (in a
        build or tests step) goes live, otherwise the oldest one not waiting
        for a slot, otherwise the oldest one."""
        if self.live is not None or not self.running:
            return
        workers = sorted(self.running.values(), key=lambda w: (not w.slot, bool(w.waiting), w.start))
        self.go_live(workers[0])

    def hand_over(self) -> None:
        """The live worker waiting for a build slot (or the tests lock): the
        oldest one holding a slot goes live in its place (the live module is
        the one progressing), the rest of its output comes later."""
        w = self.live
        if w is None or not w.waiting:
            return
        holders = sorted((o for o in self.running.values() if o.slot and o is not w), key=lambda o: o.start)
        if not holders:
            return
        self.event(w, "output paused")
        #  why its output stops (its rest after "(continued)")
        self.live_line(w, f"{_stamp()} : ... to be continued (waiting for a build slot)")
        w.paused = True
        self.end_live(w)
        self.go_live(holders[0])

    def end_live(self, w: Worker) -> None:
        """The live worker ``w`` not live anymore: the separation of the
        blocks, the blocks of the modules ended meanwhile."""
        self.live = None
        if w.blanks >= 0:
            sys.stdout.write("\n")
            sys.stdout.flush()
        for block in self.deferred:
            self.print_block(block)
        self.deferred = []

    def rest(self, w: Worker) -> list[str]:
        """The output of ``w`` not printed yet; after its first line
        repeated when it was printed in part."""
        lines, w.output = w.output, []
        if w.paused:
            w.paused = False
            lines.insert(0, continued(w.header))
        return lines

    def go_live(self, w: Worker) -> None:
        """The output of ``w`` so far, then its lines as they come."""
        self.live = w
        self.event(w, "output live")
        lines = self.rest(w)
        while lines and not lines[0].strip():
            lines.pop(0)
        #  the first line printed: no empty line before it
        w.blanks = -1
        for line in lines:
            self.live_line(w, line)

    def live_line(self, w: Worker, line: str) -> None:
        """A line of the live worker; the empty lines kept until a line
        follows (none at the start or the end of the block)."""
        if not line.strip():
            if w.blanks >= 0:
                w.blanks += 1
            return
        sys.stdout.write("\n" * max(w.blanks, 0) + line + "\n")
        sys.stdout.flush()
        w.blanks = 0
        if not w.header:
            w.header = line

    def finish(self, w: Worker) -> None:
        assert w.proc.stdout is not None
        self.reader.unregister(w)
        del self.running[w.proc.stdout.fileno()]
        rc = w.proc.wait()
        w.proc.stdout.close()
        if w.slot:
            #  ended holding a slot (killed): the token is given back
            with contextlib.suppress(OSError):
                self.slot_pool.give_back()
        w.job.state = "done" if rc == 0 else "failed"
        if rc != 0:
            self.failed = True
        self.event(w, w.job.state)
        self.tick()
        if w is self.live:
            self.end_live(w)
            self.pick_live()
        elif self.live is not None:
            self.deferred.append(self.rest(w))
        else:
            self.print_block(self.rest(w))
        self.show()

    def print_block(self, lines: list[str]) -> None:
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        if lines:
            sys.stdout.write("\n".join(lines) + "\n\n")
            sys.stdout.flush()

    def show(self) -> None:
        """The modules in progress in the status bar."""
        progress = getattr(self.d, "progress", None)
        st = getattr(progress, "status", None)
        #  not with the progress lines of the testsuite (one per module)
        if st is None or type(st).__name__ == "Lines":
            return
        modules = modules_of(self.order)
        done = sum(1 for j in modules if j.state in ("done", "failed"))
        items = [(w.job.module, w.step) for w in self.running.values()]
        prefix = f"[{done}/{len(modules)}] "
        codes, ellipsis = step_codes(getattr(st, "stream", None))
        if not isinstance(st, StatusBar):
            #  the line mode: no room limit, no spinner
            st.set(fit_status(prefix, items, 0, codes=codes, ellipsis=ellipsis))
            return
        #  the room of the text on the status bar (the elapsed time on the
        #  right), the spinner animated by the bar
        room = st.room()
        spinner = st.spinner()
        st.set(lambda frame: fit_status(prefix, items, room, frame, spinner, codes, ellipsis))

    # ------------------------------------------------------------- run

    def run(self) -> bool:
        """Handles all the jobs; False when one failed."""
        self.prepare()
        try:
            while True:
                if not self.failed:
                    for job in self.ready():
                        if len(self.running) >= self.width:
                            break
                        self.launch(job)
                if not self.running:
                    break
                self.tick()
                for w, data in self.reader.poll(1.0):
                    if not self.read(w, data):
                        self.finish(w)
            self.tick()
        finally:
            self.cleanup()
        for job in self.order:
            if job.state == "waiting":
                job.state = "cancelled"
        return not self.failed


#  the time-stamp of a line of the output of a module
_STAMP = re.compile(r"^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d : ")


#  the colors of a line of the output (--color)
_COLORS = re.compile(r"\x1b\[[0-9;]*m")
#  the first and the last lines of a module in the output of a run of the
#  driver (Building <module> [<variant>] ..., End Building ...; the same for
#  a meta-module)
_BLOCK_START = re.compile(r"^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d : (?:Building|Metamodule) \S+ \[")
_BLOCK_END = re.compile(r"^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d : End (?:Building|metamodule) ")


def host_boundary(line: str) -> str:
    """start, end or empty: a line of a run for the host starting or
    ending the block of a module (Building <module> for the host, the
    first line of the job, is not a start: it stays with the first
    block)."""
    plain = _COLORS.sub("", line)
    if _BLOCK_START.match(plain):
        return "start"
    if _BLOCK_END.match(plain):
        return "end"
    return ""


def _stamp() -> str:
    """The time-stamp of a line of the output (as scbi.log)."""
    return time.strftime("%Y/%m/%d %H:%M:%S")


def continued(header: str) -> str:
    """The first line of a module printed in part (Building ...) to
    introduce the rest of its output: with the current time-stamp, marked
    continued."""
    line = _STAMP.sub(f"{_stamp()} : ", header, count=1)
    return f"{line} (continued)"


#  the counts of modules running per row of the table of the summary:
#  "  modules running" and 12 columns of 5 in 80 columns
SUMMARY_COUNTS = 12


def summary_lines(total: float, modules: int, width: int, running_time: dict[int, float],
                  blocked: float, slot_wait: float, slots: int, timeline: str | None,
                  home: str | None = None) -> list[str]:
    """The summary of a parallel build, within 80 columns but the
    timeline: TOTAL seconds, MODULES built WIDTH at a time, RUNNING_TIME
    the seconds with N modules running, BLOCKED the seconds with a free
    place and no module ready, SLOT_WAIT the seconds waiting for one of
    the SLOTS build slots, TIMELINE the file of the timeline."""

    def hms(sec: float) -> str:
        sec = round(sec)
        return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}"

    def pct(sec: float) -> str:
        return f"{100 * sec / total:.0f}%" if total > 0 else "0%"

    lines = [(f"parallel build: {modules} module{'s' if modules != 1 else ''} in {hms(total)},"
             f" {width} at a time")]
    if total > 0:
        average = sum(n * t for n, t in running_time.items()) / total
        lines.append(f"  on average {average:.1f} modules running")
    for first in range(1, width + 1, SUMMARY_COUNTS):
        counts = range(first, min(first + SUMMARY_COUNTS, width + 1))
        lines.append("  modules running" + "".join(f"{n:>5}" for n in counts))
        lines.append("  share of time  " + "".join(
            f"{pct(running_time[n]) if running_time.get(n, 0) > 0 else '-':>5}" for n in counts))
    lines.append(f"  free place, no module ready: {hms(blocked)} ({pct(blocked)})")
    lines.append(f"  build and tests waiting for a build slot (SCBI_BUILD_SLOTS={slots}): {hms(slot_wait)}")
    if timeline is not None:
        if home and timeline.startswith(home.rstrip("/") + "/"):
            timeline = "$HOME" + timeline[len(home.rstrip("/")):]
        lines.append(f"  timeline: {timeline}")
    return lines


#  the steps in the status bar: a symbol (one column), the letters when
#  the terminal cannot write the symbols
STEP_CODES = {"starting": "▶", "setup": "⤓", "config": "☰", "build": "⧗", "install": "⇩", "tests": "※",
              "wrapup": "■"}
STEP_LETTERS = {"starting": "s", "setup": "S", "config": "C", "build": "B", "install": "I", "tests": "T",
                "wrapup": "W"}


def _encodable(stream, text: str) -> bool:
    try:
        text.encode(getattr(stream, "encoding", None) or "ascii")
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def step_codes(stream) -> tuple[dict[str, str], str]:
    """The codes of the steps for ``stream`` and the mark of a module
    waiting for a build slot or of a name shortened: the symbols and …,
    the letters when its encoding cannot write the symbols (a cp1252
    Windows console), . when it cannot write … (ASCII); as the spinner of
    the status bar."""
    codes = STEP_CODES if _encodable(stream, "".join(STEP_CODES.values())) else STEP_LETTERS
    return codes, "…" if _encodable(stream, "…") else "."


def common_prefix(items: Iterable[str]) -> str:
    """Return the longest prefix shared by all items."""
    iterator = iter(items)

    try:
        prefix = next(iterator)
    except StopIteration:
        return ""

    for item in iterator:
        limit = min(len(prefix), len(item))
        index = 0

        while index < limit and prefix[index] == item[index]:
            index += 1

        prefix = prefix[:index]

        if not prefix:
            break

    return prefix


def fit_status(prefix: str, items: list[tuple[str, str]], room: int,
               frame: int | None = None, spinner: str = StatusBar.SPINNER,
               codes: dict[str, str] | None = None, ellipsis: str = "…") -> str:
    """The modules running and their step on one line of ``room``
    characters (0: no limit): all of them are shown, the names shortened
    when needed. A step is its code (``codes``: STEP_CODES by default, or
    STEP_LETTERS) then a mark: ``ellipsis`` waiting
    for a build slot, otherwise the frame ``frame`` of ``spinner`` (a
    space without frame). The width does not depend on the frame."""
    sep = "  "

    def step(s: str) -> str:
        waiting = s.endswith("(waiting)")
        s = s[:-len("(waiting)")].strip() if waiting else s
        if waiting:
            mark = ellipsis
        elif frame is None or not spinner:
            mark = " "
        else:
            mark = spinner[frame % len(spinner)]
        return (STEP_CODES if codes is None else codes).get(s, s) + mark

    def line(parts: list[str]) -> str:
        return (prefix + sep.join(parts)).rstrip()

    #  a prefix common to all the names (c-...) dropped
    names = [m for m, _ in items]
    common = common_prefix(names)
    common = common[:common.rfind("-") + 1] if "-" in common else ""
    if common and all(len(m) > len(common) for m in names):
        names = [m[len(common):] for m in names]
    steps = [step(s) for _, s in items]
    full = line([f"{m}:{s}" for m, s in zip(names, steps)])
    if room <= 0 or len(full) <= room or not items:
        return full
    #  the names shortened, the same room for each module
    each = (room - len(prefix) - len(sep) * (len(items) - 1)) // len(items)
    parts = []
    for m, s in zip(names, steps):
        keep = max(each - len(s) - 1, 3)
        name = m if len(m) <= keep else m[:keep - 1] + ellipsis
        parts.append(f"{name}:{s}")
    return line(parts)


# ------------------------------------------------------------ the driver


def width(driver) -> int:
    """K, the number of modules handled at the same time (0: not
    parallel)."""
    value = driver.get("DO_PARALLEL")
    if not value or value == "no" or is_worker(driver):
        return 0
    if value == "yes":
        return DEFAULT_MODULES
    try:
        return int(value)
    except ValueError:
        return DEFAULT_MODULES


def run(driver, builder) -> tuple[bool, bool]:
    """Builds the modules of the run in parallel. Returns (ran, ok): ran
    False when the build must be done sequentially (the reason displayed),
    ok False when a module failed (the failed modules displayed)."""
    k = width(driver)
    if k < 2:
        return False, True
    reason = ""
    if driver.get("DEPS") != "yes":
        reason = "needs --deps"
    elif driver.get("DRY_RUN") == "yes":
        reason = "not with --dry-run"
    elif not WINDOWS and (not hasattr(os, "mkfifo") or fcntl is None):
        reason = "not supported on this platform"
    else:
        prefix = driver.get("SCBI_PREFIX")
        probe = prefix
        while probe and not os.path.exists(probe):
            probe = os.path.dirname(probe)
        if probe and not os.access(probe, os.W_OK):
            reason = f"install directory {prefix} not writable"
    jobs: list[Job] = []
    if not reason:
        try:
            jobs = build_graph(driver, builder)
        except Unsupported as e:
            reason = str(e)
        except Exit:
            reason = "error in the dependencies"
    if reason:
        driver.log.ilog("build", f"parallel build: {reason}, building sequentially")
        #  repeated at the end of the build (scbi.driver)
        driver.parallel_fallback = reason
        return False, True
    try:
        slots = int(driver.get("SCBI_BUILD_SLOTS") or "1")
    except ValueError:
        slots = 1
    driver.log.ilog("build", f"parallel build: {len(modules_of(jobs))} module(s), {k} at a time, "
                             f"{slots} build slot(s)")
    driver.log.line_sep()
    scheduler = Scheduler(driver, jobs, k, slots)
    ok = scheduler.run()
    if not ok:
        failed = sorted([j.module if j.variant == "default" else f"{j.module}/{j.variant}"
                         for j in scheduler.order if j.state == "failed"])
        if failed:
            driver.log.ilog("build", f"parallel %rbuild failed%c for {' '.join(failed)}")
            driver.log.line_sep()
    driver.log.block("build", scheduler.summary())
    return True, ok
