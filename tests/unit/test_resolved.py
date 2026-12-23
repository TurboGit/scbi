"""The plug-in resolved for a module reference and its hashes
(scbi.plugin.resolved): what does not change the build of a module
(comments, formatting, other variants, its env hook) does not change
resolved_md5."""

from pathlib import Path
from types import SimpleNamespace

from scbi.bashenv import ShellVars
from scbi.hooks.runner import HookRunner
from scbi.plan import PlanState
from scbi.plugin.registry import Registry
from scbi.plugin.resolved import env_md5, resolve_module, resolved_md5

BASE = """\
plugin: base

functions:
  helper:
    run: echo helper

install:
  _: make install
  other: make install-other
"""

MOD = """\
plugin: mod

inherit:
  - from: base

config: ../src/configure

env:
  - set-var MOD_ROOT $PREFIX
"""


def driver(plugins: Path, target: str = "x86_64-linux-gnu"):
    values = {"SCBI_TARGET": target, "SCBI_BDIR": "/b", "SCBI_PLUGINS": str(plugins)}
    sv = ShellVars(values, set())
    d = SimpleNamespace(registry=Registry(plugins, read_legacy=False), plan=PlanState(), sv=sv,
                        get=lambda n: values.get(n, ""))
    runner = HookRunner(d.registry, lambda: sv, dict, "x86_64-linux-gnu", target, list, plugins)
    d.runner = lambda: runner
    return d


def hashes(tmp_path, mod: str, base: str = BASE, variant: str = "default") -> tuple[str, str]:
    plugins = tmp_path / f"p{len(list(tmp_path.iterdir()))}"
    plugins.mkdir()
    (plugins / "base.yaml").write_text(base)
    (plugins / "mod.yaml").write_text(mod)
    d = driver(plugins)
    return resolved_md5(d, "mod", variant, "NONE", "NONE")[0], env_md5(d, "mod", variant)


def test_resolve_module(tmp_path):
    (tmp_path / "base.yaml").write_text(BASE)
    (tmp_path / "mod.yaml").write_text(MOD)
    pdef = resolve_module(driver(tmp_path), "mod", "other", "NONE", "NONE")
    assert set(pdef.functions) == {"helper"}
    assert sorted(k.hook for k in pdef.hooks) == ["config", "env", "install"]


def test_resolved_md5(tmp_path):
    ref = hashes(tmp_path, MOD)
    #  a comment, the formatting, a variant not used: unchanged
    assert hashes(tmp_path, "#  a comment\n" + MOD.replace("config: ../src/configure",
                                                         "config: '../src/configure'")) == ref
    assert hashes(tmp_path, MOD.replace("config: ../src/configure",
                                        "config:\n  _: ../src/configure\n  other: ../src/configure x")) == ref
    #  the hook of another variant of the parent: unchanged
    assert hashes(tmp_path, MOD, BASE.replace("install-other", "install-other2")) == ref
    #  a hook used, a parent hook used, a function: changed
    assert hashes(tmp_path, MOD.replace("configure", "configure --x"))[0] != ref[0]
    assert hashes(tmp_path, MOD, BASE.replace("_: make install", "_: make install2"))[0] != ref[0]
    assert hashes(tmp_path, MOD, BASE.replace("echo helper", "echo helper2"))[0] != ref[0]
    #  the other variant: another plug-in
    assert hashes(tmp_path, MOD, variant="other")[0] != ref[0]


def test_env_md5(tmp_path):
    ref = hashes(tmp_path, MOD)
    #  the env hook is not part of the resolved plug-in of the module...
    changed = hashes(tmp_path, MOD + "  - set-var MOD_X 1\n")
    assert changed[0] == ref[0] and changed[1] != ref[1]
    #  ... an item for another variant changes nothing
    assert hashes(tmp_path, MOD + "  - if variant == other: set-var MOD_X 1\n") == ref


def test_resolved_md5_install(tmp_path):
    #  the second md5 is not changed by the hooks of the install
    def md5s(text):
        (tmp_path / "mod.yaml").write_text(text)
        return resolved_md5(driver(tmp_path), "mod", "default", "NONE", "NONE")

    (tmp_path / "base.yaml").write_text(BASE)
    ref = md5s(MOD)
    for hook in ("pre-install", "post-install", "wrapup", "post-wrapup"):
        new = md5s(MOD + f"{hook}: echo other\n")
        assert (new[0] != ref[0], new[1] == ref[1]) == (True, True), hook
    new = md5s(MOD + "post-build: echo other\n")
    assert new[0] != ref[0] and new[1] != ref[1]


