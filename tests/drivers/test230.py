def test(t):
    #  Install conflicts: two modules installing the same file in the
    #  global install directory, or in an aggregate meta-module

    t.sh("""\
cat > scripts.d/cfa.yaml <<'XEOF'
plugin: cfa

install: |-
  mkdir -p $PREFIX/bin
  echo a > $PREFIX/bin/tool
  echo a > $PREFIX/bin/onlya
XEOF
cat > scripts.d/cfb.yaml <<'XEOF'
plugin: cfb

install: |-
  mkdir -p $PREFIX/bin
  echo b > $PREFIX/bin/tool
XEOF
cat > scripts.d/cfc.yaml <<'XEOF'
plugin: cfc

install: |-
  mkdir -p $PREFIX/bin
  echo c > $PREFIX/bin/stray
XEOF
cat > scripts.d/cfd.yaml <<'XEOF'
plugin: cfd

install: |-
  mkdir -p $PREFIX/bin
  echo d > $PREFIX/bin/onlya
XEOF
cat > scripts.d/cfagg.yaml <<'XEOF'
plugin: cfagg

prefix: NONE

modules:
  - cfa
  - cfb

aggregate: direct
XEOF
""")

    #  a module alone: no conflict
    t.runs('./scbi cfa')

    t.ngrep('conflict')
    t.ngrep('overwrites')

    #  the same file installed by another module
    t.runs('./scbi cfb')

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Building cfb [default] (n/a)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : trigger: not yet built
xxxx/xx/xx xx:xx:xx : install starting
xxxx/xx/xx xx:xx:xx : install completed
xxxx/xx/xx xx:xx:xx : copy install into <sandbox>/install
xxxx/xx/xx xx:xx:xx : warning: install conflict with cfa (1 file): bin/tool
xxxx/xx/xx xx:xx:xx : End Building cfb [default] (n/a)
""")

    t.grep(*t.words('"warning: install conflict with cfa (1 file): bin/tool"'
                    ' $SCBI_LOGS/$TODAY/x86_64-linux-gnu-cfb-report.log'))
    t.runs('cat .root/builds/install/bin/tool')
    t.diff("b\n")

    #  a rebuild: its previous files removed first, the file of cfa too
    #  (not seen again)
    t.runs('./scbi --force cfb')

    t.ngrep('conflict')

    #  the previous installation of a module is removed from the global
    #  install directory before its new one is copied
    t.sh("sed -i '/onlya/d' scripts.d/cfa.yaml")
    t.runs('./scbi --force cfa')

    t.ngrep('conflict')
    t.nok('-e .root/builds/install/bin/onlya')
    t.sh("echo '  echo a > $PREFIX/bin/onlya' >> scripts.d/cfa.yaml")
    t.runs('./scbi --force cfa')

    t.ok('-e .root/builds/install/bin/onlya')

    #  a file installed by no module of the sandbox
    t.sh('echo manual > .root/builds/install/bin/stray')
    t.runs('./scbi cfc')

    t.grep(*t.words('"note: overwrites files installed by no module of the sandbox (1): bin/stray"'))
    t.ngrep('warning:')

    #  an error with --check-deps:error: the global install fails
    t.nruns('./scbi --check-deps:error cfd')

    t.grep(*t.words('"cfd (FAILED) error: install conflict with cfa (1 file): bin/onlya"'))
    t.runs('cat .root/builds/install/bin/onlya')
    t.diff("a\n")

    #  two modules of an aggregate meta-module installing the same file,
    #  reported only when their contents differ
    t.sh("echo '  echo same > $PREFIX/bin/common' >> scripts.d/cfa.yaml")
    t.sh("echo '  echo same > $PREFIX/bin/common' >> scripts.d/cfb.yaml")
    t.runs('./scbi cfagg')

    t.grep(*t.words('"warning: aggregate conflict, cfb overwrites cfa (1 file): bin/tool"'))
    t.runs('cat .root/builds/cfagg/x86_64-linux-gnu-default/install/bin/tool')
    t.diff("b\n")
    t.runs('cat .root/builds/cfagg/x86_64-linux-gnu-default/install/bin/common')
    t.diff("same\n")

    t.nruns('./scbi --check-deps:error -f cfagg')

    t.grep(*t.words('"cfagg (FAILED) error: aggregate conflict, cfb overwrites cfa (1 file): bin/tool"'))
