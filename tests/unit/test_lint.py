"""scbi lint checks (scbi.plugin.lint): one case per check."""

import pytest

from scbi.plugin.lint import ERROR, WARNING, assigned, lint_text, referenced


def issues(text, name="p"):
    return [(i.level, i.where, i.message) for i in lint_text(name, text)]


def test_clean_plugin():
    text = """
plugin: p
vars: {MYVAR: x}
vcs: {proxy: none, options: none, protocol: git, url: /r/p.git}
depends: [lib1]
env:
  - add-to-var PATH $PREFIX/bin
  - set-var P_HOME $PREFIX
config: |
  ../src/configure --prefix=$PREFIX --host=$TARGET $MYVAR $P_HOME
  for f in a b:
      echo $f
  X = 1
  echo $X $SCBI_JOBS $PATH
archive:
  - default
  - none
  - cp
  - /store
  - p-$VERSION.tgz
out-of-tree: false
"""
    assert issues(text) == []


@pytest.mark.parametrize("text, expected", [
    ("confg: make\n", (ERROR, "confg", "unknown hook 'confg', did you mean 'config'?")),
    ("plugin: q\n", (ERROR, "plugin", "plugin name 'q' does not match the file name 'p'")),
    ("config: {common: make}\n", (ERROR, "config.common", "'common' is only allowed for cumulative hooks")),
    ("env: {cross: {cross: [set-var A b]}}\n", (ERROR, "env.cross.cross", "nested cross")),
    ("vcs: {proxy: none, options: none}\n", (ERROR, "vcs", "missing fields ['protocol', 'url']")),
    ("out-of-tree: maybe\n", (ERROR, "out-of-tree", "'maybe' is not one of true/false")),
    ("targets: mingw\n", (ERROR, "targets", "'mingw' matches no target triplet (*mingw* ?)")),
    ("aggregate: all\n", (ERROR, "aggregate", "'all' is not one of direct/recursive/no")),
    ("env: [frob-var A b]\n", (ERROR, "env", "unknown environment action 'frob-var'")),
    ("env: [mkdir $PREFIX/x]\n", (ERROR, "env", "unknown environment action 'mkdir' (renamed make-dir)")),
    ("env: [make-dir]\n", (ERROR, "env", "make-dir: an argument at least expected")),
    ("patches: [{'if ref ==': a.diff}]\n", None),
    ("depends: ['$(get-thing)']\n", None),
    ("config: [make]\n", (ERROR, "config", "a body in the command language (string) is expected")),
    ("replaces: p\n", (ERROR, "replaces", "p cannot replace itself")),
])
def test_errors(text, expected):
    found = issues(text)
    errors = [i for i in found if i[0] == ERROR]
    assert errors, found
    if expected:
        assert expected in errors


def test_targets():
    assert issues("targets: ['*mingw*', x86_64-linux-gnu]\n") == []


def test_all_problems_reported():
    text = "confg: make\nbuld: make\nconfig: {common: x, v1: '', cross: {common: y}}\n"
    found = issues(text)
    assert [i[1] for i in found if i[0] == ERROR] == ["confg", "buld", "config.common", "config.cross.common"]
    assert (WARNING, "config.v1", "defined but empty") in found


@pytest.mark.parametrize("text, expected", [
    ("config: echo $VERSION\n", "VERSION is a parameter of archive, not of config"),
    ("build: echo $KIND\n", "KIND is a parameter of patches, not of build"),
    ("build: echo $UNKNOWN\n", "variable UNKNOWN is not known in this hook"),
    ("depends: [$FOO]\n", "variable FOO is not known in this hook"),
    ("env: [set-var A $BAR]\n", "variable BAR is not known in this hook"),
    ("functions: {f: echo $NOPE}\n", "variable NOPE is not known in this hook"),
    ("install: ''\n", "defined but empty"),
    ("depends: []\n", "defined but empty"),
])
def test_warnings(text, expected):
    found = issues(text)
    assert [i for i in found if i[0] == ERROR] == []
    assert any(i[0] == WARNING and i[2] == expected for i in found), found


