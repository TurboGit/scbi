def test(t):
    # the binary store and the native variants: a native variant records
    # a binary key (its build id: the OS packages), so that a module
    # depending on it is shared; the native variant itself is not stored

    t.set('S', '$ROOTDIR/.root/stores')
    t.set('SCBI_BINARY_STORE', 'file://$S/a')

    t.runs('./scbi --deps --build-dir=$ROOTDIR/.root/b1 lib3:#v1.2')
    t.runs('ls $ROOTDIR/.root/b1/inhnat/x86_64-linux-gnu-native/binary-key')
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
    t.runs('cmp $ROOTDIR/.root/b1/inhnat/x86_64-linux-gnu-native/binary-key'
           ' $ROOTDIR/.root/b2/inhnat/x86_64-linux-gnu-native/binary-key')

    # a sandbox built before the binary store: the key of the native
    # variant (up to date) is recorded at the next run, lib3 is then
    # written to the store at its next build
    t.set('SCBI_BINARY_STORE', 'no')
    t.runs('./scbi --deps --build-dir=$ROOTDIR/.root/b3 lib3:#v1.2')
    t.nruns('ls $ROOTDIR/.root/b3/inhnat/x86_64-linux-gnu-native/binary-key')
    t.set('SCBI_BINARY_STORE', 'file://$S/c')
    t.runs('./scbi --deps --build-dir=$ROOTDIR/.root/b3 lib3:#v1.2')
    t.runs('ls $ROOTDIR/.root/b3/inhnat/x86_64-linux-gnu-native/binary-key')
    t.runs('ls $ROOTDIR/.root/b3/lib3/x86_64-linux-gnu-default/binary-key')

    # a different OS package list: another key for the native variant
    t.runs('cat $ROOTDIR/.root/b1/inhnat/x86_64-linux-gnu-native/binary-key > key1')
    t.sh('''cat >> scripts.d/inhnat.yaml <<'XEOF'
      - os@-make
XEOF''')
    t.runs('./scbi --deps --build-dir=$ROOTDIR/.root/b1 lib3:#v1.2')
    t.nruns('cmp key1 $ROOTDIR/.root/b1/inhnat/x86_64-linux-gnu-native/binary-key')
