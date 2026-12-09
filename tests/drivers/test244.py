def test(t):
    # the OS packages of a native variant (os@-<name>:[v]): the version of
    # the module in the plan is not checked, a package missing is listed
    # without [v]

    t.sh(r"""\
cat > scripts.d/.os-packages-t244.yaml <<'END'
packages:
  os@-nlib-dev:
    test: scbi-nlib-test
END
cat > scripts.d/natv.yaml <<'END'
plugin: natv

with-variants:
  native:
    packages:
      - os@-nlib-dev:[v]

config: echo config

build: echo build
END
cat > scripts.d/usenat.yaml <<'END'
plugin: usenat

depends:
  - natv

config: echo config

build: echo build
END
cat > scripts.d/.plan-natv183 <<'END'
natv/native:1.83
END
""")

    #  the fake OS of the testsuite: the package 1.0 installed
    t.set('SCBI_OS_NAME', 'test')
    t.set('SCBI_TEST_PKGS', 'scbi-nlib-test=1.0')

    # the version of the module in the plan is not checked when building
    t.runs('./scbi --plan=natv183 --deps usenat')

    t.ngrep('should be installed')

    # not installed: the package listed without [v]
    t.set('SCBI_TEST_PKGS', '')

    t.nruns('./scbi --plan=natv183 --deps usenat')

    t.grep('^error: missing dependencies for building natv/native$')
    t.grep('^error: scbi-nlib-test not found$')
    t.ngrep(r'\[v\]')

    t.unset('SCBI_TEST_PKGS')
    t.unset('SCBI_OS_NAME')
