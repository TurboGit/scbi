"""scbi.api: the driver used from a script, on a copy of the test plug-ins
(tests/scripts.d) with the fake OS of the testsuite."""

import shutil
from pathlib import Path

import pytest

from scbi.api import Error, ModuleRef, Session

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
        assert info.functions == ("allmods-test-dir", "ctest-dir")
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
        assert s.call_function("allmods", "allmods-test-dir", ["X"]) == (0, "X/tests\n")
        assert s.has_function("lib1", "ctest-dir")
        assert not s.has_function("lib1", "allmods-test-dir")
        with pytest.raises(Error, match="lib1: no function allmods-test-dir"):
            s.call_function("lib1", "allmods-test-dir")


def test_no_env_function(root):
    with session(root) as s:
        assert not s.has_function("lib1", "ctest-dir")


def test_setup_error(root):
    with pytest.raises(Error):
        Session(plugins=root / "nosuchdir", environ=environ(root))
