from harness import native


def test(t):
    # the built-in sync-tree (rsync -a) in a hook: in the sandbox only

    t.sh('''cat > scripts.d/synct.yaml <<'XEOF'
plugin: synct

install: |-
  mkdir -p ../stage/sub ../stage/.git
  write ../stage/sub/f:
      hello
  write ../stage/.git/HEAD:
      ref
  mkdir -p $PREFIX/share/old
  sync-tree --delete --exclude=.git ../stage/. $PREFIX/share
  sync-tree ../stage $PREFIX
XEOF
cat > scripts.d/synctbad.yaml <<'XEOF'
plugin: synctbad

install: |-
  sync-tree /etc $PREFIX || echo never
  echo never
XEOF''')

    t.runs('./scbi synct')
    t.runs('find .root/builds/synct/x86_64-linux-gnu-default/install -mindepth 1 | sed "s,.*/install/,," | sort')
    t.clean_diff("""\
share
share/sub
share/sub/f
stage
stage/.git
stage/.git/HEAD
stage/sub
stage/sub/f
""")

    t.nruns('./scbi synctbad')
    #  the real path: on Windows the one of MSYS2 (cygpath)
    t.grep(f"sync-tree: '/etc' ({native('/etc')}) is not in the sandbox")
    t.ngrep('never')