def test_not_reported():
    text = """
functions:
  helper: {params: [A], run: echo $A $PREFIX}
env: [set-var FROM_ENV x]
build: |
  echo '$NOT_EXPANDED' \\$ESCAPED $FROM_ENV  # $IN_COMMENT
  read -r L1 L2 < f; echo $L1 $L2 $log $1 $@ $? ${#ARR[@]}
  declare -a ARR=(); export E=1; echo ${E:-x}
version: echo $VERSION_OK
"""
    assert issues(text) == []


def test_yaml_errors():
    assert issues("a: [\n")[0][0] == ERROR
    assert issues("- a\n") == [(ERROR, "yaml", "a mapping is expected")]


def test_helpers():
    assert referenced("$A ${B} ${#C} \\$D $E1") == ["A", "B", "C", "E1"]
    assert assigned("A=1; local B C=2; read -r D E; for F in x; do :; done; X[1]=2") >= \
        {"A", "B", "C", "D", "E", "F", "X"}


def test_local_variables_and_if():
    text = """
config-options:
  _:
    - BT = get-build-type CMAKE Release
    - -DA=$(if $BT == Debug then ON else OFF)
    - -DB=$(uppercase $VARIANT)
    - -DC=$(format %04d $(calc 7 * 2))
env:
  - L = lowercase $VARIANT
  - set-var LIBNAME lib$L
"""
    assert issues(text) == []
    #  a syntax error of $(if ...) is reported
    bad = issues("config-options:\n  - -DA=$(if variant == x ON)\n")
    assert bad and bad[0][0] == ERROR


def test_build_target_hook():
    assert issues("build: make\nbuild-runtime: make rts\n") == []
    assert issues("build-env: [unset-var X]\nbuild-x-build-y: make\n")[0][0] == ERROR


def test_log_level():
    text = """
plugin: p
functions:
  f:
    run: log x f
build: |
  log 1 ok
  log $SCBI_JOBS from a variable
  if cross:
      log 0 bad
  write f:
      log 0 the text of a file
"""
    assert issues(text) == [(ERROR, "build", "line 4: log: level must be an integer >= 1"),
                            (ERROR, "function f", "line 1: log: level must be an integer >= 1")]


def test_builtin_options():
    #  the built-ins without options (refused when the hook runs)
    text = """
plugin: p
install: |
  make-dir a/b
  make-dir -p boot/bin
  for f in x y:
      copy -r $f dest
  delete -f old
"""
    assert issues(text) == [(ERROR, "install", "line 2: make-dir: no option supported: -p"),
                            (ERROR, "install", "line 4: copy: no option supported: -r"),
                            (ERROR, "install", "line 5: delete: no option supported: -f")]


def test_out_of_tree_in_meta_module():
    meta = "plugin: p\nmodules: [lib1]\nout-of-tree: false\n"
    assert issues(meta) == [(WARNING, "out-of-tree", "not used by a meta-module (no sources)")]
    #  with sources (a meta-module for some variants only): not flagged
    assert issues(meta + "vcs: {proxy: none, options: none, protocol: git, url: /r/p.git}\n") == []
    assert issues("plugin: p\nout-of-tree: false\n") == []


def test_environment_variables():
    text = """
plugin: p
build-env:
  - set-var LV 9
config-options:
  - -DVAR=${VAR}
  - -DLV=$LV
config: cmake $(config-options) ../src
"""
    assert issues(text) == [(WARNING, "config-options", "variable VAR is not known in this hook")]
    #  set by the environment file
    assert [(i.level, i.where, i.message) for i in lint_text("p", text, known=frozenset({"VAR"}))] == []


def test_unused_variables():
    text = """
plugin: p
functions:
  show:
    run: echo $FROMHOOK
config: |-
  CDEBUG = is-enabled cmake-debug
  OPTIONS =
  OPTIONS = config-options
  USED = a
  export EXPORTED = b
  FROMHOOK = c
  if exists(x):
      INNER = d
  for F in a b:
      echo ${USED:-x} $F
  show
  write out.txt:
      $OPTIONS
"""
    #  (the function reading a variable of its caller is reported as
    #  using an unknown variable)
    assert issues(text) == [(WARNING, "config", "line 1: variable CDEBUG is set but never used"),
                            (WARNING, "config", "line 8: variable INNER is set but never used"),
                            (WARNING, "function show", "variable FROMHOOK is not known in this hook")]
    #  in a function too
    text = "plugin: p\nfunctions:\n  f:\n    run: |-\n      X = 1\n      echo x\n"
    assert issues(text) == [(WARNING, "function f", "line 1: variable X is set but never used")]


