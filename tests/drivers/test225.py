def test(t):
    # the built-in format-line: the source-ref files of modules gathered
    # in one aligned file (appended with >>)

    t.sh('''cat > scripts.d/fmtrefs.yaml <<'XEOF'
plugin: fmtrefs

depends:
  - lib1
  - lib2

build: |-
  delete ../refs.txt
  for M in lib1 lib2:
      format-line "%-10s %-8s %-8s %-6s" $SCBI_BDIR/$M/source-ref >> ../refs.txt
XEOF
cat > scripts.d/fmtbad.yaml <<'XEOF'
plugin: fmtbad

build: |-
  format-line "%-10d" $SCBI_BDIR/nope/source-ref || echo bad format
  format-line %s $SCBI_BDIR/nope/source-ref || echo no file
XEOF''')

    t.runs('./scbi --no-patch lib1 lib2')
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
    t.grep('nope/source-ref: No such file or directory, nothing printed')
    t.grep('no file')
