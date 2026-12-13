def test(t):
    # check for create archive

    t.runs('./scbi --no-patch --create-archive lib1:#v1.2')

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Building lib1 [default] (v1.2)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : get sources from archive
xxxx/xx/xx xx:xx:xx : extract archive lib1-v1.2-src.tar.bz2
xxxx/xx/xx xx:xx:xx : trigger: not yet built
xxxx/xx/xx xx:xx:xx : build starting
xxxx/xx/xx xx:xx:xx : build completed
xxxx/xx/xx xx:xx:xx : install starting
xxxx/xx/xx xx:xx:xx : install completed
xxxx/xx/xx xx:xx:xx : copy install into <sandbox>/install
xxxx/xx/xx xx:xx:xx : End Building lib1 [default] (v1.2)
""")

    t.sh('TARGET=${SCBI_TEST_HOST:-$(gcc -dumpmachine)}')

    t.ok('-f .root/builds/lib1/$TARGET-default/lib1-bin.tar.bz2')

    t.runs('./scbi --no-patch --create-archive lib1:#v1.2')

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Using cached module plan (xxxxxxxxxxxxxxxxxxxx)

xxxx/xx/xx xx:xx:xx : Building lib1 [default] (v1.2)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no build needed: versions matching
xxxx/xx/xx xx:xx:xx : copy install into <sandbox>/install
xxxx/xx/xx xx:xx:xx : End Building lib1 [default] (v1.2)
""")
