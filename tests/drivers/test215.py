def test(t):
    # the transports of the binary stores: binary-store-transports (two
    # schemes in one environment file, a built-in operation replaced)

    t.set('S', '$ROOTDIR/.root/stores')
    t.unset('SCBI_BINARY_STORE')
    t.sh('''cat > scripts.d/bsmod.yaml <<'XEOF'
plugin: bsmod

install: |-
  mkdir -p $PREFIX/lib/pkgconfig
  write $PREFIX/lib/pkgconfig/bsmod.pc:
      prefix=$PREFIX
XEOF''')

    def count(store):
        return f'ls {store}/x86_64-linux-gnu/bsmod 2>/dev/null | grep -c json || true'

    # two schemes, each with its transport
    t.sh('''cat > scripts.d/.env-two.yaml <<'XEOF'
binary-stores:
  - cpa://$SCBI_ROOT/stores/a
  - cpb://$SCBI_ROOT/stores/b
functions:
  copy-get:
    params: [ROOT, PATH, DEST]
    run: |-
      if is-file($ROOT/$PATH):
          cp $ROOT/$PATH $DEST
      else:
          return 1
  copy-put:
    params: [ROOT, FILE, PATH]
    run: |-
      mkdir -p $(dirname $ROOT/$PATH)
      cp $FILE $ROOT/$PATH
binary-store-transports:
  cpa:
    get: {params: [URL, PATH, DEST], run: "copy-get ${URL#cpa://} $PATH $DEST"}
    put: {params: [URL, FILE, PATH], run: "copy-put ${URL#cpa://} $FILE $PATH"}
    list: {params: [URL, DIR], run: "ls ${URL#cpa://}/$DIR"}
  cpb:
    get: {params: [URL, PATH, DEST], run: "copy-get ${URL#cpb://} $PATH $DEST"}
    put: {params: [URL, FILE, PATH], run: "copy-put ${URL#cpb://} $FILE $PATH"}
    list: {params: [URL, DIR], run: "ls ${URL#cpb://}/$DIR"}
XEOF''')
    t.runs('./scbi -e two --build-dir=$ROOTDIR/.root/a bsmod')
    t.runs(count('$S/a') + '; ' + count('$S/b'))
    t.clean_diff("""\
1
1
""")
    t.runs('./scbi -e two --build-dir=$ROOTDIR/.root/b bsmod')
    t.grep('trigger: from binary store cpa://')
    t.runs('./scbi binary-store -e two --list bsmod')
    t.grep('^cpa://.* (rw):')
    t.grep('^cpb://.* (rw):')

    # the second store only has it: read through the transport of cpb
    t.sh('rm -rf $S/a')
    t.runs('./scbi -e two --build-dir=$ROOTDIR/.root/c bsmod')
    t.grep('trigger: from binary store cpb://')
    t.runs(count('$S/a'))
    t.clean_diff("""\
1
""")

    # a built-in operation replaced: file:// read by a function (a marker
    # written), written by the built-in transport
    t.sh('''cat > scripts.d/.env-fget.yaml <<'XEOF'
binary-stores: [file://$SCBI_ROOT/stores/f]
binary-store-transports:
  file:
    get:
      params: [URL, PATH, DEST]
      run: |-
        append $SCBI_ROOT/stores/fget.log:
            $PATH
        if is-file(${URL#file://}/$PATH):
            cp ${URL#file://}/$PATH $DEST
        else:
            return 1
XEOF''')
    t.runs('./scbi -e fget --build-dir=$ROOTDIR/.root/d bsmod')
    t.runs('./scbi -e fget --build-dir=$ROOTDIR/.root/e bsmod')
    t.grep('trigger: from binary store file://')
    t.runs('grep -q "^x86_64-linux-gnu/bsmod/.*json$" $S/fget.log')
    t.runs('ls $S/f/x86_64-linux-gnu/bsmod | grep -c json')
    t.clean_diff("""\
1
""")

    # an error of the environment file
    t.sh('''cat > scripts.d/.env-bad.yaml <<'XEOF'
binary-store-transports:
  s3: {get: {run: return 1}}
XEOF''')
    t.nruns('./scbi -e bad --build-dir=$ROOTDIR/.root/f bsmod')
    t.grep('binary-store-transports: s3: put expected')
