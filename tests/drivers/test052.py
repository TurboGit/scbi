def test(t):
    # Check for auto variant

    #  Deterministic OS package state on any host: force the fake "test"
    #  OS (the installed packages come from SCBI_TEST_PKGS, not the host)
    #  and a controlled apt-cache (the test root is first in PATH):
    #  squid-cgi is known but not installed, shouldnotexist-dev is unknown.
    t.set('SCBI_OS_NAME', 'test')
    t.sh(r"""\
cat > apt-cache <<'SCBI_APT'
#!/bin/sh
[ "$1" = "policy" ] && [ "$2" = "squid-cgi" ] && printf 'squid-cgi:\n  Candidate: 2.7-1\n'
SCBI_APT
chmod +x apt-cache
""")

    t.runs('./scbi lib1')

    # =============== A AUTO on command line - no native
    t.nruns('./scbi autovarA/auto')

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : autovarA (FAILED) autovarA auto mode must define a native variant
""")

    # =============== A AUTO on plan - no native
    t.nruns('./scbi --plan=autoa autovarA')

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : autovarA (FAILED) autovarA auto mode must define a native variant
""")

    # =============== B AUTO on command line
    t.runs('./scbi autovarB/auto')

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : autovarB using standard variant
xxxx/xx/xx xx:xx:xx :   ↳ squid-cgi v.vv not installed
xxxx/xx/xx xx:xx:xx :   ↳ hint: to use the native variant, install squid-cgi

xxxx/xx/xx xx:xx:xx : Building autovarB [default] (n/a)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : trigger: not yet built
xxxx/xx/xx xx:xx:xx : config starting
xxxx/xx/xx xx:xx:xx : config completed
xxxx/xx/xx xx:xx:xx : build starting
xxxx/xx/xx xx:xx:xx : build completed
xxxx/xx/xx xx:xx:xx : skip global install
xxxx/xx/xx xx:xx:xx : End Building autovarB [default] (n/a)
""")

    # =============== B AUTO on plan
    t.runs('./scbi --plan=autob autovarB')

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : autovarB using standard variant
xxxx/xx/xx xx:xx:xx :   ↳ squid-cgi v.vv not installed
xxxx/xx/xx xx:xx:xx :   ↳ hint: to use the native variant, install squid-cgi

xxxx/xx/xx xx:xx:xx : Building autovarB [default] (n/a)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : no build needed: versions matching
xxxx/xx/xx xx:xx:xx : skip global install
xxxx/xx/xx xx:xx:xx : End Building autovarB [default] (n/a)
""")

    # =============== B AUTO, a version requested ([v])
    t.sh("sed -i 's/- squid-cgi/- squid-cgi:[v]/' scripts.d/autovarB.yaml")

    #  the candidate (2.7) is recent enough: the hint
    t.runs('./scbi autovarB/auto:2.5')
    t.grep('squid-cgi 2.7 not installed')
    t.grep('hint: to use the native variant, install squid-cgi')

    #  too old: installing it would not select the native variant
    t.runs('./scbi autovarB/auto:3.0')
    t.grep('squid-cgi 2.7 not installed')
    t.ngrep('hint:')

    # =============== C AUTO on command line
    t.runs('./scbi autovarC/auto')

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : autovarC using standard variant
xxxx/xx/xx xx:xx:xx :   ↳ unknown dependency shouldnotexist-dev

xxxx/xx/xx xx:xx:xx : Building autovarC [default] (n/a)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : trigger: not yet built
xxxx/xx/xx xx:xx:xx : config starting
xxxx/xx/xx xx:xx:xx : config completed
xxxx/xx/xx xx:xx:xx : build starting
xxxx/xx/xx xx:xx:xx : build completed
xxxx/xx/xx xx:xx:xx : skip global install
xxxx/xx/xx xx:xx:xx : End Building autovarC [default] (n/a)
""")

    t.unset('SCBI_OS_NAME')
