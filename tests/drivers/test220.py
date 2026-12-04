def test(t):
    # scbi show --rdepends: the reverse dependencies in the build plan (the
    # dependency graph), with versions and kinds of dependency.

    t.sh("""\
cat > scripts.d/rdlib.yaml <<'END'
plugin: rdlib

config:
  _: echo
  alt: echo alt
END
cat > scripts.d/rda.yaml <<'END'
plugin: rda

depends:
  - rdlib
END
cat > scripts.d/rdb.yaml <<'END'
plugin: rdb

build-depends:
  - rdlib
tests-depends:
  - rdlib
END
cat > scripts.d/rdc.yaml <<'END'
plugin: rdc

depends:
  - rda
  - libaws-dev
END
cat > scripts.d/rdd.yaml <<'END'
plugin: rdd

tests-depends:
  - rdlib
END
cat > scripts.d/rdtop.yaml <<'END'
plugin: rdtop

depends:
  - rda
  - rdb
  - rdc
  - rdd
END
cat > scripts.d/rde.yaml <<'END'
plugin: rde

depends:
  - rdd
END
cat > scripts.d/rdmeta.yaml <<'END'
plugin: rdmeta

modules:
  - rdlib
END
cat > scripts.d/.plan-rd <<'END'
rdtop
rde
rdmeta
rdlib:v1
rda:v2
@for rdb use rdlib/alt:v3
END
""")

    # echo ========== direct (default), all variants of rdlib
    t.runs('./scbi --plan=rd show --rdepends rdlib')

    t.clean_diff("""\
rda:v2
rdb (build, test)
rdd (test)
rdmeta (modules)
""")

    t.runs('./scbi --plan=rd show --rdepends:direct rdlib')

    t.clean_diff("""\
rda:v2
rdb (build, test)
rdd (test)
rdmeta (modules)
""")

    # echo ========== a variant, a version
    t.runs('./scbi --plan=rd show --rdepends rdlib/alt')

    t.clean_diff("""\
rdb (build, test)
""")

    t.runs('./scbi --plan=rd show --rdepends rdlib:v1')

    t.clean_diff("""\
rda:v2
rdd (test)
rdmeta (modules)
""")

    t.runs('./scbi --plan=rd show --rdepends rdlib:v2')
    t.ngrep("rd")

    # echo ========== full: not through the tests-depends (rdd, not rde)
    t.runs('./scbi --plan=rd show --rdepends:full rdlib')

    t.clean_diff("""\
rda:v2
rdb (build, test)
rdc
rdd (test)
rdmeta (modules)
rdtop
""")

    # echo ========== several parents (rdtop, rdc), no version
    t.runs('./scbi --plan=rd show --rdepends --no-version rda')

    t.clean_diff("""\
rdc
rdtop
""")

    # echo ========== an OS package
    t.runs('./scbi --plan=rd show --rdepends:full libaws-dev')

    t.clean_diff("""\
rdc
rdtop
""")

    # echo ========== the plug-ins, not the plan
    t.runs('./scbi --plan=rd show --rdepends:plugins rdlib')

    t.clean_diff("""\
rda
rdb (build)
rdb (test)
rdd (test)
rdmeta (modules)
""")

    t.runs('./scbi --plan=rd show --rdepends:plugins --rdepends:full rdlib')

    t.clean_diff("""\
rda
rdb (build)
rdb (test)
rdc
rdd (test)
rdmeta (modules)
rdtop
""")

    # echo ========== no plan: the modules of the plug-ins directory
    t.runs('./scbi show --rdepends rdlib')

    t.clean_diff("""\
rda
rdb (build, test)
rdd (test)
rdmeta (modules)
""")

    # echo ========== the graph has the edges of all the parents
    t.runs("./scbi --plan=rd show --json rdtop | python3 -c 'import json,sys; "
           "print([m[\"depends\"] for m in json.load(sys.stdin)[\"modules\"] if m[\"id\"] == \"rdc\"])'")

    t.clean_diff("""\
[[{'id': 'rda', 'kind': 'default'}, {'id': 'os:libaws-dev', 'kind': 'default'}]]
""")
