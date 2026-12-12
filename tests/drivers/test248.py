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
