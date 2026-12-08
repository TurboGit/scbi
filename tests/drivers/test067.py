def test(t):
    #  Check TAR download with SHA1

    t.sh('rm -f .root/.archives/dltar-src.tar.bz2*')

    t.sh("""\
cp .root/.store/dltar-1-src.tar.bz2 .root/.store/dltar-src.tar.bz2
cp .root/.store/dltar-1-src.tar.bz2.sha1 .root/.store/dltar-src.tar.bz2.sha1
""")

    t.runs('./scbi --tests --update dltar:#0')

    t.clean_diff("""\
2022/01/04 19:22:11 : Building dltar [default] (0)
2022/01/04 19:22:11 : native x86_64-linux-gnu
2022/01/04 19:22:11 : steps: setup config build install tests wrapup
2022/01/04 19:22:11 : get sources from archive
xxxx/xx/xx xx:xx:xx : extract archive dltar-src.tar.bz2
xxxx/xx/xx xx:xx:xx : trigger: not yet built
2022/01/04 19:22:11 : install starting
2022/01/04 19:22:11 : install completed
2022/01/04 19:22:11 : tests starting
Script 1
2022/01/04 19:22:11 : tests completed
2022/01/04 19:22:11 : copy install into <sandbox>/install
2022/01/04 19:22:11 : End Building dltar [default] (0)
""")

    #  Update archive and not sha-1, same report

    t.sh('cp .root/.store/dltar-2-src.tar.bz2 .root/.store/dltar-src.tar.bz2')

    t.runs('./scbi --tests --update dltar:#0')

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Using cached module plan (xxxxxxxxxxxxxxxxxxxx)

2022/01/04 19:22:12 : Building dltar [default] (0)
2022/01/04 19:22:12 : native x86_64-linux-gnu
2022/01/04 19:22:12 : steps: setup config build install tests wrapup
2022/01/04 19:22:12 : get sources from archive
2022/01/04 19:22:12 : no build needed: versions matching
2022/01/04 19:22:12 : tests starting
Script 1
2022/01/04 19:22:12 : tests completed
2022/01/04 19:22:12 : copy install into <sandbox>/install
2022/01/04 19:22:12 : End Building dltar [default] (0)
""")

    #  Remove archive, should be downloaded again

    t.sh('rm -f .root/.archives/dltar-src.tar.bz2')

    t.runs('./scbi --tests --update dltar:#0')

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Using cached module plan (xxxxxxxxxxxxxxxxxxxx)

2022/01/04 19:22:12 : Building dltar [default] (0)
2022/01/04 19:22:12 : native x86_64-linux-gnu
2022/01/04 19:22:12 : steps: setup config build install tests wrapup
2022/01/04 19:22:12 : get sources from archive
xxxx/xx/xx xx:xx:xx : extract archive dltar-src.tar.bz2
2022/01/04 19:22:12 : no build needed: versions matching
2022/01/04 19:22:12 : tests starting
Script 1
2022/01/04 19:22:12 : tests completed
2022/01/04 19:22:12 : copy install into <sandbox>/install
2022/01/04 19:22:12 : End Building dltar [default] (0)
""")

    #  Check if it was downloaded again (even if identical to previous build and
    #  so it is expected above the see "no build needed".
    t.is_('$(grep extract .root/builds/.logs/x86_64-linux-gnu-dltar-report.log | wc -l)', '==', '2')

    #  Update sha-1, same report should now be changed with new archive. The
    #  archive downloaded again is the one extracted above (same content):
    #  not extracted again, the build is done (new sha-1)

    t.sh('cp .root/.store/dltar-2-src.tar.bz2.sha1 .root/.store/dltar-src.tar.bz2.sha1')

    t.runs('./scbi --tests --update dltar:#0')

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Using cached module plan (xxxxxxxxxxxxxxxxxxxx)

2022/01/04 19:22:12 : Building dltar [default] (0)
2022/01/04 19:22:12 : native x86_64-linux-gnu
2022/01/04 19:22:12 : steps: setup config build install tests wrapup
2022/01/04 19:22:12 : get sources from archive
xxxx/xx/xx xx:xx:xx : trigger: build not up-to-date
2022/01/04 19:22:12 : install starting
2022/01/04 19:22:12 : install completed
2022/01/04 19:22:12 : tests starting
Script 2
2022/01/04 19:22:12 : tests completed
2022/01/04 19:22:12 : copy install into <sandbox>/install
2022/01/04 19:22:13 : End Building dltar [default] (0)
""")
