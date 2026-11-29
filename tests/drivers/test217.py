#  the modules built and their trigger, one line each (no trigger: up to
#  date)
SUMMARY = (" 2>&1 | awk '/: Building /{m=$5\" \"$6} /: trigger: /{t=$0; sub(/.*trigger: /,\"\",t)}"
           " /: End Building /{print m\": \"(t==\"\"?\"-\":t); t=\"\"} /: Purging /{print \"purge \"$5}'")


def test(t):
    # force@<module>: only this module built even when up to date

    t.runs('./scbi --no-patch --deps dep1' + SUMMARY)
    t.clean_diff("""\
lib1 [default]: not yet built
dep1 [default]: not yet built
""")

    # the dependency only: lib1 built again, dep1 up to date (lib1 has the
    # same build id)
    t.runs('./scbi --no-patch --deps force@lib1 dep1' + SUMMARY)
    t.clean_diff("""\
lib1 [default]: forced
dep1 [default]: -
""")

    # the force@ module reached as a dependency first
    t.runs('./scbi --no-patch --deps dep1 force@lib1' + SUMMARY)
    t.clean_diff("""\
lib1 [default]: forced
dep1 [default]: -
""")

    # the module of the command line only
    t.runs('./scbi --no-patch --deps force@dep1' + SUMMARY)
    t.clean_diff("""\
lib1 [default]: -
dep1 [default]: forced
""")

    # with purge@ (in any order): purged and built
    for prefixes in ('purge@force@', 'force@purge@'):
        t.runs(f'./scbi --no-patch --deps {prefixes}lib1 dep1' + SUMMARY)
        t.clean_diff("""\
purge lib1
lib1 [default]: forced
dep1 [default]: -
""")

    # a parallel build: the workers know the force@ modules
    t.runs('./scbi --parallel --no-patch --deps force@lib1 dep1')
    t.ngrep('the build was sequential')
    t.runs('./scbi --parallel --no-patch --deps force@lib1 dep1' + SUMMARY)
    t.clean_diff("""\
lib1 [default]: forced
dep1 [default]: -
""")

    # a variant (dep1 built with it): only this one forced
    t.runs('./scbi --no-patch --deps lib1/other dep1')
    t.runs('./scbi --no-patch --deps force@lib1/other dep1' + SUMMARY)
    t.clean_diff("""\
lib1 [other]: forced
dep1 [default]: -
""")
    t.runs('./scbi --no-patch --deps force@lib1/default lib1/other dep1' + SUMMARY)
    t.clean_diff("""\
lib1 [other]: -
dep1 [default]: -
""")

    # --dry-run: nothing built
    t.runs('./scbi --no-patch --deps --dry-run force@lib1 dep1')
    t.ngrep('trigger: forced')

    # force@ in a dependency: an error
    t.sh("sed -i 's/- lib1/- force@lib1/' scripts.d/dep1.yaml")
    t.nruns('./scbi --no-patch --deps dep1')
    t.grep('force@ is only allowed on the command line')
    t.nruns('./scbi lint scripts.d/dep1.yaml')
    t.grep('force@ is only allowed on the command line')
