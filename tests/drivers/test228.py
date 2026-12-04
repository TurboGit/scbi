import pytest


@pytest.mark.requires("bwrap")
def test(t):
    # --check-deps:isolate: the commands of the steps run in a bwrap
    # namespace holding only the dependencies

    t.sh('''cat > scripts.d/iso.yaml <<'XEOF'
plugin: iso

depends:
  ok:
    - lib1
  write:
    - lib1

build:
  _: |-
    cat $SCBI_PREFIX/include/lib1.h > copy.h
  ok: |-
    cat $SCBI_PREFIX/include/lib1.h > copy.h
    cat $SCBI_BDIR/lib1/$SCBI_TARGET-default/install/include/lib1.h > copy2.h
  home: |-
    find $HOME -mindepth 1 -maxdepth 1 > home.txt
    touch $HOME/cache-scbi-test228.txt
  write: echo nothing

install:
  _: echo nothing
  write: touch $SCBI_PREFIX/iso.txt
XEOF''')
    t.runs('./scbi lib1')

    # not isolated: the file of lib1 (not a dependency) is read
    t.runs('./scbi --check-deps iso')

    # isolated: the global install directory holds only the
    # dependencies: no lib1.h
    t.nruns('./scbi --check-deps:isolate --force iso')
    t.grep('No such file or directory')
    t.grep('note: built isolated (--check-deps:isolate)')

    # the built-in commands of the command language and the redirections
    # are done by the driver (not isolated): only the external commands
    # are

    # the namespace is in the logs of the module
    t.runs('grep -c -- "--tmpfs" .root/builds/iso/x86_64-linux-gnu-default/logs/isolate')
    t.ngrep('^0$')

    # a dependency: in the view of the global install directory and in
    # the sandbox
    t.runs('./scbi --check-deps:isolate iso/ok')
    t.ngrep('not a dependency')
    t.runs('cmp .root/builds/iso/x86_64-linux-gnu-ok/build/copy.h .root/builds/install/include/lib1.h')
    t.runs('cmp .root/builds/iso/x86_64-linux-gnu-ok/build/copy2.h .root/builds/install/include/lib1.h')

    # $HOME: empty and private (written, discarded)
    t.runs('./scbi --check-deps:isolate iso/home')
    t.runs('cat .root/builds/iso/x86_64-linux-gnu-home/build/home.txt | wc -l')
    t.grep('^0$')
    t.nruns('test -e "$HOME/cache-scbi-test228.txt"')

    # a write outside the sandbox: an error (the view of the global
    # install directory is read-only)
    t.nruns('./scbi --check-deps:isolate iso/write')
    t.grep('Read-only file system')
    t.nruns('test -e .root/builds/install/iso.txt')

    # not isolated: works
    t.runs('./scbi iso/write')
    t.runs('rm .root/builds/install/iso.txt')


@pytest.mark.requires("bwrap", "strace")
def test_trace(t):
    # --check-deps:isolate with --check-deps:trace: the files looked for
    # in vain because hidden are reported

    t.sh('''cat > scripts.d/iso.yaml <<'XEOF'
plugin: iso

depends:
  ok:
    - lib1

build:
  _: |-
    cat $SCBI_PREFIX/include/lib1.h > copy.h
  ok: |-
    cat $SCBI_PREFIX/include/lib1.h > copy.h
  stale: |-
    cat $SCBI_PREFIX/include/stale.h > copy.h || true
XEOF''')
    t.runs('./scbi lib1')

    # the build fails: the file of lib1 hidden is reported
    t.nruns('./scbi --check-deps:isolate --check-deps:trace iso')
    t.grep('warning: uses lib1, not a dependency: <sandbox>/install/include/lib1.h (hidden)')

    # an error with :error
    t.nruns('./scbi --check-deps:isolate --check-deps:trace --check-deps:error iso')
    t.grep('error: uses lib1, not a dependency: <sandbox>/install/include/lib1.h (hidden)')

    # a dependency: nothing reported, not unused
    t.runs('./scbi --check-deps:isolate --check-deps:trace iso/ok')
    t.ngrep('not a dependency')
    t.ngrep('may not be needed')

    # a file of the global install directory installed by no module
    t.sh('echo stale > .root/builds/install/include/stale.h')
    t.runs('./scbi --check-deps:isolate --check-deps:trace iso/stale')
    t.grep('warning: uses files installed by no module of the sandbox (hidden): <sandbox>/install/include/stale.h')

    # the ini key: the modes combined
    t.sh('''printf "check-deps = isolate,trace\\n" > .scbi''')
    t.nruns('./scbi --force iso')
    t.grep('warning: uses lib1, not a dependency: <sandbox>/install/include/lib1.h (hidden)')


