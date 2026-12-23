def test(t):
    #  A module with an archive hook and no vcs hook: its sources are the
    #  archive whatever its reference (none, a version, an archive version)

    t.sh("""\
cp .root/.store/dltar-1-src.tar.bz2 .root/.store/dltar-src.tar.bz2
cat > scripts.d/dlapp.yaml <<'XEOF'
plugin: dlapp
build-depends:
  - dltar:#1
install: echo installed
XEOF
""")

    #  no version

    t.runs('./scbi dltar')

    t.clean_diff("""\
2022/01/04 19:22:11 : Building dltar [default] (n/a)
2022/01/04 19:22:11 : native x86_64-linux-gnu
2022/01/04 19:22:11 : steps: setup config build install wrapup
2022/01/04 19:22:11 : get sources from archive
xxxx/xx/xx xx:xx:xx : extract archive dltar-src.tar.bz2
xxxx/xx/xx xx:xx:xx : trigger: not yet built
2022/01/04 19:22:11 : install starting
2022/01/04 19:22:11 : install completed
2022/01/04 19:22:11 : copy install into <sandbox>/install
2022/01/04 19:22:11 : End Building dltar [default] (n/a)
""")

    t.state('.root/builds/dltar', 'sources', 'refs')
    t.diff("""\
dltar archive NONE sha-1 NONE
""")

    #  an archive version, as a dependency

    t.runs('./scbi -d dlapp')

    t.clean_diff("""\
2022/01/04 19:22:12 : Building dltar [default] (1)
2022/01/04 19:22:12 : needed by:
2022/01/04 19:22:12 :   ↳ dlapp
2022/01/04 19:22:12 : native x86_64-linux-gnu
2022/01/04 19:22:12 : steps: setup config build install wrapup
2022/01/04 19:22:12 : get sources from archive
xxxx/xx/xx xx:xx:xx : extract archive dltar-src.tar.bz2
xxxx/xx/xx xx:xx:xx : trigger: sources changed
2022/01/04 19:22:12 : install starting
2022/01/04 19:22:12 : install completed
2022/01/04 19:22:12 : copy install into <sandbox>/install
2022/01/04 19:22:12 : End Building dltar [default] (1)

2022/01/04 19:22:12 : Building dlapp [default] (n/a)
2022/01/04 19:22:12 : native x86_64-linux-gnu
2022/01/04 19:22:12 : steps: setup config build install wrapup
2022/01/04 19:22:12 : no sources (vcs or tar)
2022/01/04 19:22:12 : trigger: not yet built
2022/01/04 19:22:12 : install starting
2022/01/04 19:22:12 : install completed
2022/01/04 19:22:12 : End Building dlapp [default] (n/a)
""")

    #  the same with --parallel: the worker of the dependency is given its
    #  archive version

    t.sh('rm -rf .root/builds/dltar')
    t.runs('./scbi -d --parallel=2 dlapp')
    t.grep('Building dltar \\[default\\] (1)')

    t.state('.root/builds/dltar', 'sources', 'refs')
    t.diff("""\
dltar archive 1 sha-1 NONE
""")