def test_dependency_vars(tmp_path):
    from scbi.plugin.lint import dependency_vars

    files = {
        "a": "plugin: a\nenv:\n  - set-var A 1\n  - if cross: add-to-var A_CROSS x\nbuild-env:\n  - set-var A_BUILD 1\n"
             "depends:\n  - b/v:1\n  - os@-zlib\n  - $DYN\n",
        "b": "plugin: b\nenv:\n  _: [set-var B 1]\n  v: [prepend-to-var B_V x]\ndepends: [a, missing]\n"
             "with-variants:\n  native:\n    packages: [gcc]\n    env: [set-var B_NATIVE /p]\n",
        "p": "plugin: p\nvars: {PV: x}\ntests-env: [set-var PT 1]\n",
    }
    for n, text in files.items():
        (tmp_path / f"{n}.yaml").write_text(text)
    find = lambda n: tmp_path / f"{n}.yaml" if (tmp_path / f"{n}.yaml").is_file() else None
    data = {"plugin": "m", "inherit": [{"from": "p"}], "build-depends": {"common": ["a"]}}
    #  env of the dependencies (recursively, cycle a <-> b, all qualifiers
    #  and guards, the env of the with-variants), not their build-env; vars
    #  and env hooks of the parents
    assert dependency_vars("m", data, find) == {"A", "A_CROSS", "B", "B_V", "B_NATIVE", "PV", "PT"}


def test_positions():
    #  the line and column (1-based) of each issue in the file: the key of
    #  the hook, the variable, the line of a command body
    text = """plugin: p

functions:
  f:
    run: |-
      X = 1
      echo x

config-options:
  common:
    - -DA=$NOPE

config: |-
  CDEBUG = is-enabled cmake-debug
  echo $VERSION
  log 0 bad

out-of-tre: true
build:
"""
    lines = text.splitlines()
    found = {(i.line, i.column): lines[i.line - 1][i.column - 1:].split()[0] for i in lint_text("p", text)}
    assert found == {(11, 11): "$NOPE", (15, 8): "$VERSION", (16, 3): "log", (14, 3): "CDEBUG",
                     (18, 1): "out-of-tre:", (19, 1): "build:", (6, 7): "X"}
    #  YAML error: its own position
    [issue] = lint_text("p", "a: [\n")
    assert (issue.where, issue.line, issue.column) == ("yaml", 2, 1)


def test_write_blocks():
    #  no expansion in write-raw / append-raw: $NAME is not a variable;
    #  in a write block the quotes are literal (an apostrophe does not hide
    #  the next lines)
    text = """
plugin: p
build: |-
  write-raw run.sh:
      #!/bin/sh
      echo "$HOME $RAWVAR"
  append-raw run.sh:
      exit $STATUS_RAW
  write README:
      don't use $UNKNOWN1
  echo $UNKNOWN2
"""
    assert issues(text) == [(WARNING, "build", "variable UNKNOWN1 is not known in this hook"),
                            (WARNING, "build", "variable UNKNOWN2 is not known in this hook")]
    #  a variable only written in a raw block is not read
    text = "plugin: p\nbuild: |-\n  X = 1\n  write-raw f:\n      $X\n"
    assert issues(text) == [(WARNING, "build", "line 1: variable X is set but never used")]


def test_cp_rm_could_be_builtins():
    text = """\
plugin: p
build: |
  cp a b
  rm -rf x
  rm -f y && cp -R d e
  cp -a a b
  rm x | cat
  rm -i z
  cp a > log
  if cross:
      rm z
  rsync -a --delete src/. install
  rsync -az ../src/* $PREFIX
  rsync -aH a b
  rsync -a --link-dest=x a b
  sed -i 's/a/b/' f1 f2
  sed -i -e s/a/b/ -e s/c/d/ f
  sed -n p f
  mkdir -p a/b c
  mkdir d
  mkdir -m 700 e
  ln -s a b
  ln -sfn ../a b
  ln a b
  ln -s a b c
"""
    msg = "could be the built-in {} (restricted to the sandbox)"
    assert issues(text) == [(WARNING, "build", f"line 1: cp {msg.format('copy')}"),
                            (WARNING, "build", f"line 2: rm {msg.format('delete-tree')}"),
                            (WARNING, "build", f"line 3: rm {msg.format('delete')}"),
                            (WARNING, "build", f"line 3: cp {msg.format('copy')}"),
                            (WARNING, "build", f"line 9: rm {msg.format('delete')}"),
                            (WARNING, "build", f"line 10: rsync {msg.format('sync-tree')}"),
                            (WARNING, "build", f"line 11: rsync {msg.format('sync-tree')}"),
                            (WARNING, "build", f"line 14: sed {msg.format('edit-file')}"),
                            (WARNING, "build", f"line 15: sed {msg.format('edit-file')}"),
                            (WARNING, "build", f"line 17: mkdir {msg.format('make-dir')}"),
                            (WARNING, "build", f"line 18: mkdir {msg.format('make-dir')}"),
                            (WARNING, "build", f"line 20: ln {msg.format('link-dir')}"),
                            (WARNING, "build", f"line 21: ln {msg.format('link-dir')}"),
                            (WARNING, "build", f"line 23: ln {msg.format('link-dir')}")]


