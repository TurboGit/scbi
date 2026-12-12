def test(t):
    # the host@ dependencies of cross builds

    t.sh('''cat > scripts.d/.os-packages-t248.yaml <<'XEOF'
packages:
  os@-zlib:
    test: zlibpkg
XEOF
cat > scripts.d/xlib.yaml <<'XEOF'
plugin: xlib

depends:
  - os@-zlib

build-depends:
  - host@xtool

build: echo build $TARGET
XEOF
cat > scripts.d/xself.yaml <<'XEOF'
plugin: xself

build-depends:
  - if cross: host@xself

build: echo build $TARGET > $SCBI_BDIR/xself-$TARGET
XEOF
cat > scripts.d/xtool.yaml <<'XEOF'
plugin: xtool

build: echo build $TARGET
XEOF''')
    t.set('SCBI_OS_NAME', 'test')
    t.set('SCBI_TEST_PKGS', '')
    T = '--target=x86_64-w64-mingw32'

    # an OS package missing: the dependencies listed do not give a host@
    # module as an OS package
    t.nruns(f'./scbi {T} --deps xlib')
    t.grep('zlibpkg')
    t.ngrep('xtool not found')

    # a module needing its own build for the host (a code generator): not a
    # recursive dependency, the build for the host first
    t.runs(f'./scbi {T} --deps xself')
    t.ngrep('recursive')
    t.grep('Building xself for the host x86_64-linux-gnu')
    t.runs('cat .root/builds/xself-x86_64-linux-gnu .root/builds/xself-x86_64-w64-mingw32')
    t.diff('''\
build x86_64-linux-gnu
build x86_64-w64-mingw32
''')
