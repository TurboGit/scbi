import sys
from pathlib import Path

from harness import REPO, WINDOWS, _msys_path


def test(t):
    # The demos of the Python API (tools/scbi-*.py, scbi.api)

    #  Windows: the Python of the tests (python3 may be the one of MSYS2,
    #  without PyYAML), both given to bash in the MSYS2 form (not converted
    #  by t.set: bash runs them)
    if WINDOWS:
        t.env["PY"] = _msys_path(Path(sys.executable).as_posix())
        t.env["TOOLS"] = _msys_path((REPO / "tools").as_posix())
    else:
        t.set('PY', 'python3')
        t.set('TOOLS', str(REPO / "tools"))
    #  the fake OS: os@-mylualib gives two installed packages
    t.set('SCBI_OS_NAME', 'test')
    t.set('SCBI_TEST_PKGS', 'liblua5.2-0=5.2.4 liblua5.2-dev=5.2.5')
    #  a default ctest-dir function in an environment file, overridden by
    #  the plug-in ctestmod
    t.sh(r"""\
cat > scripts.d/.os-packages-t240.yaml <<'END'
packages:
  os@-mylualib:
    test: liblua5.2-0 liblua5.2-dev
END
cat > scripts.d/.env-ctest.yaml <<'END'
functions:
  ctest-dir:
    params: [DIR]
    run: echo $DIR
END
cat > scripts.d/ctestmod.yaml <<'END'
plugin: ctestmod
inherit: [lib1]
functions:
  ctest-dir:
    params: [DIR]
    run: echo $DIR/tests
END
""")

    # =============== settings (not the host nor the lists of the test root)
    t.runs('$PY $TOOLS/scbi-info.py -e ctest | grep -v -e "^host" -e "^plug-ins" -e "^plans"')

    t.clean_diff("""\
SCBI           : @VERSION@
OS             : test
discriminants  : default test

directories
  build        : <pwd>/.root/builds
  prefix       : <pwd>/.root/builds/install
  archives     : <pwd>/.root/.archives
  patches      : <pwd>/.root/.patches
  logs         : <pwd>/.root/builds/.logs
  plugins      : <pwd>/scripts.d
  plan         : -
  env-file     : <pwd>/scripts.d/.env-ctest.yaml
""")

    t.runs('$PY $TOOLS/scbi-info.py')
    t.grep('^plans .* ondeps ')

    # =============== a plug-in and its dependencies, OS ones included
    t.runs('$PY $TOOLS/scbi-deps.py ondeps')

    t.clean_diff("""\
plug-in   : ondeps (ondeps.yaml)
inherits  : -
variants  : 2
functions : -
plan      : ondeps/default:NONE

dependencies
  os@-mylualib             default  os       5.2.4 5.2.5  [liblua5.2-0 liblua5.2-dev]
  liblua5.2-dev            build    os       5.2.5  [liblua5.2-dev]
""")

    t.runs('$PY $TOOLS/scbi-deps.py ctestmod')
    t.grep('^inherits  : lib1$')
    t.grep('^functions : ctest-dir$')

    # =============== the closure, a variant/version set as on the command line
    t.runs('$PY $TOOLS/scbi-deps.py --closure allmods lib3/v1:2.0')

    t.clean_diff("""\
plug-in   : allmods (allmods.yaml)
inherits  : -
variants  : -
functions : allmods-test-dir
plan      : allmods/default:NONE

dependencies
  metaagg                  default  default  NONE
  test2                    default  default  NONE
  lib3                     build    v1       2.0

closure
  lib1/default:NONE <- metaagg (modules)
  libenv/default:NONE <- metaagg (modules)
  metaagg/default:NONE (meta) <- allmods (default)
  test2/default:NONE <- allmods (default)
  inhnat/native:NONE <- lib3 (default)
  lib3/v1:2.0 <- allmods (build)
  allmods/default:NONE <- @root (default)
""")

    # =============== a function of the plug-ins, default of the env file
    t.runs('$PY $TOOLS/scbi-call.py -e ctest --arg=B ctest-dir ctestmod lib1 allmods')

    t.clean_diff("""\
ctestmod: B/tests
lib1: B
allmods: B
""")

    #  without the environment file, only ctestmod has the function
    t.runs('$PY $TOOLS/scbi-call.py --arg=B ctest-dir')

    t.clean_diff("""\
ctestmod: B/tests
""")

    t.nruns('$PY $TOOLS/scbi-call.py ctest-dir nosuch')

    t.clean_diff("""\
nosuch: error: nosuch: no plug-in
""")

    # =============== a build plan
    t.runs('$PY $TOOLS/scbi-plan-walk.py --plan=ondeps')

    t.clean_diff("""\
plan: ondeps
  me                       default      BRANCH   v2

build order of me
  1. me (os) <- @root (default)
""")

    t.runs('$PY $TOOLS/scbi-plan-walk.py --plan=ondeps ondeps')

    t.clean_diff("""\
plan: ondeps
  me                       default      BRANCH   v2

build order of ondeps
  1. liblua5.2-0 (os) <- ondeps (default)
  2. liblua5.2-dev (os) <- ondeps (default), ondeps (build)
  3. ondeps/default:NONE <- @root (default)
""")
