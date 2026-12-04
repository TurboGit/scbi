"""Test the scope of plug-in and environment functions and variables.

A name used in a hook of a module is looked for in its plug-in (and the
ones it inherits), then in the meta-modules aggregating it (the innermost
first; a direct aggregate covers its modules, a recursive one their
dependencies too), then in the environment file.
"""

#  the lines printed by the hooks of the tests below, sorted
HOOK_LINES = " 2>&1 | grep -E ' (fn$|var )' | sort"

#  the modules built and their trigger, one line each (no trigger: up to
#  date)
SUMMARY = (" 2>&1 | awk '/: Building /{m=$5\" \"$6} /: trigger: /{t=$0; sub(/.*trigger: /,\"\",t)}"
           " /: End Building /{print m\": \"(t==\"\"?\"-\":t); t=\"\"}'")


def plugin(t, name, text):
    """Write the plug-in ``name`` of the copy of the test root."""
    t.sh(f"""cat > scripts.d/{name}.yaml <<'XEOF'
{text}XEOF""")


def test_plugin_function_scope(t):
    """Functions of a plug-in are local to it."""
    plugin(t, "a", """\
functions:
  do-something:
    run: echo a
wrapup:
  do-something
""")
    plugin(t, "b", """\
functions:
  do-something:
    run: echo b
wrapup:
  do-something
""")
    t.runs("./scbi --log:yes -f b a")
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Building b [default] (n/a)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : trigger: forced
xxxx/xx/xx xx:xx:xx : wrapup starting
b
xxxx/xx/xx xx:xx:xx : wrapup completed
xxxx/xx/xx xx:xx:xx : End Building b [default] (n/a)

xxxx/xx/xx xx:xx:xx : Building a [default] (n/a)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : trigger: forced
xxxx/xx/xx xx:xx:xx : wrapup starting
a
xxxx/xx/xx xx:xx:xx : wrapup completed
xxxx/xx/xx xx:xx:xx : End Building a [default] (n/a)
""")


def test_env_function_scope(t):
    """Functions of an environment file are global, but can be overridden."""
    t.sh("""cat > scripts.d/.env-glob.yaml <<'XEOF'
functions:
  do-something:
    run: echo global
XEOF""")
    plugin(t, "c", """\
wrapup:
  do-something
""")
    plugin(t, "d", """\
functions:
  do-something:
    run: echo local
wrapup:
  do-something
""")
    t.runs("./scbi --log:yes -f --env=glob d c")
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Building d [default] (n/a)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : trigger: forced
xxxx/xx/xx xx:xx:xx : wrapup starting
local
xxxx/xx/xx xx:xx:xx : wrapup completed
xxxx/xx/xx xx:xx:xx : End Building d [default] (n/a)

xxxx/xx/xx xx:xx:xx : Building c [default] (n/a)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : trigger: forced
xxxx/xx/xx xx:xx:xx : wrapup starting
global
xxxx/xx/xx xx:xx:xx : wrapup completed
xxxx/xx/xx xx:xx:xx : End Building c [default] (n/a)
""")


def meta_plugins(t, mode):
    """An environment file, the meta-module ``meta`` (aggregate ``mode``)
    of m1 and m2, m2 depending on m3, and m0 out of the meta-module; all
    print the function do-something and the variable WHO they see."""
    t.sh("""cat > scripts.d/.env-glob.yaml <<'XEOF'
vars:
  WHO: env
functions:
  do-something:
    run: echo "env fn"
XEOF""")
    plugin(t, "meta", f"""\
modules:
  - m1
  - m2
aggregate: {mode}
vars:
  WHO: meta
functions:
  do-something:
    run: echo "meta fn"
""")
    plugin(t, "m1", """\
vars:
  WHO: m1
functions:
  do-something:
    run: echo "m1 fn"
wrapup: |
  do-something
  echo "m1 var $WHO"
""")
    for m, deps in (("m0", ""), ("m2", "depends:\n  - m3\n"), ("m3", "")):
        plugin(t, m, f"""\
{deps}wrapup: |
  do-something
  echo "{m} var $WHO"
""")


