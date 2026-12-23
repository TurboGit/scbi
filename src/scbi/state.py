"""The build records of the sandbox: ``state.yaml``.

Two files of the same format, the only place where the driver records
what it did (the logs, the manifest and the links aside):

- ``$SCBI_BDIR/<module>/state.yaml``: what the builds of the module
  share: its sources (the last ones used, the archive extracted) and its
  copies in the global install directories, per target (ModuleState);
- ``$SCBI_BDIR/<module>/<target>-<variant>/state.yaml``: one build: its
  sources, its build id and the ones of its dependencies, the status of
  its steps, its key in the binary stores (BuildState).

The ids wanted by the current run are not recorded: they are computed at
each run and kept in memory (Wanted, scbi.build.Builder.wanted).

Nothing else knows the name nor the keys of these files. A sandbox of a
former driver (one file per record) is read as is, and converted when the
module is handled (scbi.statelegacy).
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import yaml

from scbi.errors import Exit

FILE = "state.yaml"
#  the version of the format: a file of a newer one is not read
FORMAT = 1

#  the steps of a build, in order (tests is not one: a failing testsuite
#  does not change what is built)
STEPS = ("setup", "config", "build", "install", "wrapup")
#  SKIPPED: not run, by an option (--no-wrapup...) or without hook
DONE, FAILED, SKIPPED = "done", "failed", "skipped"

_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_DUMPER = getattr(yaml, "CSafeDumper", yaml.SafeDumper)


class NewerFormat(Exception):
    """The file was written by a newer driver."""


@dataclass(frozen=True)
class SourceRef:
    """The reference of the sources of a module, for traceability:
    ``<module> <origin> <ref> <id-kind> <id>``; origin is the VCS label
    (git, mercurial, subversion), archive or none."""

    module: str
    origin: str = ""
    ref: str = ""
    id_kind: str = ""
    id: str = ""

    def line(self) -> str:
        return " ".join(f for f in (self.module, self.origin, self.ref, self.id_kind, self.id) if f)

    @staticmethod
    def parse(line: str) -> SourceRef | None:
        f = line.split()
        if not f:
            return None
        return SourceRef(*(f + [""] * 4)[:4], " ".join(f[4:]))


@dataclass
class Install:
    """The copy of a build in its global install directory."""

    variant: str
    prefix: str


@dataclass
class Archive:
    """The archive extracted in archive-src (recorded once the extraction
    is complete) and the last one checked against the SHA-256 of the
    plug-in (``checked``: not hashed again)."""

    #  the version of the module it was extracted for
    version: str = ""
    file: str = ""
    directory: str = ""
    sha256: str = ""
    checked: str = ""

    def clear(self) -> None:
        """No complete extraction (``checked`` kept)."""
        self.version = self.file = self.directory = self.sha256 = ""


@dataclass
class ModuleState:
    module: str
    source_id: str = ""
    refs: list[SourceRef] = field(default_factory=list)
    archive: Archive = field(default_factory=Archive)
    #  target -> its global install
    installs: dict[str, Install] = field(default_factory=dict)


@dataclass
class BuildState:
    module: str
    target: str
    variant: str
    source_id: str = ""
    refs: list[SourceRef] = field(default_factory=list)
    #  the version or branch the build directory was configured for
    build_ref: str = ""
    #  the id of the build, also when it is not complete
    build_id: str = ""
    #  the same without the hooks run from the install on: unchanged, the
    #  build directory can be installed again
    compile_id: str = ""
    #  the build ids of the dependencies: (module, build id)
    build_deps: list[tuple[str, str]] = field(default_factory=list)
    #  step -> DONE, FAILED or SKIPPED; the steps not listed are to be run
    steps: dict[str, str] = field(default_factory=dict)
    #  the build directory is enough to install again: nothing was already
    #  in the install directory when the build step ended
    resumable: bool = False
    binary_key: str = ""
    binary_components: dict | None = None

    @property
    def complete(self) -> bool:
        """All the steps of this build id are done."""
        return bool(self.build_id) and all(self.steps.get(s) in (DONE, SKIPPED) for s in STEPS)

    def end_step(self, step: str, ok: bool) -> None:
        """Records the end of a step: done only when the ones before it
        are, otherwise what it worked on is not known."""
        if not ok:
            self.steps[step] = FAILED
        elif all(self.steps.get(s) in (DONE, SKIPPED) for s in STEPS[:STEPS.index(step)]):
            self.steps[step] = DONE

    def set_complete(self) -> None:
        self.steps = dict.fromkeys(STEPS, DONE)


@dataclass
class Wanted:
    """The ids of a module computed by this run (compared with the ones
    of its build)."""

    source_id: str = ""
    build_id: str = ""
    compile_id: str = ""
    #  None: not computed (without --deps)
    build_deps: list[tuple[str, str]] | None = None


#  the fields of the function build-info
FIELDS = ("source-id", "build-id", "source-origin", "source-ref", "source-revision")


def info(s: BuildState | None, name: str) -> str:
    """The field ``name`` (FIELDS) of a build, "" when it is not known (not
    built; the source of an aggregate meta-module, which has several)."""
    if s is None:
        return ""
    if name in ("source-id", "build-id"):
        return s.source_id if name == "source-id" else s.build_id
    ref = next((r for r in s.refs if r.module == s.module), SourceRef(s.module))
    return {"source-origin": ref.origin, "source-ref": ref.ref, "source-revision": ref.id}[name]


# ------------------------------------------------------------- YAML data


def _refs_data(source_id: str, refs: list[SourceRef]) -> dict:
    data: dict = {}
    if source_id:
        data["source-id"] = source_id
    if refs:
        data["refs"] = [{k: v for k, v in (("module", r.module), ("origin", r.origin), ("ref", r.ref),
                                           ("id-kind", r.id_kind), ("id", r.id)) if v} for r in refs]
    return data


def _str(data: dict, key: str) -> str:
    v = data.get(key)
    return "" if v is None else str(v)


def _map(data: dict, key: str) -> dict:
    v = data.get(key)
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise ValueError(f"{key}: a mapping expected")  # noqa: TRY004
    return v


def _list(data: dict, key: str) -> list[dict]:
    v = data.get(key)
    if v is None:
        return []
    if not isinstance(v, list) or not all(isinstance(i, dict) for i in v):
        raise ValueError(f"{key}: a list of mappings expected")
    return v


def _refs(sources: dict) -> list[SourceRef]:
    return [SourceRef(_str(r, "module"), _str(r, "origin"), _str(r, "ref"), _str(r, "id-kind"), _str(r, "id"))
            for r in _list(sources, "refs")]


def module_data(s: ModuleState) -> dict:
    sources = _refs_data(s.source_id, s.refs)
    a = s.archive
    archive = {k: v for k, v in (("version", a.version), ("file", a.file), ("directory", a.directory),
                                 ("sha256", a.sha256), ("checked", a.checked)) if v}
    if archive:
        sources["archive"] = archive
    data: dict = {"format": FORMAT, "module": s.module}
    if sources:
        data["sources"] = sources
    if s.installs:
        data["installs"] = {t: {"variant": i.variant, "prefix": i.prefix} for t, i in sorted(s.installs.items())}
    return data


def module_state(module: str, data: dict) -> ModuleState:
    sources = _map(data, "sources")
    a = _map(sources, "archive")
    return ModuleState(
        module, _str(sources, "source-id"), _refs(sources),
        Archive(_str(a, "version"), _str(a, "file"), _str(a, "directory"), _str(a, "sha256"), _str(a, "checked")),
        {str(t): Install(_str(_map(_map(data, "installs"), t), "variant"),
                         _str(_map(_map(data, "installs"), t), "prefix")) for t in _map(data, "installs")})


def build_data(s: BuildState) -> dict:
    data: dict = {"format": FORMAT, "module": s.module, "target": s.target, "variant": s.variant}
    sources = _refs_data(s.source_id, s.refs)
    if sources:
        data["sources"] = sources
    for key, value in (("build-ref", s.build_ref), ("build-id", s.build_id), ("compile-id", s.compile_id)):
        if value:
            data[key] = value
    if s.build_deps:
        data["build-deps"] = [{"module": m, "build-id": i} for m, i in s.build_deps]
    if s.steps:
        data["steps"] = {k: s.steps[k] for k in STEPS if k in s.steps}
    if s.resumable:
        data["resumable"] = True
    if s.binary_key:
        data["binary-store"] = {"key": s.binary_key}
        if s.binary_components is not None:
            data["binary-store"]["components"] = s.binary_components
    return data


def build_state(module: str, target: str, variant: str, data: dict) -> BuildState:
    sources = _map(data, "sources")
    store = _map(data, "binary-store")
    return BuildState(
        module, target, variant, _str(sources, "source-id"), _refs(sources),
        _str(data, "build-ref"), _str(data, "build-id"), _str(data, "compile-id"),
        [(_str(i, "module"), _str(i, "build-id")) for i in _list(data, "build-deps")],
        {str(k): str(v) for k, v in _map(data, "steps").items()},
        data.get("resumable") is True,
        _str(store, "key"), store.get("components"))


# ------------------------------------------------------------- the files


def read(path: str) -> dict | None:
    """The data of a file, None without file; ValueError when it is not a
    state file, NewerFormat when written by a newer driver."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return None
    try:
        try:
            data = yaml.load(text, Loader=_LOADER)
        except yaml.YAMLError:
            #  libyaml refuses the escapes of the file names not in UTF-8
            data = yaml.load(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as e:
        raise ValueError(" ".join(str(e).split())) from None
    if not isinstance(data, dict) or not isinstance(data.get("format"), int):
        raise ValueError("not a state file")  # noqa: TRY004
    if data["format"] > FORMAT:
        raise NewerFormat(f"format {data['format']}, {FORMAT} supported")
    return data


def write(path: str, data: dict) -> None:
    """Writes a file at once: a reader, or an interruption, sees the former
    file or the new one."""
    try:
        text = yaml.dump(data, Dumper=_DUMPER, sort_keys=False, allow_unicode=True, width=1000)
    except UnicodeEncodeError:
        text = yaml.dump(data, Dumper=yaml.SafeDumper, sort_keys=False, width=1000)
    fd, tmp = tempfile.mkstemp(prefix=f".{FILE}-", dir=os.path.dirname(path))
    try:
        with open(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        #  mkstemp gives 0600: the mode of a file written by open
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(tmp, 0o666 & ~umask)
        _replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _replace(src: str, dst: str) -> None:
    for delay in (0.01, 0.05, 0.2, 0.5):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            #  Windows: the file is being read by another process
            if sys.platform != "win32":
                raise
            time.sleep(delay)
    os.replace(src, dst)


class States:
    """The records of the sandbox of a driver."""

    def __init__(self, driver):
        self.d = driver

    def module_dir(self, module: str) -> str:
        return f"{self.d.get('SCBI_BDIR')}/{module}"

    def build_dir(self, module: str, variant: str, target: str = "") -> str:
        """The directory of a build (in flat mode the link to it), for the
        target of the run by default; nothing is made."""
        return f"{self.module_dir(module)}/{target or self.d.get('SCBI_TARGET')}-{variant}"

    def modules(self) -> list[str]:
        """The directories of the sandbox, sorted."""
        try:
            return sorted(os.listdir(self.d.get("SCBI_BDIR")))
        except OSError:
            return []

    def _read(self, module: str, path: str, convert: Callable[[dict], object]):
        """The state of a file, None without (valid) file."""
        try:
            data = read(path)
            return None if data is None else convert(data)
        except NewerFormat as e:
            self._report(module, f"error: {path}: {e}, written by a newer version of SCBI")
            raise Exit(1) from None
        except NotADirectoryError:
            return None
        except (OSError, ValueError) as e:
            self._report(module, f"warning: {path}: {e}, ignored")
            return convert({})

    def _report(self, module: str, message: str) -> None:
        log = getattr(self.d, "log", None)
        if log is not None:
            log.elog(module, *message.split())
        else:
            sys.stderr.write(message + "\n")

    # ----------------------------------------------------------- a module

    def module(self, module: str) -> ModuleState:
        from scbi import statelegacy

        s = self._read(module, f"{self.module_dir(module)}/{FILE}", lambda data: module_state(module, data))
        return s if s is not None else statelegacy.module_state(self.module_dir(module), module)

    def update_module(self, module: str, change: Callable[[ModuleState], object]) -> None:
        """Changes the state of a module: read again and written under a
        lock, a run for the host may handle the same module."""
        from scbi import parallel

        mdir = self.module_dir(module)
        os.makedirs(mdir, exist_ok=True)
        with parallel.file_lock(f"{self.d.get('SCBI_BDIR')}/.state.lock"):
            s = self.module(module)
            change(s)
            write(f"{mdir}/{FILE}", module_data(s))

    # ------------------------------------------------------------ a build

    def build(self, module: str, variant: str, target: str = "") -> BuildState:
        from scbi import statelegacy

        target = target or self.d.get("SCBI_TARGET")
        path = self.build_dir(module, variant, target)
        s = self._read(module, f"{path}/{FILE}", lambda data: build_state(module, target, variant, data))
        return s if s is not None else statelegacy.build_state(self.module_dir(module), module, target, variant)

    def update_build(self, module: str, variant: str, change: Callable[[BuildState], object]) -> None:
        """Changes the state of a build for the target of the run (a build
        has one writer: no lock)."""
        s = self.build(module, variant)
        change(s)
        path = self.build_dir(module, variant)
        os.makedirs(path, exist_ok=True)
        write(f"{path}/{FILE}", build_data(s))

    def remove_build(self, module: str, variant: str) -> None:
        from scbi import statelegacy

        path = self.build_dir(module, variant)
        statelegacy.remove_build(self.module_dir(module), path, variant)
        try:
            os.unlink(f"{path}/{FILE}")
        except FileNotFoundError:
            pass

    def source_refs(self, module: str, variant: str, target: str = "") -> list[SourceRef]:
        """The sources of a build, else the last ones used by the module
        (a build of a former driver did not record its own)."""
        return self.build(module, variant, target).refs or self.module(module).refs

    def last_build(self, module: str) -> BuildState | None:
        """The last build of the module (the link ``build``), None without
        one: for a replay, where the build plan is not known."""
        path = f"{self.module_dir(module)}/build"
        s = self._read(module, f"{path}/{FILE}", lambda data: build_state(
            module, _str(data, "target"), _str(data, "variant"), data))
        if s is not None and not s.refs:
            s.refs = self.module(module).refs
        return s

    # ------------------------------------------------------------ upgrade

    def upgrade(self, module: str) -> None:
        """Converts the records of a former driver, if any."""
        from scbi import statelegacy

        mdir = self.module_dir(module)
        if not statelegacy.found(mdir):
            return
        from scbi import parallel

        with parallel.file_lock(f"{self.d.get('SCBI_BDIR')}/.state.lock"):
            statelegacy.upgrade(mdir, module)


def of(driver) -> States:
    """The records of the sandbox of ``driver``."""
    states = getattr(driver, "_states", None)
    if states is None:
        states = driver._states = States(driver)
    return states