@pytest.mark.requires("bwrap")
def test_hook(t):
    # the isolate hook: paths bound read-write, or none

    t.sh('''mkdir -p extra; echo data > extra/data.txt
cat > scripts.d/iso.yaml <<'XEOF'
plugin: iso

isolate:
  _:
    - $ROOTDIR/extra
  none: none

build:
  _: |-
    cat $ROOTDIR/extra/data.txt > copy.txt
    touch $ROOTDIR/extra/out.txt
  none: |-
    cat $SCBI_PREFIX/include/lib1.h > copy.h
XEOF''')
    t.runs('./scbi lib1')

    t.runs('./scbi --check-deps:isolate iso')
    t.runs('test -e extra/out.txt')

    # none: not isolated
    t.runs('./scbi --check-deps:isolate iso/none')
    t.grep('note: isolate hook none, built without isolation')

    # $SCBI_ISOLATE_PATHS
    t.sh('''sed -i '/^isolate:/,/^  none: none/d' scripts.d/iso.yaml''')
    t.nruns('./scbi --check-deps:isolate --force iso')
    t.runs('SCBI_ISOLATE_PATHS=$ROOTDIR/extra ./scbi --check-deps:isolate --force iso')


@pytest.mark.requires("bwrap")
def test_views(t):
    # the global install directories: an overlay of the installations of
    # the dependencies (several in the same directory, one in a directory
    # inside another one), the other modules not there

    t.sh('''for m in pa pb pc; do
cat > scripts.d/$m.yaml <<XEOF
plugin: $m

install: |-
  make-dir \\$PREFIX/include
  write \\$PREFIX/include/$m.h:
      $m
XEOF
done
cat > scripts.d/pd.yaml <<'XEOF'
plugin: pd

prefix: $SCBI_PREFIX/sub

install: |-
  make-dir $PREFIX/include
  write $PREFIX/include/pd.h:
      pd
XEOF
cat > scripts.d/pe.yaml <<'XEOF'
plugin: pe

prefix: $SCBI_PREFIX/other

install: |-
  make-dir $PREFIX/include
  write $PREFIX/include/pe.h:
      pe
XEOF
cat > scripts.d/views.yaml <<'XEOF'
plugin: views

depends:
  - pa
  - pb
  - pd

build: |-
  cat $SCBI_PREFIX/include/pa.h $SCBI_PREFIX/include/pb.h $SCBI_PREFIX/sub/include/pd.h > all.h
  find $SCBI_PREFIX -name "*.h" > found.txt
XEOF''')
    t.runs('./scbi pa pb pc pd pe')
    t.runs('ls .root/builds/install/include .root/builds/install/sub/include .root/builds/install/other/include')

    t.runs('./scbi --check-deps:isolate views')
    t.runs('sort .root/builds/views/x86_64-linux-gnu-default/build/found.txt | sed "s|.*/builds/||"')
    t.diff("""\
install/include/pa.h
install/include/pb.h
install/sub/include/pd.h
""")
    t.runs('cat .root/builds/views/x86_64-linux-gnu-default/logs/isolate | grep -c -- "--overlay-src"')
    t.grep('^3$')


@pytest.mark.requires("bwrap")
def test_network(t):
    # the network is cut for the config, build and install steps (the
    # loopback only), not for the tests nor with an isolate hook network

    t.sh('''cat > scripts.d/net.yaml <<'XEOF'
plugin: net

isolate:
  keep:
    - network

build: cat /proc/net/dev > build-dev.txt

tests: cat /proc/net/dev > tests-dev.txt
XEOF
interfaces() { tail -n +3 "$1" | cut -d: -f1 | tr -d " " | sort; }
export -f interfaces''')
    t.runs('./scbi --check-deps:isolate --tests net')
    t.runs('interfaces .root/builds/net/x86_64-linux-gnu-default/build/build-dev.txt')
    t.diff("""\
lo
""")
    t.runs('diff <(interfaces .root/builds/net/x86_64-linux-gnu-default/build/tests-dev.txt)'
           ' <(interfaces /proc/net/dev)')

    # kept
    t.runs('./scbi --check-deps:isolate net/keep')
    t.runs('diff <(interfaces .root/builds/net/x86_64-linux-gnu-keep/build/build-dev.txt)'
           ' <(interfaces /proc/net/dev)')


@pytest.mark.requires("bwrap", "strace")
def test_network_trace(t):
    # with trace: the connections to the network of the config, build and
    # install steps are reported (not the loopback, not the tests)

    t.sh('''cat > scripts.d/net.yaml <<'XEOF'
plugin: net

isolate:
  keep:
    - network

build:
  _: |-
    timeout 2 bash -c "exec 3<>/dev/tcp/192.0.2.1/80" || true
  local: |-
    timeout 2 bash -c "exec 3<>/dev/tcp/127.0.0.1/9" || true
  keep: |-
    timeout 2 bash -c "exec 3<>/dev/tcp/192.0.2.1/80" || true

tests: |-
  timeout 2 bash -c "exec 3<>/dev/tcp/192.0.2.2/80" || true
XEOF''')
    t.runs('./scbi --check-deps:isolate --check-deps:trace --tests net')
    t.grep('warning: uses the network (cut by the isolation): 192.0.2.1:80$')
    t.ngrep('192.0.2.2')

    # the loopback: not the network
    t.runs('./scbi --check-deps:isolate --check-deps:trace net/local')
    t.ngrep('uses the network')

    # allowed by the isolate hook: not reported
    t.runs('./scbi --check-deps:isolate --check-deps:trace net/keep')
    t.ngrep('uses the network')

    # not isolated: reported too
    t.runs('./scbi --check-deps:trace --force net')
    t.grep('warning: uses the network: 192.0.2.1:80$')
