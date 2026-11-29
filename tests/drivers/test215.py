import os
import shutil

SFTP_SERVER = next((p for p in ("/usr/lib/openssh/sftp-server", "/usr/libexec/openssh/sftp-server",
                                "/usr/libexec/sftp-server", "/usr/lib/ssh/sftp-server") if os.path.exists(p)), None)


def test(t):
    # the transports of the binary stores: binary-store-transports (two
    # schemes in one environment file, a built-in operation replaced, the
    # options of a built-in transport), ssh:// and sftp://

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

    # ssh://: an ssh running the commands here, its arguments logged; the
    # options of the transport before the ones of the user
    t.sh('mkdir -p $ROOTDIR/.root/bin && cat > $ROOTDIR/.root/bin/ssh <<XEOF\n'
         '#!/bin/bash\n'
         'echo "\\$@" >> $S/ssh.log\n'
         'while [[ \\$1 != -- ]]; do shift; done\n'
         'shift 2\n'
         'exec sh -c "\\$*"\n'
         'XEOF\n'
         'chmod +x $ROOTDIR/.root/bin/ssh')
    t.sh('export PATH=$ROOTDIR/.root/bin:$PATH')
    t.sh('''cat > scripts.d/.env-ssh.yaml <<'XEOF'
binary-stores: [ssh://me@host:2222$SCBI_ROOT/stores/ssh]
binary-store-transports:
  ssh:
    options: -o StrictHostKeyChecking=yes
XEOF''')
    t.set('SCBI_BINARY_STORE_SSH_OPTIONS', '-o ConnectTimeout=7')
    t.runs('./scbi -e ssh --build-dir=$ROOTDIR/.root/g bsmod')
    t.runs(count('$S/ssh'))
    t.clean_diff("""\
1
""")
    t.runs('./scbi -e ssh --build-dir=$ROOTDIR/.root/h bsmod')
    t.grep('trigger: from binary store ssh://me@host:2222')
    t.runs('head -1 $S/ssh.log')
    t.grep('^-p 2222 -o StrictHostKeyChecking=yes -o ConnectTimeout=7 -o BatchMode=yes .*-- me@host sh -c')
    t.runs('./scbi binary-store -e ssh --list bsmod')
    t.grep('^ssh://.* (rw):')
    t.grep('bsmod .* relocatable')
    t.unset('SCBI_BINARY_STORE_SSH_OPTIONS')
    t.runs('ls -a $S/ssh/x86_64-linux-gnu/bsmod | grep -c "^\\.put-" || true')
    t.clean_diff("""\
0
""")

    # sftp://: the sftp client talking to a local sftp-server
    if SFTP_SERVER is None or shutil.which("sftp") is None:
        return
    t.sh(f'cat > $ROOTDIR/.root/bin/sftp <<XEOF\n'
         '#!/bin/bash\n'
         f'exec {shutil.which("sftp")} -q -b - -D {SFTP_SERVER}\n'
         'XEOF\n'
         'chmod +x $ROOTDIR/.root/bin/sftp')
    t.set('SCBI_BINARY_STORE', 'sftp://host$S/sftp')
    t.runs('./scbi --build-dir=$ROOTDIR/.root/i bsmod')
    t.runs(count('$S/sftp'))
    t.clean_diff("""\
1
""")
    t.runs('./scbi --build-dir=$ROOTDIR/.root/j bsmod')
    t.grep('trigger: from binary store sftp://host')
    t.runs('./scbi binary-store --list bsmod')
    t.grep('^sftp://.* (rw):')
