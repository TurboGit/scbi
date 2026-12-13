from harness import native


def test(t):
    # the built-in link-dir (ln -sfn) in a command hook: the target and the
    # link in the sandbox only

    t.sh('''cat > scripts.d/lnd.yaml <<'XEOF'
plugin: lnd

install: |-
  make-dir $PREFIX/share/data ../stage
  link-dir ../install/share ../stage/share-link
  link-dir data $PREFIX/share/current
  link-dir data $PREFIX/share/current
  write $PREFIX/share/README:
      readme
  make-dir ../stage/all
  link-dir $PREFIX/share/* ../stage/all/
  cd ../stage/all
  link-dir ../../install/share/data .
XEOF
cat > scripts.d/lndbad.yaml <<'XEOF'
plugin: lndbad

install: |-
  link-dir /tmp lnk || echo never
  echo never
XEOF
cat > scripts.d/lndexists.yaml <<'XEOF'
plugin: lndexists

install: |-
  make-dir $PREFIX/a $PREFIX/b
  link-dir a $PREFIX/b || echo cannot link
XEOF''')

    t.runs('./scbi lnd')
    t.runs('cd .root/builds/lnd/x86_64-linux-gnu-default'
           ' && readlink stage/share-link install/share/current && ls stage/share-link')
    t.clean_diff("""\
../install/share
data
README
current
data
""")
    t.runs('cd .root/builds/lnd/x86_64-linux-gnu-default/stage/all'
           ' && ls && readlink README current data && cat README')
    t.clean_diff("""\
README
current
data
<pwd>/.root/builds/lnd/x86_64-linux-gnu-default/install/share/README
<pwd>/.root/builds/lnd/x86_64-linux-gnu-default/install/share/current
../../install/share/data
readme
""")

    t.nruns('./scbi lndbad')
    #  the real path: on Windows the one of MSYS2 (cygpath)
    t.grep(f"link-dir: '/tmp' ({native('/tmp')}) is not in the sandbox")
    t.ngrep('never')
    t.nruns('ls -d .root/builds/lndbad/x86_64-linux-gnu-default/lnk')

    t.runs('./scbi lndexists')
    t.runs('cat .root/builds/lndexists/x86_64-linux-gnu-default/logs/*install*')
    t.grep("/install/b' exists and is a directory, nothing linked")
    t.grep('cannot link')
