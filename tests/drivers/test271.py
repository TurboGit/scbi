#  the modules built and their trigger, one line each (no trigger: up to
#  date, kept: keep@)
SUMMARY = (" 2>&1 | awk '/: Building /{m=$5\" \"$6} /: trigger: /{t=$0; sub(/.*trigger: /,\"\",t)}"
           " /: no build needed: keep module/{t=\"kept\"}"
           " /: End Building /{print m\": \"(t==\"\"?\"-\":t); t=\"\"} /: Purging /{print \"purge \"$5}'")


def test(t):
    # keep@<module>: this module stays as it was last built

    # not built yet: ignored, built and installed as usual
    t.runs('./scbi --no-patch keep@lib1')
    t.grep('trigger: not yet built')
    t.grep('copy install into')
    t.ngrep('keep current build')
    t.runs('./scbi --no-patch keep@lib1')
    t.grep('no update, keep current build')
    t.ngrep('copy install into')
    t.runs('./scbi --no-patch --deps dep1')

    # new sources: lib1 not updated, also reached as a dependency first,
    # no reference in a build plan
    t.sh('cp .root/repos/lib1.bundle backup.bundle')
    t.sh('cp .root/repos/lib1-changed.bundle .root/repos/lib1.bundle')
    for mods in ('keep@lib1 dep1', 'dep1 keep@lib1', 'keep@lib1/default dep1'):
        t.runs(f'./scbi --no-patch --update --deps {mods}' + SUMMARY)
        t.clean_diff("""\
lib1 [default]: kept
dep1 [default]: -
""")

    # a parallel build: the workers know the keep@ modules
    t.runs('./scbi --parallel --no-patch --update --deps keep@lib1 dep1')
    t.ngrep('the build was sequential')
    t.grep('no update, keep current build')
    t.ngrep('build starting')

    # not changed by --force and --purge
    t.runs('./scbi --no-patch --update --force --deps keep@lib1 dep1' + SUMMARY)
    t.clean_diff("""\
lib1 [default]: kept
dep1 [default]: forced
""")
    t.runs('./scbi --no-patch --update --purge --deps keep@lib1 dep1' + SUMMARY)
    t.clean_diff("""\
lib1 [default]: kept
purge dep1
dep1 [default]: not yet built
""")

    # a variant: only this one kept
    t.runs('./scbi --no-patch --deps keep@lib1/default lib1/other dep1' + SUMMARY)
    t.grep('lib1 .other.: not yet built')
    t.runs('./scbi --no-patch --force --deps keep@lib1/default lib1/other' + SUMMARY)
    t.clean_diff("""\
lib1 [other]: forced
""")
    t.runs('./scbi --no-patch --force --deps keep@lib1/other' + SUMMARY)
    t.clean_diff("""\
lib1 [other]: kept
""")
    t.sh('mv backup.bundle .root/repos/lib1.bundle')

    # with force@ or purge@: an error
    for mods in ('keep@force@lib1', 'force@keep@lib1', 'keep@lib1 force@lib1/default'):
        t.nruns(f'./scbi --no-patch {mods}')
        t.grep('lib1: keep@ and force@ cannot be used together')
    t.nruns('./scbi --no-patch purge@keep@lib1')
    t.grep('lib1: keep@ and purge@ cannot be used together')

    # <module>:unskip: the reference of the plan, a variant given
    t.runs('./scbi --plan=skipforce show --module-ref:full lib1:unskip')
    t.sh('echo >> $TEST_OUTPUT')
    t.diff("""\
/variant-no-patch:v1
""")
    t.runs('./scbi --plan=skipforce show --module-ref:full lib1/other:unskip')
    t.sh('echo >> $TEST_OUTPUT')
    t.diff("""\
/other:v1
""")

    # a version of the command line cancels the skip, not the one of the
    # plan (:@) nor a variant alone
    t.runs('./scbi --plan=skipforce lib1/variant-no-patch:master')
    t.grep('End Building lib1 .variant-no-patch. (master)')
    for ref in ('lib1', 'lib1/@:@', 'lib1/variant-no-patch', 'lib1:skip'):
        t.runs(f'./scbi --plan=skipforce {ref}')
        t.grep('Module lib1 marked to be skipped')
        t.ngrep('Building lib1')
    # also as a dependency, and in a parallel build
    t.runs('./scbi --plan=skipforce --dry-run --deps mainlib')
    t.grep('mainlib')
    t.ngrep('^lib1')
    for opt in ('', '--parallel '):
        t.runs(f'./scbi {opt}--plan=skipforce --deps lib1/variant-no-patch:v1 mainlib')
        t.ngrep('the build was sequential')
        t.grep('End Building lib1 .variant-no-patch. (v1)')
        t.grep('End Building mainlib')
    t.runs('./scbi --plan=skipforce --dry-run --deps lib1:v1 mainlib')
    t.grep('^lib1')

    # in a plan loading another one
    t.sh('printf "@load skipforce\\nlib1:unskip\\n" > scripts.d/.plan-unskip')
    t.runs('./scbi --plan=unskip lib1')
    t.grep('End Building lib1 .variant-no-patch. (v1)')

    # the former keywords: an error with the new form
    t.nruns('./scbi lib1:keep')
    t.grep('lib1:keep: use keep@lib1')
    t.nruns('./scbi --plan=skipforce lib1:force')
    t.grep('lib1:force: use lib1:unskip')
    t.sh('printf "lib1:force\\n" > scripts.d/.plan-old')
    t.nruns('./scbi --plan=old lib1')
    t.grep('lib1:force: use lib1:unskip')

    # in a dependency
    t.sh("sed -i 's/- lib1/- lib1:keep/' scripts.d/dep1.yaml")
    t.nruns('./scbi --no-patch --deps dep1')
    t.grep('lib1:keep: use keep@lib1')
    t.nruns('./scbi lint scripts.d/dep1.yaml')
    t.grep('lib1:keep: use keep@lib1')
    t.sh("sed -i 's/- lib1:keep/- keep@lib1/' scripts.d/dep1.yaml")
    t.nruns('./scbi --no-patch --deps dep1')
    t.grep('keep@ is only allowed on the command line')
