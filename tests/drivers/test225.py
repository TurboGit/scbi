def test(t):
    # the built-in format-line: files of source references gathered
    # in one aligned file (appended with >>)

    t.sh('''cat > scripts.d/fmtrefs.yaml <<'XEOF'
plugin: fmtrefs

build: |-
  delete ../refs.txt
  for M in lib1 lib2:
      format-line "%-10s %-8s %-8s %-6s" $SCBI_BDIR/refs/$M >> ../refs.txt
XEOF
cat > scripts.d/fmtbad.yaml <<'XEOF'
plugin: fmtbad

build: |-
  format-line "%-10d" $SCBI_BDIR/nope/refs || echo bad format
  format-line %s $SCBI_BDIR/nope/refs || echo no file
XEOF''')

    t.sh("""\
mkdir -p .root/builds/refs
echo 'lib1 git master sha-1 eb90bc4f3553280d80aef0250dc37ad2fd174636' > .root/builds/refs/lib1
echo 'lib2 git master sha-1 5c345dd4bcb9e0339cee1d39671e8925eff17748' > .root/builds/refs/lib2
""")
    t.runs('./scbi fmtrefs')
    t.runs('cat .root/builds/fmtrefs/x86_64-linux-gnu-default/refs.txt')
    t.clean_diff("""\
lib1       git      master   sha-1  eb90bc4f3553280d80aef0250dc37ad2fd174636
lib2       git      master   sha-1  5c345dd4bcb9e0339cee1d39671e8925eff17748
""")

    t.runs('./scbi fmtbad')
    t.runs('cat .root/builds/fmtbad/x86_64-linux-gnu-default/logs/*build*')
    t.grep('format-line: unsupported conversion in the format')
    t.grep('bad format')
    t.grep('nope/refs: No such file or directory, nothing printed')
    t.grep('no file')
