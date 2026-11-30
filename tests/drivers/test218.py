def test(t):
    # the asynchronous binary stores: the writes to a remote store queued,
    # done by an uploader in the background; --pending, --push, the
    # failed writes, async: no

    t.unset('SCBI_BINARY_STORE_ASYNC')
    t.binary_store_on()
    t.set('SCBI_BINARY_STORE_PUSH_GRACE', '0')
    t.set('SCBI_BINARY_STORE_PUSH_ATTEMPTS', '1')
    t.set('S', '$ROOTDIR/.root/stores')
    for m in ('bsmod', 'bsmod2'):
        t.sh(f'''cat > scripts.d/{m}.yaml <<'XEOF'
plugin: {m}

install: |-
  mkdir -p $PREFIX/lib/pkgconfig
  write $PREFIX/lib/pkgconfig/{m}.pc:
      prefix=$PREFIX
XEOF''')

    def count(store, module='bsmod'):
        return f'ls {store}/x86_64-linux-gnu/{module} 2>/dev/null | grep -c json || true'

    # a remote store (a transport of the environment file, slow) after a
    # local one; $FAIL makes its writes fail
    def env(name, stores):
        t.sh(f'''cat > scripts.d/.env-{name}.yaml <<'XEOF'
binary-stores:
{stores}
binary-store-transports:
  cpa:
    get:
      params: [URL, PATH, DEST]
      run: |-
        SRC = ${{URL#cpa://}}/$PATH
        if is-file($SRC):
            cp $SRC $DEST
        else:
            return 1
    put:
      params: [URL, FILE, PATH]
      run: |-
        if is-file($SCBI_ROOT/stores/fail):
            return 2
        sleep 3
        DST = ${{URL#cpa://}}/$PATH
        mkdir -p $(dirname $DST)
        cp $FILE $DST
    list: {{params: [URL, DIR], run: "ls ${{URL#cpa://}}/$DIR"}}
XEOF''')

    env('as', '  - file://$SCBI_ROOT/stores/local\n  - cpa://$SCBI_ROOT/stores/remote')
    env('remote', '  - cpa://$SCBI_ROOT/stores/remote')
    env('sync', '  - {url: "cpa://$SCBI_ROOT/stores/sync", async: no}')

    # the build does not wait: the local store written, the remote one
    # queued
    t.runs('./scbi -e as --build-dir=$ROOTDIR/.root/a bsmod')
    t.grep('binary store cpa://.*: queued')
    t.runs(count('$S/local') + '; ' + count('$S/remote'))
    t.clean_diff("""\
1
0
""")
    # the uploader started in the background takes the entry (else --push
    # below would write it itself, the uploader having nothing left)
    t.runs('for i in $(seq 100); do [[ -n $(ls $ROOTDIR/.root/a/.binstore-spool/inflight 2>/dev/null) ]] && break; '
           'sleep 0.1; done')
    t.runs('./scbi binary-store -e as --build-dir=$ROOTDIR/.root/a --pending')
    t.grep('^bsmod .* \\(queued\\|being written\\): cpa://')

    # --push: waits for the uploader, the remote store written
    t.runs('./scbi binary-store -e as --build-dir=$ROOTDIR/.root/a --push')
    t.grep('no write left')
    t.runs(count('$S/remote'))
    t.clean_diff("""\
1
""")
    t.runs('./scbi binary-store -e as --build-dir=$ROOTDIR/.root/a --pending')
    t.grep('no write queued')
    # the messages of the uploader
    t.runs('cat $(find $ROOTDIR/.root/a/.logs -name binary-store-push.log)')
    t.grep('bsmod: cpa://.* written (.*KiB, .*s)')

    # another sandbox: installed from the remote store
    t.runs('./scbi -e remote --build-dir=$ROOTDIR/.root/b bsmod')
    t.grep('trigger: from binary store cpa://')

    # a write failing: failed (one attempt here), reported at the next
    # run, written with --push --retry-failed
    t.sh('touch $S/fail')
    t.runs('./scbi -e as --build-dir=$ROOTDIR/.root/c bsmod2')
    t.grep('binary store cpa://.*: queued')
    t.nruns('./scbi binary-store -e as --build-dir=$ROOTDIR/.root/c --push')
    t.grep('1 write(s) left')
    t.runs('./scbi binary-store -e as --build-dir=$ROOTDIR/.root/c --pending')
    t.grep('^bsmod2 .* failed: cpa://.*1 attempt(s)')
    t.runs('./scbi -e as --build-dir=$ROOTDIR/.root/c bsmod2')
    t.grep('warning: binary store: 1 write(s) failed')
    t.sh('rm $S/fail')
    t.runs('./scbi binary-store -e as --build-dir=$ROOTDIR/.root/c --push --retry-failed')
    t.grep('1 failed write(s) queued again')
    t.grep('no write left')
    t.runs(count('$S/remote', 'bsmod2'))
    t.clean_diff("""\
1
""")

    # a parallel build: the writes of the workers queued, done by one
    # uploader
    t.runs('./scbi -e as --parallel --build-dir=$ROOTDIR/.root/d bsmod bsmod2 --force')
    t.runs('./scbi binary-store -e as --build-dir=$ROOTDIR/.root/d --push')
    t.grep('no write left')

    # async: no: written at once
    t.runs('./scbi -e sync --build-dir=$ROOTDIR/.root/e bsmod')
    t.ngrep('queued')
    t.runs(count('$S/sync'))
    t.clean_diff("""\
1
""")
