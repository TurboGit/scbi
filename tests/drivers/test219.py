def test(t):
    # scbi binary-store --gc without options (the entries not used for 30
    # days, the orphan files), --list with the days since the last use,
    # SCBI_BINARY_STORE_MAX_AGE, SCBI_BINARY_STORE_AUTO_GC

    t.set('S', '$ROOTDIR/.root/store')
    t.binary_stores('file://$S')
    t.set('E', '$S/x86_64-linux-gnu')
    t.sh('''for m in dg1 dg2 dg3; do
cat > scripts.d/$m.yaml <<XEOF
plugin: $m

install: |-
  mkdir -p \\$PREFIX/lib
  head -c 300000 /dev/urandom > \\$PREFIX/lib/$m.data
XEOF
done''')
    t.runs('./scbi dg1 dg2 dg3')

    # dg1 not used for 40 days, dg2 for 10 days
    t.sh('touch -d "40 days ago" $E/dg1/*.json; touch -d "10 days ago" $E/dg2/*.json')
    # an interrupted write of dg3 (no JSON), 2 days ago
    t.sh('echo x > $E/dg3/0123456789abcdef.tar.xz; touch -d "2 days ago" $E/dg3/0123456789abcdef.tar.xz')

    # --list: the days since the last use
    t.runs('./scbi binary-store --list')
    t.grep('dg1 .* 40d ')
    t.grep('dg2 .* 10d ')
    t.grep('dg3 .*  0d ')
    t.runs('./scbi binary-store --list --older-than=2w')
    t.grep('dg1 ')
    t.ngrep('dg2 ')
    t.ngrep('dg3 ')

    # --gc alone: dg1 (unused for 40 days) and the orphan
    t.runs('./scbi binary-store --gc --dry-run')
    t.grep('2 entries to remove')
    t.grep('  dg1 .*\\[unused 40d\\]')
    t.grep('  dg3 0123456789abcdef .*\\[orphan\\]')
    t.ngrep('  dg2 ')
    t.runs('./scbi binary-store --gc')
    t.grep('2 entries removed')
    t.runs('ls $E/dg1 | wc -l; ls $E/dg3 | grep -c 0123456789abcdef || true')
    t.clean_diff("""\
0
0
""")

    # SCBI_BINARY_STORE_MAX_AGE, over the default
    t.set('SCBI_BINARY_STORE_MAX_AGE', '1w')
    t.runs('./scbi binary-store --gc --dry-run')
    t.grep('  dg2 .*\\[unused 10d\\]')
    # --older-than, over the variable: never, the size only
    t.runs('./scbi binary-store --gc --older-than=never --max-size=400K')
    t.grep('1 entry removed')
    t.grep('  dg2 .*\\[size\\]')
    t.unset('SCBI_BINARY_STORE_MAX_AGE')
    t.runs('ls $E/*/*.json | wc -l')
    t.clean_diff("""\
1
""")
    t.nruns('./scbi binary-store --gc --older-than=soon')
    t.grep('not an age')

    # SCBI_BINARY_STORE_AUTO_GC=no: not reduced at the end of a build
    t.set('SCBI_BINARY_STORE_MAX_SIZE', '400K')
    t.set('SCBI_BINARY_STORE_AUTO_GC', 'no')
    t.runs('./scbi --force dg1 dg2 dg3')
    t.runs('ls $E/*/*.json | wc -l')
    t.clean_diff("""\
3
""")
    t.unset('SCBI_BINARY_STORE_AUTO_GC')
    t.runs('./scbi --force dg1')
    t.runs('ls $E/*/*.json | wc -l')
    t.clean_diff("""\
1
""")
