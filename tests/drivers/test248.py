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
cat > scripts.d/xgen.yaml <<'XEOF'
plugin: xgen

env:
  _:
    - set-var XGEN_VARIANT default
  win:
    - set-var XGEN_VARIANT win

build: echo build $TARGET
XEOF
cat > scripts.d/xuse.yaml <<'XEOF'
plugin: xuse

build-depends:
  - host@xgen

build: echo $XGEN_VARIANT > $SCBI_BDIR/xuse-xgen
XEOF
#  a group for cross builds only: the variant win of xgen
cat > scripts.d/.plan-x248 <<'XEOF'
[ = cross
        xgen/win
]
XEOF
cat > scripts.d/xa.yaml <<'XEOF'
plugin: xa

with-variants:
  native:
    packages:
      - os@-zlib
    env:
      - set-var XA_ROOT_DIR /usr/xa

build: echo build xa
XEOF
cat > scripts.d/xenv.yaml <<'XEOF'
plugin: xenv

depends:
  - xa/native

build: echo XA_ROOT_DIR=$XA_ROOT_DIR > $SCBI_BDIR/xenv-$TARGET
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

    # the variant of a host@ module is the one of the plan for the host: the
    # group for cross builds does not apply to it (the OS of the machine: the
    # discriminants of the fake OS have no cross)
    t.unset('SCBI_OS_NAME')
    t.runs(f'./scbi {T} --plan=x248 show --module-ref:variant xgen')
    t.diff('win')
    t.runs(f'./scbi {T} --plan=x248 --deps xuse')
    t.ngrep('not built for')
    t.runs('ls -d .root/builds/xgen/x86_64-linux-gnu-*')
    t.diff('.root/builds/xgen/x86_64-linux-gnu-default\n')
    t.runs('cat .root/builds/xuse-xgen')
    t.diff('default\n')

    # the environment of a with-variant applies in a cross build too
    t.set('SCBI_OS_NAME', 'test')
    t.set('SCBI_TEST_PKGS', 'zlibpkg=1.2')
    t.runs(f'./scbi {T} xenv')
    t.runs('./scbi xenv')
    t.runs('cat .root/builds/xenv-x86_64-w64-mingw32 .root/builds/xenv-x86_64-linux-gnu')
    t.diff('''\
XA_ROOT_DIR=/usr/xa
XA_ROOT_DIR=/usr/xa
''')
