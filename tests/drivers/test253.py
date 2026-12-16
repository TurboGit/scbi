def test(t):
    #  Module replacement: replaces (plug-ins) and @replace (plans)

    #  the plug-ins replacing modules, only in the plug-ins of this test
    for name, base in (("lib", "LIB"), ("tool", "TOOL")):
        t.sh(f"""cat > scripts.d/re-{name}.yaml <<'EOF'
plugin: re-{name}

replaces: rs-{name}

inherit:
  - from: rs-{name}

config: echo {base} private
EOF""")

    #  the replacements of the plug-ins re-lib (rs-lib) and re-tool
    #  (rs-tool): in the dependencies of all the modules (re-lib inherits
    #  the build-depends rs-tool of rs-lib: re-tool), in the modules of
    #  the meta-modules
    t.runs('./scbi show --depends:full --filter:all rs-bundle')
    t.clean_diff("""\
re-lib
re-tool
rs-app
rs-bundle
""")

    #  re-lib gets the reference of rs-lib in the plan
    t.runs('./scbi show --plan=rp --depends:full --filter:all rs-bundle')
    t.clean_diff("""\
re-lib:2.0
re-tool
rs-app
rs-bundle
""")

    #  @replace rs-lib use rs-lib: no replacement
    t.runs('./scbi show --plan=rp-off --depends:full --filter:all rs-bundle')
    t.clean_diff("""\
re-tool
rs-app
rs-bundle
rs-lib:2.0
""")

    #  a replaced module on the command line: no replacement at all in
    #  the run, its dependencies included
    t.runs('./scbi --plan=rp --deps rs-lib')
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : rs-lib is replaced by re-lib: replacements disabled

xxxx/xx/xx xx:xx:xx : Building rs-tool [default] (n/a)
xxxx/xx/xx xx:xx:xx : needed by:
xxxx/xx/xx xx:xx:xx :   ↳ rs-lib/fast
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : trigger: not yet built
xxxx/xx/xx xx:xx:xx : config starting
xxxx/xx/xx xx:xx:xx : config completed
xxxx/xx/xx xx:xx:xx : End Building rs-tool [default] (n/a)

xxxx/xx/xx xx:xx:xx : Building rs-lib [fast] (2.0)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : trigger: not yet built
xxxx/xx/xx xx:xx:xx : config [fast] starting
xxxx/xx/xx xx:xx:xx : config [fast] completed
xxxx/xx/xx xx:xx:xx : End Building rs-lib [fast] (2.0)
""")
    t.runs('./scbi show --depends:full --filter:all rs-lib rs-bundle')
    t.clean_diff("""\
rs-app
rs-bundle
rs-lib
rs-tool
""")

    #  not replaced when the plan disables it: the replacements kept
    t.runs('./scbi show --plan=rp-off --depends:full --filter:all rs-lib')
    t.clean_diff("""\
re-tool
rs-lib:2.0
""")

    #  without the replaces of the plug-ins: no replacement, or the ones
    #  of a wildcard (@replace rs-* use re-*)
    t.sh('sed -i "/^replaces:/d" scripts.d/re-lib.yaml scripts.d/re-tool.yaml')
    t.runs('./scbi show --plan=rp --depends:full --filter:all rs-bundle')
    t.clean_diff("""\
rs-app
rs-bundle
rs-lib:2.0
rs-tool
""")
    t.runs('./scbi show --plan=rp-glob --depends:full --filter:all rs-bundle')
    t.clean_diff("""\