def test_inherit_functions(tmp_path):
    #  the functions of an inheritance are functions of the parent (its own
    #  or inherited by name), its custom hooks are hooks
    (tmp_path / "a.yaml").write_text("plugin: a\nfunctions:\n  f: {run: echo f}\n")
    (tmp_path / "b.yaml").write_text("plugin: b\ninherit:\n  - from: a\n    functions: [f]\n")

    def find(name):
        path = tmp_path / f"{name}.yaml"
        return path if path.is_file() else None

    def found(text):
        return [(i.level, i.where, i.message) for i in lint_text("p", text, find=find)]

    assert found("inherit:\n  - from: b\n    functions: [f]\n") == []
    assert found("inherit:\n  - from: a\n    functions: [g]\n") == [
        (ERROR, "inherit", "inherit from a: no function g")]
    assert found("inherit:\n  - from: a\n    custom-hooks: [f, install]\n") == [
        (ERROR, "inherit", "inherit from a: custom hook f is a function, use functions:")]
    #  the parent not found: only the custom hooks are checked
    assert found("inherit:\n  - from: z\n    custom-hooks: [f]\n    functions: [g]\n") == [
        (ERROR, "inherit", "inherit from z: custom hook f is not a hook")]


@pytest.mark.parametrize("text, expected", [
    ("depends: [lib1, lib2, lib1]\n", [(WARNING, "depends", "lib1 is listed twice")]),
    ("modules: [a, 'a/gui']\n", [(WARNING, "modules", "a is listed twice (a, a/gui)")]),
    ("build-depends: [lib1, host@lib1]\n", []),
    ("tests-depends: [lib1, $(echo lib1)]\n", []),
    ("depends:\n  - lib1\n  - if variant == gui: lib1\n", []),
    #  common is used with the other qualifiers, not with native
    ("depends:\n  common: [lib1]\n  gui: [lib1, gtk]\n  native: [lib1]\n",
     [(WARNING, "depends.gui", "lib1 is also in common")]),
    #  in all the variants
    ("depends:\n  default: [lib1, a]\n  gui: [lib1, b]\n",
     [(WARNING, "depends", "lib1 is in all the variants (default, gui): add a common hook with it")]),
    ("depends:\n  common: [z]\n  default: [lib1, a]\n  gui: [lib1, b]\n",
     [(WARNING, "depends", "lib1 is in all the variants (default, gui): move it to common")]),
    ("depends:\n  default: ['lib1:1.0']\n  gui: ['lib1:2.0']\n", []),
    #  _ is also the hook of native when it has none: not moved
    ("depends:\n  _: [lib1]\n  gui: [lib1]\n", []),
    ("depends:\n  _: [lib1]\n  gui: [lib1]\n  native: [os@-lib1]\n",
     [(WARNING, "depends", "lib1 is in all the variants (_, gui): add a common hook with it")]),
    #  the cross hooks on their own
    ("depends:\n  gui: [w]\n  cross:\n    gui: [w, w]\n    _: [x, x]\n",
     [(WARNING, "depends.cross.gui", "w is listed twice"), (WARNING, "depends.cross._", "x is listed twice")]),
    ("depends:\n  gui: [a]\n  cross: [w, w]\n", [(WARNING, "depends.cross", "w is listed twice")]),
])
def test_duplicates(text, expected):
    found = [i for i in issues(text)
             if any(s in i[2] for s in ("twice", "also in common", "all the variants"))]
    assert found == expected


