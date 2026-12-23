"""scbi.api: the driver used from a script, on a copy of the test plug-ins
(tests/scripts.d) with the fake OS of the testsuite."""

import shutil
from pathlib import Path

import pytest

from scbi.api import BuildInfo, Error, ModuleRef, Session, SourceRef
from scbi.state import STEPS, Install

TESTS = Path(__file__).resolve().parent.parent


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(TESTS / "scripts.d", tmp_path / "scripts.d", symlinks=True)
    sdir = tmp_path / "scripts.d"
    #  the fake OS: os@-mylualib is liblua (installed), os@-mynotfound is
    #  not installed
    (sdir / ".os-packages-test.yaml").write_text(
        "packages:\n  os@-mylualib:\n    test: liblua5.2-0 liblua5.2-dev\n"
        "  os@-mynotfound:\n    test: notfound\n")
    #  a default ctest-dir for all the plug-ins, overridden by allmods
    (sdir / ".env-ctest.yaml").write_text("functions:\n  ctest-dir:\n    params: [DIR]\n    run: echo $DIR\n")
    allmods = sdir / "allmods.yaml"
    allmods.write_text(allmods.read_text().replace(
        "functions:\n", "functions:\n  ctest-dir:\n    params: [DIR]\n    run: echo $DIR/tests\n", 1))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def environ(root: Path) -> dict:
    return {"HOME": str(root / "home"), "PATH": "/usr/bin:/bin", "LANG": "C",
            "SCBI_TESTSUITE": "yes", "SCBI_ROOT": str(root / ".root"), "SCBI_EMAIL_NOTIFICATION": "no",
            "TODAY": "", "SCBI_OS_NAME": "test",
            "SCBI_TEST_PKGS": "liblua5.2-0=5.2.4 liblua5.2-dev=5.2.5"}


def session(root: Path, **kw) -> Session:
    return Session(plugins=root / "scripts.d", environ=environ(root), **kw)


def test_settings(root):
    with session(root) as s:
        assert s.os_name == "test"
        assert "test" in s.discriminants
        assert s.target == s.host
        assert s.dirs["plugins"] == str(root / "scripts.d")
        assert Path(s.dirs["build"]) == root / ".root" / "builds"
        assert s.dirs["plan"] == ""
        assert "allmods" in s.available_modules()
        assert "ondeps" in s.available_plans()
        assert s.get("SCBI_TARGET") == s.target


def test_plugin(root):
    with session(root) as s:
        info = s.plugin("allmods")
        assert info.file == root / "scripts.d" / "allmods.yaml"
        assert info.inherits == ()
        assert "depends" in info.hooks and "wrapup" in info.hooks
        assert info.functions == ("ctest-dir", "test-dir")
        with pytest.raises(Error, match="nosuch: no plug-in"):
            s.plugin("nosuch")


def test_dependencies(root):
    with session(root) as s:
        deps = [(d.name, d.kind, d.external, d.variant, d.version) for d in s.dependencies("allmods")]
        assert deps == [("metaagg", "default", False, "default", "NONE"),
                        ("test2", "default", False, "default", "NONE"),
                        ("lib3", "build", False, "default", "NONE")]
        deps = s.dependencies("ondeps")
        assert [(d.name, d.kind, d.external, d.packages, d.version) for d in deps] == [
            ("os@-mylualib", "default", True, ("liblua5.2-0", "liblua5.2-dev"), "5.2.4 5.2.5"),
            ("liblua5.2-dev", "build", True, ("liblua5.2-dev",), "5.2.5")]
        assert deps[0].installed == ("5.2.4", "5.2.5")
        assert [d.name for d in s.dependencies("ondeps", kinds=["build-depends"])] == ["liblua5.2-dev"]


def test_dependencies_plan(root):
    #  the variant and version of a dependency come from the plan
    with session(root, modules=["allmods", "lib3/v1:2.0"]) as s:
        lib3 = next(d for d in s.dependencies("allmods") if d.name == "lib3")
        assert (lib3.variant, lib3.version) == ("v1", "2.0")
        assert s.module_ref("lib3").kind == "BRANCH"


