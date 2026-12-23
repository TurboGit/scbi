"""The build records of the sandbox (scbi.state) and the ones of the
former drivers (scbi.statelegacy)."""

import multiprocessing
import os

import pytest
import yaml

from scbi import state, statelegacy
from scbi.errors import Exit
from scbi.hooks.sandbox import make_link

HOST = "x86_64-linux-gnu"


class Driver:
    def __init__(self, bdir):
        self.vars = {"SCBI_BDIR": str(bdir), "SCBI_TARGET": HOST}

    def get(self, name):
        return self.vars.get(name, "")


@pytest.fixture
def states(tmp_path):
    return state.States(Driver(tmp_path))


def put(path, **files):
    path.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (path / name.replace("_", "-")).write_text(text)


def test_module_round_trip(states):
    ref = state.SourceRef("m", "git", "1.10", "sha-1", "0123")

    def change(s):
        s.source_id = "vcs-1.10"
        s.refs = [ref]
        s.archive = state.Archive("1.0", "m-1.0.tgz", "", "123e4", "a b 1 2")
        s.installs[HOST] = state.Install("all", "/opt/m")

    states.update_module("m", change)
    s = states.module("m")
    assert (s.source_id, s.refs, s.archive.sha256, s.archive.checked) == ("vcs-1.10", [ref], "123e4", "a b 1 2")
    assert s.installs == {HOST: state.Install("all", "/opt/m")}


def test_build_round_trip(states):
    def change(s):
        #  ids looking like numbers
        s.build_id = "12345678901234567890123456789012"
        s.build_deps = [("dep", "1234567e0"), ("nul", "0x12")]
        s.build_ref = "null"
        s.binary_key = "k"
        s.binary_components = {"env": {"A": "yes"}, "format": 1}

    states.update_build("m", "a.b", change)
    s = states.build("m", "a.b")
    assert not s.complete
    for step in state.STEPS:
        states.update_build("m", "a.b", lambda s, step=step: s.end_step(step, True))
    s = states.build("m", "a.b")
    assert s.complete
    assert s.build_id == "12345678901234567890123456789012"
    assert s.build_deps == [("dep", "1234567e0"), ("nul", "0x12")]
    assert (s.build_ref, s.binary_key, s.binary_components) == ("null", "k", {"env": {"A": "yes"}, "format": 1})


def test_not_utf8_name(states):
    name = b"m-\xe9.tgz".decode(errors="surrogateescape")
    states.update_module("m", lambda s: setattr(s.archive, "file", name))
    assert states.module("m").archive.file == name


def test_nothing(states):
    assert states.module("m") == state.ModuleState("m")
    assert not states.build("m", "default").complete
    assert not os.path.exists(states.module_dir("m"))


@pytest.mark.parametrize("text", ["", "format: [", "a: b", "format: 1\nsteps: 3", "format: 1\nbuild-deps: [a]"])
def test_unreadable_is_not_built(states, tmp_path, capsys, text):
    put(tmp_path / "m" / f"{HOST}-default")
    (tmp_path / "m" / f"{HOST}-default" / state.FILE).write_text(text)
    assert states.build("m", "default") == state.BuildState("m", HOST, "default")
    assert "ignored" in capsys.readouterr().err


def test_newer_format(states, tmp_path, capsys):
    put(tmp_path / "m")
    (tmp_path / "m" / state.FILE).write_text("format: 99\n")
    with pytest.raises(Exit):
        states.module("m")
    with pytest.raises(Exit):
        states.update_module("m", lambda s: None)
    assert (tmp_path / "m" / state.FILE).read_text() == "format: 99\n"
    assert "newer version of SCBI" in capsys.readouterr().err


def _worker(bdir, n):
    states = state.States(Driver(bdir))
    for i in range(20):
        states.update_module("m", lambda s, i=i: s.installs.update({f"t{n}-{i}": state.Install("v", "/p")}))


def test_concurrent_updates(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_worker, args=(str(tmp_path), n)) for n in range(3)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()
        assert p.exitcode == 0
    assert len(state.States(Driver(tmp_path)).module("m").installs) == 60
    assert sorted(os.listdir(tmp_path / "m")) == [state.FILE]


