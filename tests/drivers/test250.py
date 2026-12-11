def test(t):
    # scbi sysroot: the packages of the target distribution needed by the
    # modules installed in the sysroot (a fake repository in the testsuite:
    # SCBI_TEST_SYSROOT_PKGS), the lock list, --list, --lock, --upgrade

    t.sh('''cat > scripts.d/.os-packages-t250.yaml <<'XEOF'
distributions:
  xw:
    family: pacman
    targets:
      - "*-w64-mingw32"
    prefix: xw64
packages:
  os@-zlib:
    test: zlibpkg
    xw: mingw-zlib
  os@-png:
    test: pngpkg
    xw: mingw-png mingw-png-tools
  os@-swig:
    test: swigpkg
    xw: mingw-swig
  os@-cunit:
    test: cunitpkg
    xw: mingw-cunit
  os@-qt:
    test: qtpkg
    xw: mingw-qt
XEOF
cat > scripts.d/ylib.yaml <<'XEOF'
plugin: ylib

depends:
  - os@-zlib

build: echo build
XEOF
cat > scripts.d/yapp.yaml <<'XEOF'
plugin: yapp

depends:
  - ylib
  - yqt
  - os@-png

build-depends:
  - os@-swig
  - host@yhost

tests-depends:
  - os@-cunit

build: echo build
XEOF
cat > scripts.d/yhost.yaml <<'XEOF'
plugin: yhost

depends:
  - os@-qt

build: echo build
XEOF
cat > scripts.d/yqt.yaml <<'XEOF'
plugin: yqt

with-variants:
  native:
    packages:
      - os@-qt

build: echo build
XEOF
cat > scripts.d/.plan-y250 <<'XEOF'
yqt/auto
XEOF''')
    t.set('SCBI_OS_NAME', 'test')
    t.set('SCBI_TEST_PKGS', 'swigpkg=4.1 qtpkg=5.15')
    t.set('SCBI_TEST_SYSROOT_PKGS',
          'mingw-zlib=1.3.1-2 mingw-png=1.6.59-2 mingw-png-tools=1.6.59-2 mingw-cunit=2.1-3 mingw-qt=5.15.19-3')
    T = '--target=x86_64-w64-mingw32'

    # a cross build with a target distribution is needed
    t.nruns('./scbi sysroot yapp')
    t.grep('error: no target distribution')

    # the packages needed: depends and tests-depends of the modules and of
    # their dependencies, for the target distribution; not the build-depends
    # (host), not the host@ modules (built for the host); the native variant
    # of a module in auto mode
    t.runs(f'./scbi {T} --plan=y250 sysroot --list yapp')
    t.diff('''\
mingw-cunit - (yapp)
mingw-png - (yapp)
mingw-png-tools - (yapp)
mingw-qt - (yqt)
mingw-zlib - (ylib)
''')

    # installed with the lock list
    t.runs(f'./scbi {T} --plan=y250 sysroot yapp')
    t.grep('^installing mingw-zlib 1.3.1-2$')
    t.grep('^5 packages in .*/.root/builds/sysroot/x86_64-w64-mingw32 [(]packages.lock[)]$')
    t.runs('cat .root/builds/sysroot/x86_64-w64-mingw32/packages.lock')
    t.diff('''\
mingw-cunit 2.1-3
mingw-png 1.6.59-2
mingw-png-tools 1.6.59-2
mingw-qt 5.15.19-3
mingw-zlib 1.3.1-2
''')
    t.runs(f'./scbi {T} --plan=y250 sysroot --list yapp')
    t.grep('^mingw-zlib 1.3.1-2 [(]ylib[)]$')

    # the native variant is now used (the target package), the build finds
    # its packages
    t.runs(f'./scbi {T} --plan=y250 show --module-ref:variant yqt')
    t.diff('native')
    t.runs(f'./scbi {T} --plan=y250 --deps yapp')

    # the directory of the packages in the sysroot
    t.runs(f'./scbi {T} shell --run="echo \\$SCBI_SYSROOT_PREFIX" ylib')
    t.grep('/.root/builds/sysroot/x86_64-w64-mingw32/xw64$')

    # nothing to install
    t.runs(f'./scbi {T} --plan=y250 sysroot yapp')
    t.ngrep('installing')

    # an unknown package
    t.sh('''cat >> scripts.d/ylib.yaml <<'XEOF'

tests-depends:
  - os@-nosuch
XEOF
cat >> scripts.d/.os-packages-t250.yaml <<'XEOF'
  os@-nosuch:
    xw: mingw-nosuch
XEOF''')
    t.nruns(f'./scbi {T} sysroot ylib')
    t.grep('error: target not found: mingw-nosuch')
    t.sh("sed -i '/tests-depends/,$d' scripts.d/ylib.yaml")

    # a lock list installs the packages at its versions
    t.sh('cp .root/builds/sysroot/x86_64-w64-mingw32/packages.lock lock.txt')
    t.sh('rm -rf .root/builds/sysroot')
    t.runs(f'./scbi {T} sysroot --lock=lock.txt')
    t.grep('^5 packages in ')
    t.runs('diff lock.txt .root/builds/sysroot/x86_64-w64-mingw32/packages.lock')

    # a version no longer in the repository
    t.sh("sed -i 's/mingw-zlib 1.3.1-2/mingw-zlib 1.3.0-1/' lock.txt")
    t.nruns(f'./scbi {T} sysroot --lock=lock.txt')
    t.grep('error: mingw-zlib 1.3.0-1: not in the repository')

    # upgrade: the new versions of the repository
    t.set('SCBI_TEST_SYSROOT_PKGS',
          'mingw-zlib=1.3.2-1 mingw-png=1.6.59-2 mingw-png-tools=1.6.59-2 mingw-cunit=2.1-3 mingw-qt=5.15.19-3')
    t.runs(f'./scbi {T} sysroot --upgrade')
    t.runs('grep mingw-zlib .root/builds/sysroot/x86_64-w64-mingw32/packages.lock')
    t.diff('''\
mingw-zlib 1.3.2-1
''')