def test_meta_direct_scope(t):
    """The modules of a direct aggregate see the functions and variables
    of the meta-module, not their dependencies."""
    meta_plugins(t, "direct")
    t.runs("./scbi --log:yes -d -f --env=glob m0 meta" + HOOK_LINES)
    t.clean_diff("""\
env fn
env fn
m0 var env
m1 fn
m1 var m1
m2 var meta
m3 var env
meta fn
""")


def test_meta_recursive_scope(t):
    """A recursive aggregate covers the dependencies of its modules."""
    meta_plugins(t, "recursive")
    t.runs("./scbi --log:yes -d -f --env=glob m0 meta" + HOOK_LINES)
    t.clean_diff("""\
env fn
m0 var env
m1 fn
m1 var m1
m2 var meta
m3 var meta
meta fn
meta fn
""")

    # the same in a parallel build
    t.runs("./scbi --log:yes --parallel -d -f --env=glob m0 meta" + HOOK_LINES)
    t.clean_diff("""\
env fn
m0 var env
m1 fn
m1 var m1
m2 var meta
m3 var meta
meta fn
meta fn
""")


def test_meta_no_aggregate_scope(t):
    """The modules of a meta-module which does not aggregate them do not
    see its functions and variables."""
    meta_plugins(t, "no")
    t.runs("./scbi --log:yes -d -f --env=glob meta" + HOOK_LINES)
    t.clean_diff("""\
env fn
env fn
m1 fn
m1 var m1
m2 var env
m3 var env
""")


def test_meta_nested_scope(t):
    """Nested aggregates: the innermost meta-module first."""
    plugin(t, "outer", """\
modules:
  - inner
  - m5
aggregate: direct
vars:
  WHO: outer
  OUT: outer
functions:
  fn-x:
    run: echo "outer x fn"
  fn-y:
    run: echo "outer y fn"
""")
    plugin(t, "inner", """\
modules:
  - m4
aggregate: direct
vars:
  WHO: inner
functions:
  fn-y:
    run: echo "inner y fn"
""")
    for m in ("m4", "m5"):
        plugin(t, m, f"""\
wrapup: |
  fn-x
  fn-y
  echo "{m} var $WHO $OUT"
""")
    t.runs("./scbi --log:yes -d -f outer" + HOOK_LINES)
    t.clean_diff("""\
inner y fn
m4 var inner outer
m5 var outer outer
outer x fn
outer x fn
outer y fn
""")


def test_meta_build_id(t):
    """The functions and variables of a meta-module are in the build id of
    the modules it aggregates which use them."""
    meta_plugins(t, "direct")
    t.runs("./scbi -d --env=glob meta" + SUMMARY)
    t.clean_diff("""\
m1 [default]: not yet built
m3 [default]: not yet built
m2 [default]: not yet built
""")

    # m2 uses the function of the meta-module, m1 its own one, m3 the one of
    # the environment
    t.sh("sed -i 's/meta fn/meta fn 2/' scripts.d/meta.yaml")
    t.runs("./scbi -d --env=glob meta" + SUMMARY)
    t.clean_diff("""\
m1 [default]: -
m3 [default]: -
m2 [default]: build not up-to-date
""")

    # the same for a variable
    t.sh("sed -i 's/WHO: meta/WHO: meta2/' scripts.d/meta.yaml")
    t.runs("./scbi -d --env=glob meta" + SUMMARY)
    t.clean_diff("""\
m1 [default]: -
m3 [default]: -
m2 [default]: build not up-to-date
""")

    # No rebuild when changing the meta-module itself
    t.sh("sed -i 's/- m1/- m2/' scripts.d/meta.yaml")
    t.runs("./scbi -d --env=glob meta" + SUMMARY)
    t.clean_diff("""\
m3 [default]: -
m2 [default]: -
""")