def test_steps():
    s = state.BuildState("m", HOST, "default", build_id="b")
    #  not done when a step before it is not
    s.end_step("build", True)
    assert s.steps == {}
    s.steps = {"setup": state.SKIPPED, "config": state.SKIPPED, "wrapup": state.SKIPPED}
    s.end_step("build", True)
    s.end_step("install", False)
    assert (s.steps["build"], s.steps["install"], s.complete) == (state.DONE, state.FAILED, False)
    s.end_step("install", True)
    assert s.complete


# --------------------------------------------------- the former records


@pytest.fixture
def legacy(tmp_path):
    m = tmp_path / "m"
    put(m, source_id="vcs-v2", source_ref="m git v2 sha-1 abc\nlib archive 1 sha-1 def\n")
    (m / "source-id-all.x").write_text("vcs-v2")
    (m / "build-id-all.x").write_text("b1")
    (m / "build-id-gone").write_text("b9")
    (m / "build-id-native").write_text("n1\n")
    (m / "build-deps-all.x").write_text("d1 dep\n")
    (m / f"install-{HOST}-id").write_text("all.x\n/opt/m\n")
    (m / "archive-src-id").write_text("m.tgz\nsub\n00ff\n")
    #  flat mode: a link to the build directory
    put(tmp_path / "1", build_id="b1", build_deps="d1 dep\n", source_id="vcs-v2", build_ref="v2\n",
        binary_key="k1\n", manifest="./a\n")
    (tmp_path / "1" / "binary-key.json").write_text('{"env": {"A": "1"}}')
    #  (made as the driver does: Windows has no / in the target of a link)
    make_link("../1", str(m / f"{HOST}-all.x"))
    make_link(f"{HOST}-all.x", str(m / "build"))
    #  a native build which failed; the build of another target
    put(m / f"{HOST}-native", source_id="native-NONE")
    put(m / "x86_64-w64-mingw32-all.x", build_id="b2")
    #  a source directory with a file of the same name
    put(m / "archive-src", source_id="kept")
    return m


def check(states):
    s = states.module("m")
    assert s.source_id == "vcs-v2"
    assert [r.line() for r in s.refs] == ["m git v2 sha-1 abc", "lib archive 1 sha-1 def"]
    assert s.installs == {HOST: state.Install("all.x", "/opt/m")}
    assert (s.archive.file, s.archive.directory, s.archive.sha256) == ("m.tgz", "sub", "00ff")
    b = states.build("m", "all.x")
    assert b.complete
    assert (b.build_id, b.build_deps, b.build_ref, b.source_id) == ("b1", [("dep", "d1")], "v2", "vcs-v2")
    assert (b.binary_key, b.binary_components) == ("k1", {"env": {"A": "1"}})
    n = states.build("m", "native")
    assert (n.build_id, n.complete) == ("n1", False)
    w = states.build("m", "all.x", "x86_64-w64-mingw32")
    assert (w.build_id, w.complete) == ("b2", True)


def test_legacy_read(states, legacy):
    before = sorted(os.listdir(legacy))
    check(states)
    assert sorted(os.listdir(legacy)) == before


def test_upgrade(states, legacy, tmp_path):
    states.upgrade("m")
    check(states)
    assert sorted(os.listdir(legacy)) == sorted(
        ["archive-src", "build", state.FILE, f"{HOST}-all.x", f"{HOST}-native", "x86_64-w64-mingw32-all.x"])
    assert sorted(os.listdir(tmp_path / "1")) == ["manifest", state.FILE]
    assert (legacy / "archive-src" / "source-id").read_text() == "kept"
    data = yaml.safe_load((tmp_path / "1" / state.FILE).read_text())
    assert (data["target"], data["variant"]) == (HOST, "all.x")
    assert not statelegacy.found(str(legacy))
    states.upgrade("m")
    check(states)


def test_upgrade_interrupted(states, legacy, monkeypatch):
    real, count = os.unlink, [0]

    def unlink(path, *args, **kw):
        count[0] += 1
        if count[0] == 4:
            raise KeyboardInterrupt
        real(path, *args, **kw)

    monkeypatch.setattr(statelegacy.os, "unlink", unlink)
    with pytest.raises(KeyboardInterrupt):
        states.upgrade("m")
    monkeypatch.undo()
    check(states)
    states.upgrade("m")
    check(states)
    assert not statelegacy.found(str(legacy))


def test_remove_build(states, legacy):
    states.remove_build("m", "all.x")
    b = states.build("m", "all.x")
    assert (b.build_id, b.complete) == ("", False)
    assert states.module("m").source_id == "vcs-v2"
