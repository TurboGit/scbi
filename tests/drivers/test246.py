def test(t):
    # auto variant: an alias of several OS packages is reported one line
    # per package (the fields of the next packages were shifted); a native
    # variant without OS package on the distribution is not used

    t.sh(r"""\
cat > scripts.d/.os-packages-t246.yaml <<'END'
packages:
  os@-twopkgs:
    test: scbi-pkga-test scbi-pkgb-test
  os@-onepkg:
    test: scbi-pkgc-test
  os@-nopkg:
    deb: scbi-nopkg-deb
END
cat > scripts.d/autonone.yaml <<'END'
plugin: autonone

with-variants:
  native:
    packages:
      - os@-nopkg

config: echo config

build: echo build
END
cat > scripts.d/autotwo.yaml <<'END'
plugin: autotwo

with-variants:
  native:
    packages:
      - os@-twopkgs
      - os@-onepkg

config: echo config

build: echo build
END
""")

    t.set('SCBI_OS_NAME', 'test')
    t.set('SCBI_TEST_PKGS', 'scbi-pkga-test=1.0 scbi-pkgb-test=2.0 scbi-pkgc-test=3.0')

    t.runs('./scbi --progress:no autotwo/auto:1.0')

    t.trim_output()
    t.grep('autotwo 1.0 using native variant')
    t.grep('↳ scbi-pkga-test 1.0 used$')
    t.grep('↳ scbi-pkgb-test 2.0 used$')
    t.grep('↳ scbi-pkgc-test 3.0 used$')

    # one package of the alias missing (another version: the module plan
    # cached does not depend on the fake OS packages)
    t.set('SCBI_TEST_PKGS', 'scbi-pkga-test=1.0 scbi-pkgc-test=3.0')

    t.runs('./scbi --progress:no autotwo/auto:1.1')

    t.grep('autotwo 1.1 using standard variant')
    t.grep('↳ unknown dependency scbi-pkgb-test$')
    t.grep('↳ scbi-pkgc-test 3.0 used$')

    # no OS package on this distribution for the native variant: nothing
    # to use, the standard variant is built
    t.runs('./scbi --progress:no autonone/auto:1.0')

    t.grep('autonone 1.0 using standard variant')
    t.grep('↳ no OS package on test$')
    t.grep(r'Building autonone \[default\]')

    t.unset('SCBI_TEST_PKGS')
    t.unset('SCBI_OS_NAME')