def test_walk(root):
    with session(root) as s:
        nodes = {n.module: n for n in s.walk(["allmods"])}
        order = list(nodes)
        assert order[-1] == "allmods"
        assert order.index("lib1") < order.index("metaagg") < order.index("allmods")
        assert nodes["metaagg"].meta
        assert nodes["lib3"].parents == [("allmods", "build")]
        assert nodes["allmods"].parents == [("@root", "default")]
        assert nodes["inhnat"].variant == "native"
        assert not any(n.external for n in nodes.values())
        #  the OS packages, an os@- alias by package
        nodes = s.walk(["ondeps"])
        assert [(n.module, n.external, n.parents) for n in nodes] == [
            ("liblua5.2-0", True, [("ondeps", "default")]),
            ("liblua5.2-dev", True, [("ondeps", "default"), ("ondeps", "build")]),
            ("ondeps", False, [("@root", "default")])]


def test_plan(root):
    with session(root, plan="ondeps") as s:
        assert s.dirs["plan"] == "ondeps"
        #  the @on deb entries do not apply on the test OS
        assert s.plan_entries() == [ModuleRef("me", "default", "BRANCH", "v2")]
        assert s.plan_modules() == ["me"]
    with session(root, plan="ondeps", modules=["allmods"]) as s:
        assert s.plan_modules() == ["allmods"]


def test_functions(root):
    with session(root, env="ctest") as s:
        assert Path(s.dirs["env-file"]) == root / "scripts.d" / ".env-ctest.yaml"
        #  the plug-in's own function, then the default of the environment file
        assert s.call_function("allmods", "ctest-dir", ["B"]) == (0, "B/tests\n")
        assert s.call_function("lib1", "ctest-dir", ["B"]) == (0, "B\n")
        assert s.call_function("allmods", "test-dir", ["X"]) == (0, "X/tests\n")
        assert s.has_function("lib1", "ctest-dir")
        assert not s.has_function("lib1", "test-dir")
        with pytest.raises(Error, match="lib1: no function test-dir"):
            s.call_function("lib1", "test-dir")


def test_no_env_function(root):
    with session(root) as s:
        assert not s.has_function("lib1", "ctest-dir")


def test_build_info(root):
    ref = SourceRef("lib1", "git", "master", "sha-1", "db3b4969")
    with session(root) as s:
        assert s.build_info("lib1") is None
        assert s.source_refs("lib1") == []
        states = s.builder.states

        def built(b):
            b.source_id, b.build_id, b.refs = "vcs-master", "1234", [ref]
            b.build_deps = [("lib2", "5678")]
            b.set_complete()

        states.update_build("lib1", "default", built)
        states.update_build("lib1", "v1", lambda b: b.steps.update(setup="done", config="failed"))
        states.update_module("lib1", lambda m: m.installs.update({s.target: Install("default", "/opt/l")}))
    before = {p: p.read_bytes() for p in (root / ".root").rglob("state.yaml")}
    with session(root) as s:
        assert s.build_info("lib1") == BuildInfo(
            module="lib1", variant="default", target=s.target, complete=True, source_id="vcs-master",
            build_id="1234", sources=(ref,), dependencies=(("lib2", "5678"),),
            steps=dict.fromkeys(STEPS, "done"), prefix="/opt/l")
        assert s.source_refs("lib1") == [ref]
        failed = s.build_info("lib1", "v1")
        assert failed is not None
        assert (failed.complete, failed.build_id, failed.prefix) == (False, "", "")
        assert failed.steps == {"setup": "done", "config": "failed"}
    assert len(before) == 3 and {p: p.read_bytes() for p in (root / ".root").rglob("state.yaml")} == before


def test_build_info_former_records(root):
    #  a sandbox of a former driver is read, never upgraded
    with session(root) as s:
        mdir = root / ".root" / "builds" / "lib1"
        bdir = mdir / f"{s.target}-default"
        bdir.mkdir(parents=True)
        (bdir / "build-id").write_text("1234")
        (mdir / "source-ref").write_text("lib1 git master sha-1 db3b4969\n")
        info = s.build_info("lib1")
        assert info is not None and info.complete and info.build_id == "1234"
        assert info.sources == (SourceRef("lib1", "git", "master", "sha-1", "db3b4969"),)
        assert sorted(p.name for p in mdir.rglob("*") if p.is_file()) == ["build-id", "source-ref"]


def test_setup_error(root):
    with pytest.raises(Error):
        Session(plugins=root / "nosuchdir", environ=environ(root))
