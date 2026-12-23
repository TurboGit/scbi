def test(t):
    # the binary store and the native variants: a native variant records
    # a binary key (its build id: the OS packages), so that a module
    # depending on it is shared; the native variant itself is not stored

    t.set('S', '$ROOTDIR/.root/stores')
    t.binary_stores('file://$S/a')

    t.runs('./scbi --deps --build-dir=$ROOTDIR/.root/b1 lib3:#v1.2')
    t.state('$ROOTDIR/.root/b1/inhnat/x86_64-linux-gnu-native', 'binary-store', 'key')
    t.grep('.')
    t.runs('ls $S/a/x86_64-linux-gnu')
    t.clean_diff("""\
lib3
""")
    t.runs('ls $S/a/x86_64-linux-gnu/lib3 | grep -c json')
    t.clean_diff("""\
1
""")

    # another sandbox: lib3 installed from the store
    t.runs('./scbi --deps --build-dir=$ROOTDIR/.root/b2 lib3:#v1.2')
    t.grep('trigger: from binary store file://')
    key1 = t.state('$ROOTDIR/.root/b1/inhnat/x86_64-linux-gnu-native', 'binary-store', 'key')
    t.state('$ROOTDIR/.root/b2/inhnat/x86_64-linux-gnu-native', 'binary-store', 'key')
    t.diff(key1)

    # a sandbox built before the binary store: the key of the native
    # variant (up to date) is recorded at the next run, lib3 is then
    # written to the store at its next build
    t.binary_stores()
    t.runs('./scbi --deps --build-dir=$ROOTDIR/.root/b3 lib3:#v1.2')
    t.state('$ROOTDIR/.root/b3/inhnat/x86_64-linux-gnu-native', 'binary-store', 'key')
    t.ngrep('.')
    t.binary_stores('file://$S/c')
    t.runs('./scbi --deps --build-dir=$ROOTDIR/.root/b3 lib3:#v1.2')
    t.state('$ROOTDIR/.root/b3/inhnat/x86_64-linux-gnu-native', 'binary-store', 'key')
    t.grep('.')
    t.state('$ROOTDIR/.root/b3/lib3/x86_64-linux-gnu-default', 'binary-store', 'key')
    t.grep('.')

    # a different OS package list: another key for the native variant
    t.sh('''cat >> scripts.d/inhnat.yaml <<'XEOF'
      - os@-make
XEOF''')
    t.runs('./scbi --deps --build-dir=$ROOTDIR/.root/b1 lib3:#v1.2')
    t.state('$ROOTDIR/.root/b1/inhnat/x86_64-linux-gnu-native', 'binary-store', 'key')
    t.ngrep(key1.strip())
