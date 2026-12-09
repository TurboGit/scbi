import pytest


@pytest.mark.requires("strace")
def test(t):
    # --check-deps:trace: the files of the system used are mapped to their
    # OS packages; a package known as an os@ dependency (the OS packages table)
    # which no os@ dependency of the module or of its dependencies gives
    # (directly or through the dependencies of the packages) is reported

    t.sh('''cat > scripts.d/.os-packages-t229.yaml <<'XEOF'
packages:
  os@-envpkg:
    test: envpkg
  os@-meta:
    test: metapkg
  os@-unused:
    test: unusedpkg
  os@-gcc:
    test: gccpkg
XEOF
cat > scripts.d/osd.yaml <<'XEOF'
plugin: osd

depends:
  decl:
    - os@-envpkg
  trans:
    - os@-meta
  viadep:
    - osdep
  other:
    - os@-unused

build: cat /usr/bin/env /usr/bin/true /usr/bin/false > /dev/null
XEOF
cat > scripts.d/osdep.yaml <<'XEOF'
plugin: osdep

depends:
  - os@-envpkg

build: echo nothing
XEOF''')
    # the fake OS of the testsuite: the installed packages, the owners of
    # the files, the dependencies of the packages; falsepkg: no os@ name,
    # gccpkg: given by build-essential (never declared), never reported
    t.set('SCBI_OS_NAME', 'test')
    t.set('SCBI_TEST_PKGS', 'envpkg=1 metapkg=1 unusedpkg=1')
    t.set('SCBI_TEST_PKG_FILES', '/usr/bin/env=envpkg /usr/bin/true=gccpkg /usr/bin/false=falsepkg')
    t.set('SCBI_TEST_PKG_DEPENDS', 'metapkg=envpkg build-essential=gccpkg')

    # without trace: not checked
    t.runs('./scbi --check-deps osd')
    t.ngrep('os@')

    t.runs('./scbi --check-deps:trace --force osd')
    t.grep('warning: uses os@-envpkg (envpkg), not a dependency: /usr/bin/env$')
    t.ngrep('gccpkg')
    t.ngrep('falsepkg')

    # an error with :error
    t.nruns('./scbi --check-deps:trace --check-deps:error --force osd')
    t.grep('error: uses os@-envpkg (envpkg), not a dependency: /usr/bin/env$')

    # declared
    t.runs('./scbi --check-deps:trace osd/decl')
    t.ngrep('not a dependency')

    # given by a declared package
    t.runs('./scbi --check-deps:trace osd/trans')
    t.ngrep('not a dependency')

    # given by a dependency
    t.runs('./scbi --check-deps:trace osd/viadep')
    t.ngrep('not a dependency')

    # another package declared
    t.runs('./scbi --check-deps:trace osd/other')
    t.grep('warning: uses os@-envpkg (envpkg), not a dependency: /usr/bin/env$')