re-lib:2.0
re-tool
rs-app
rs-bundle
""")

    #  the plan cache: the plug-ins replacing a module installed since the
    #  last build are used
    t.runs('./scbi --plan=rp --deps rs-app')
    t.sh('cp $TEST_OUTPUT build.out')
    t.runs('grep -E " : Building | cached " build.out')
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Building rs-tool [default] (n/a)
xxxx/xx/xx xx:xx:xx : Building rs-lib [fast] (2.0)
xxxx/xx/xx xx:xx:xx : Building rs-app [default] (n/a)
""")
    t.sh('sed -i "2a replaces: rs-lib" scripts.d/re-lib.yaml')
    t.sh('sed -i "2a replaces: rs-tool" scripts.d/re-tool.yaml')
    t.runs('./scbi --plan=rp --deps rs-app')
    t.sh('cp $TEST_OUTPUT build.out')
    t.runs('grep -E " : Building | cached " build.out')
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Using cached module plan (xxxxxxxxxxxxxxxxxxxx)
xxxx/xx/xx xx:xx:xx : Building re-tool [default] (n/a)
xxxx/xx/xx xx:xx:xx : Building re-lib [fast] (2.0)
xxxx/xx/xx xx:xx:xx : Building rs-app [default] (n/a)
""")

    #  the aliases of a cached plan (a plan without modules: no message)
    t.runs('./scbi --plan=ma2 --deps malias')
    t.runs('./scbi --plan=ma2 --deps malias')
    t.sh('cp $TEST_OUTPUT build.out')
    t.runs('grep -E " : Building | cached " build.out')
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Building one [default] (n/a)
xxxx/xx/xx xx:xx:xx : Building four [default] (n/a)
xxxx/xx/xx xx:xx:xx : Building malias [default] (n/a)
""")

    #  the freeze gives the replacements in effect
    #  (without the "os:" line of the host)
    t.set('TODAY', '2026-01-01')
    t.runs('./scbi show --plan=rp --freeze rs-bundle')
    t.set('TODAY', '')
    t.sh('cp $TEST_OUTPUT freeze.out')
    t.runs("grep -v '^# os:' freeze.out")
    t.clean_diff("""\
# Build plan frozen by scbi show --freeze
# date: 2026-01-01
# plan: rp
# target: x86_64-linux-gnu
# modules: rs-bundle

@replace rs-lib use re-lib
@replace rs-tool use re-tool

# re-tool: no sources
re-tool
# re-lib: no sources
re-lib/fast:2.0
# rs-app: no sources
rs-app
# rs-bundle: meta-module
rs-bundle
""")

    #  only the replacements used by the build
    t.runs('./scbi show --freeze rs-app | grep @replace')
    t.clean_diff("""\
@replace rs-lib use re-lib
@replace rs-tool use re-tool
""")
    t.runs('./scbi show --freeze rs-lib | grep -c @replace || true')
    t.clean_diff("""\
0
""")
    t.runs('./scbi show --freeze one | grep -c @replace || true')
    t.clean_diff("""\
0
""")

    #  a parallel build
    t.runs('./scbi --plan=rp --parallel=2 --deps purge@re-lib rs-bundle')
    t.sh('cp $TEST_OUTPUT build.out')
    t.runs('grep -E " : (Building|Metamodule) " build.out | cut -d: -f4- | sort')
    t.clean_diff("""\
 Building re-lib [fast] (2.0)
 Building re-tool [default] (n/a)
 Building rs-app [default] (n/a)
 Metamodule rs-bundle [default] setup
 Metamodule rs-bundle [default] wrapup
""")
    #  re-lib purged (built before)
    t.runs('sed -n "/Building re-lib/,/End Building re-lib/p" build.out | grep trigger')
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : trigger: not yet built
""")

    #  a parallel build with the replacements disabled: also in the
    #  workers
    t.runs('./scbi --plan=rp --parallel=2 --deps purge@rs-lib')
    t.sh('cp $TEST_OUTPUT build.out')
    t.runs('grep -E " : Building " build.out | cut -d: -f4- | sort')
    t.clean_diff("""\
 Building rs-lib [fast] (2.0)
 Building rs-tool [default] (n/a)
""")

    #  errors: a module replaced by two plug-ins (unless the plan chooses
    #  one), a cycle, a wrong @replace
    t.sh('sed "s/re-lib/re-lib2/" scripts.d/re-lib.yaml > scripts.d/re-lib2.yaml')
    t.nruns('./scbi show --depends rs-app')
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : build (FAILED) rs-lib is replaced by several plug-ins (re-lib, re-lib2): \
choose one with @replace rs-lib use <plug-in> in the build plan
""")
    t.runs('./scbi show --plan=rp-pick --depends rs-app')
    t.clean_diff("""\
re-lib
""")
    t.sh('rm scripts.d/re-lib2.yaml')
    t.nruns('./scbi show --plan=rp-cycle --depends rs-app')
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : build (FAILED) replacement cycle: re-lib -> rs-lib -> re-lib
""")
    t.nruns('./scbi show --plan=rp-bad --depends rs-app')
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : build (FAILED) @replace rs-* use re-lib: a single * on both sides is expected
""")

    #  a plug-in replacing a module it depends on (a wrapper): the module
    #  is not replaced in the hooks of the plug-in
    t.sh("""cat > scripts.d/re-app.yaml <<'EOF'
plugin: re-app

replaces: rs-app

depends:
  - rs-app
EOF""")
    t.runs('./scbi show --depends:full --filter:all rs-bundle')
    t.clean_diff("""\
re-app
re-lib
re-tool
rs-app
rs-bundle
""")