def test_resolved_md5_else(tmp_path):
    ref = hashes(tmp_path, MOD + "config-options: [--a]\n")
    #  the branch selected only counts
    assert hashes(tmp_path, MOD + "config-options:\n  - if variant == default: --a\n    else: --b\n") == ref
    assert hashes(tmp_path, MOD + "config-options:\n  - if variant == other: --b\n    else: --a\n") == ref
    assert hashes(tmp_path, MOD + "config-options:\n  - if variant == other: --b\n"
                  "    elif cross: --c\n    else: --a\n") == ref
    assert hashes(tmp_path, MOD + "config-options:\n  - if variant == other: --a\n    else: --b\n")[0] != ref[0]


def test_resolved_md5_order(tmp_path):
    #  the order of the keys of the file has no meaning: hooks, vars,
    #  functions and qualifiers in another order give the same build id
    base = BASE.replace("functions:\n", "vars:\n  B1: x\n  B2: y\n\nfunctions:\n  zz:\n    run: echo zz\n")
    mod = """\
plugin: mod

inherit:
  - from: base

vars:
  M1: a
  M2: b

functions:
  f1:
    run: echo 1
  f2:
    params: [X]
    run: echo $X

depends:
  common:
    - lib0
  _:
    - lib1

config: ../src/configure

env:
  - set-var MOD_ROOT $PREFIX
"""
    ref = hashes(tmp_path, mod, base)
    reordered = """\
plugin: mod

config: ../src/configure

functions:
  f2:
    run: echo $X
    params: [X]
  f1:
    run: echo 1

env:
  - set-var MOD_ROOT $PREFIX

depends:
  _:
    - lib1
  common:
    - lib0

vars:
  M2: b
  M1: a

inherit:
  - from: base
"""
    rbase = base.replace("vars:\n  B1: x\n  B2: y\n", "vars:\n  B2: y\n  B1: x\n")
    assert hashes(tmp_path, reordered, rbase) == ref
    #  a value changed: another build id
    assert hashes(tmp_path, reordered.replace("M1: a", "M1: c"), rbase)[0] != ref[0]


def test_resolved_md5_depends_order(tmp_path):
    #  the order of the dependencies does not count...
    mod = MOD + "depends:\n  - a\n  - b\n  - if variant == default: c\nbuild-depends: [x, y]\n"
    ref = hashes(tmp_path, mod)
    swapped = MOD + "depends:\n  - if variant == default: c\n  - b\n  - a\nbuild-depends: [y, x]\n"
    assert hashes(tmp_path, swapped) == ref
    assert hashes(tmp_path, mod.replace("  - b\n", "  - d\n"))[0] != ref[0]
    #  ... except with a local variable (its position counts)
    local = MOD + "depends:\n  - V = a\n  - $V\n  - b\n"
    assert hashes(tmp_path, MOD + "depends:\n  - b\n  - V = a\n  - $V\n")[0] != hashes(tmp_path, local)[0]


def test_resolved_md5_tests_hooks(tmp_path):
    #  the hooks not run by the build of the module (its testsuite, the
    #  command of scbi shell --run) are not part of its build id...
    ref = hashes(tmp_path, MOD)
    tests = MOD + """\
tests-depends: [t1, t2]
tests-env:
  - set-var MOD_TEST 1
pre-tests: echo before
tests: make check
post-tests: echo after
run: ./mod
"""
    assert hashes(tmp_path, tests)[0] == ref[0]
    for old, new in (("t1, t2", "t3"), ("MOD_TEST 1", "MOD_TEST 2"), ("echo before", "echo b"),
                     ("make check", "make test"), ("echo after", "echo a"), ("./mod", "./mod -v")):
        assert hashes(tmp_path, tests.replace(old, new))[0] == ref[0]
    #  ... the steps of the build are
    assert hashes(tmp_path, tests.replace("../src/configure", "../src/configure --x"))[0] != ref[0]
    assert hashes(tmp_path, tests + "pre-install: echo pre\n")[0] != ref[0]
