def test(t):
    # check a build with a root directory which does not exist, the build
    # directory being elsewhere

    t.set('SCBI_BDIR', '$SCBI_ROOT/builds')
    t.set('SCBI_ROOT', '$SCBI_ROOT/no-such-dir')

    t.runs('./scbi --dry-run --deps test2')
    t.runs('./scbi lib1')
    t.grep('End Building lib1')
    t.runs('./scbi --deps --parallel --force lib1 test2')
    t.runs('./scbi show --stat:short')

    #  the root directory is not created

    t.ok('! -e $SCBI_ROOT')
