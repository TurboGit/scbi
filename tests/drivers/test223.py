from harness import native


def test(t):
    # the built-in make-dir (mkdir -p) in a command hook and as an
    # environment action: in the sandbox only

    t.sh('''cat > scripts.d/mkd.yaml <<'XEOF'
plugin: mkd

build-env:
  - make-dir $PREFIX/../stage/env/a $PREFIX/../stage/env/b

install: |-
  make-dir $PREFIX/share/doc/sub $PREFIX/share
  make-dir ../stage/x
XEOF
cat > scripts.d/mkdbad.yaml <<'XEOF'
plugin: mkdbad

install: |-
  make-dir $PREFIX/ok /tmp/scbi-mkdbad || echo never
  echo never
XEOF
cat > scripts.d/mkdenvbad.yaml <<'XEOF'
plugin: mkdenvbad

build-env:
  - make-dir /tmp/scbi-mkdenvbad

install: echo never
XEOF''')

    t.runs('./scbi mkd')
    t.runs('cd .root/builds/mkd/x86_64-linux-gnu-default && find install stage -type d | sort')
    t.clean_diff("""\
install
install/share
install/share/doc
install/share/doc/sub
stage
stage/env
stage/env/a
stage/env/b
stage/x
""")

    t.nruns('./scbi mkdbad')
    #  the real path: on Windows the one of MSYS2 (cygpath)
    t.grep(f"make-dir: '/tmp/scbi-mkdbad' ({native('/tmp/scbi-mkdbad')}) is not in the sandbox")
    t.ngrep('never')
    t.nruns('ls -d .root/builds/mkdbad/x86_64-linux-gnu-default/install/ok /tmp/scbi-mkdbad')

    t.nruns('./scbi mkdenvbad')
    t.grep(f"mkdenvbad (FAILED) build-env: make-dir: '/tmp/scbi-mkdenvbad' ({native('/tmp/scbi-mkdenvbad')})"
           " is not in the sandbox")
    t.ngrep('never')
    t.nruns('ls -d /tmp/scbi-mkdenvbad')
