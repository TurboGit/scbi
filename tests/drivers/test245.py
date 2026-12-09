def test(t):
    # scbi show --depends lists every direct dependency, also the ones
    # first reached deeper (as a build dependency of a dependency)

    t.sh(r"""\
cat > scripts.d/.os-packages-t245.yaml <<'END'
packages:
  os@-dtool:
    test: scbi-dtool-test
END
cat > scripts.d/dtop.yaml <<'END'
plugin: dtop

depends:
  - dmid

build-depends:
  - dleaf
  - os@-dtool

config: echo config

build: echo build
END
cat > scripts.d/dmid.yaml <<'END'
plugin: dmid

build-depends:
  - dleaf
  - os@-dtool

config: echo config

build: echo build
END
cat > scripts.d/dleaf.yaml <<'END'
plugin: dleaf

config: echo config

build: echo build
END
""")

    t.set('SCBI_OS_NAME', 'test')

    t.runs('./scbi show --depends --no-version dtop')

    t.diff("""\
dleaf
dmid
""")

    t.runs('./scbi show --depends --externals --no-version dtop')

    t.diff("""\
dleaf
dmid
scbi-dtool-test
""")

    # not the dependencies of the dependencies
    t.runs('./scbi show --depends --no-version dmid')

    t.diff("""\
dleaf
""")

    t.unset('SCBI_OS_NAME')