NOT_NEEDED = "is also in depends, used by the {} too: not needed here"
BUILD, TESTS = NOT_NEEDED.format("build"), NOT_NEEDED.format("tests")


@pytest.mark.parametrize("text, expected", [
    ("depends: [a, b]\nbuild-depends: [a, c]\n", [("build-depends", f"a {BUILD}")]),
    ("depends: [a]\ntests-depends: ['a:2.0']\n", [("tests-depends", f"a {TESTS}")]),
    #  needed by the build and by the tests: two different needs
    ("build-depends: [a]\ntests-depends: [a]\n", []),
    #  the package of the host and the one of the target; the tests use the
    #  ones of the target, as depends
    ("depends: [os@-a]\nbuild-depends: [os@-a]\n", []),
    ("depends: [os@-a]\ntests-depends: [os@-a]\n", [("tests-depends", f"os@-a {TESTS}")]),
    #  other builds of the module
    ("depends: [a]\nbuild-depends: [host@a]\n", []),
    ("depends: [a/shared]\nbuild-depends: [a/static]\n", []),
    #  a guarded item, a computed name
    ("depends:\n  - if variant == gui: a\nbuild-depends: [a]\n", []),
    ("depends: [a]\nbuild-depends:\n  - if variant == gui: a\n", []),
    #  the version hook has the environment of build-depends only
    ("depends: [a]\nbuild-depends: [a]\nversion: a --version\n", []),
    #  the qualifiers: only when always used together
    ("depends:\n  common: [a]\nbuild-depends:\n  gui: [a]\n", [("build-depends.gui", f"a {BUILD}")]),
    ("depends:\n  gui: [a]\nbuild-depends:\n  gui: [a]\n", [("build-depends.gui", f"a {BUILD}")]),
    ("depends:\n  gui: [a]\nbuild-depends:\n  common: [a]\n", []),
    ("depends:\n  default: [a]\nbuild-depends:\n  _: [a]\n", []),
    ("depends: [a]\nbuild-depends:\n  gui: [a]\n", [("build-depends.gui", f"a {BUILD}")]),
    ("depends:\n  _: [a]\n  gui: [b]\nbuild-depends: [a]\n", []),
    ("depends:\n  _: [a]\n  gui: [b]\nbuild-depends:\n  _: [a]\n  gui: [c]\n",
     [("build-depends._", f"a {BUILD}")]),
    ("depends:\n  native: [a]\nbuild-depends: [a]\n", []),
    #  a cross hook replaces the hook of the same qualifier
    ("depends:\n  _: [a]\n  cross: [b]\nbuild-depends: [a]\n", []),
    ("depends:\n  _: [a]\n  cross: [b]\nbuild-depends:\n  _: [a]\n  cross: [c]\n",
     [("build-depends._", f"a {BUILD}")]),
    ("depends: [a]\nbuild-depends:\n  cross: [a]\n", [("build-depends.cross", f"a {BUILD}")]),
])
def test_also_in_depends(text, expected):
    assert [(w, m) for _, w, m in issues(text) if "also in depends" in m] == expected


def test_also_in_depends_package(tmp_path):
    #  not a plug-in: a package of the distribution, of the host in
    #  build-depends and of the target in depends
    (tmp_path / "a.yaml").write_text("plugin: a\n")

    def find(name):
        path = tmp_path / f"{name}.yaml"
        return path if path.is_file() else None

    text = "depends: [a, liba-dev]\nbuild-depends: [a, liba-dev]\n"
    assert [i.message for i in lint_text("p", text, find=find) if "also in depends" in i.message] == [f"a {BUILD}"]


def test_former_records():
    #  the files of the sandbox replaced by state.yaml
    text = """
plugin: p
build: |
  S = output cat ../source-id
  #  see $SCBI_BDIR/x/source-ref
  format-line %s $SCBI_BDIR/lib/source-ref
  echo $(build-info source-id) src/build-id.c
"""
    end = "this file of the sandbox no longer exists, use build-info or source-refs"
    assert [i for i in issues(text) if "sandbox" in i[2]] == [
        (WARNING, "build", f"line 1: source-id: {end}"), (WARNING, "build", f"line 3: source-ref: {end}")]
