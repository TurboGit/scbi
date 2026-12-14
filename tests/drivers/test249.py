def test(t):
    # cross build with a target distribution: the os@ dependencies of the
    # depends / tests-depends are packages of the target distribution
    # (installed in the sysroot), the ones of the build-depends packages of
    # the host

    t.sh('''cat > scripts.d/.os-packages-t249.yaml <<'XEOF'
distributions:
  xw:
    family: pacman
    targets:
      - "*-w64-mingw32"
packages:
  os@-zlib:
    test: zlibpkg
    xw: mingw-zlib
  os@-swig:
    test: swigpkg
    xw: mingw-swig
  os@-cunit:
    test: cunitpkg
    xw: mingw-cunit
XEOF
cat > scripts.d/xlib.yaml <<'XEOF'
plugin: xlib

depends:
  - os@-zlib

build-depends:
  - os@-swig

tests-depends:
  - os@-cunit

build: echo build $TARGET

tests: echo tests
XEOF
cat > scripts.d/xa.yaml <<'XEOF'
plugin: xa

with-variants:
  native:
    packages:
      - os@-zlib

build: echo build xa
XEOF
#  a pacman database in the sysroot: one directory per package
mkpkg() {
    mkdir -p .root/builds/sysroot/x86_64-w64-mingw32/var/lib/pacman/local/$1-$2
    printf '%%NAME%%\\n%s\\n\\n%%VERSION%%\\n%s\\n' $1 $2 \\
        > .root/builds/sysroot/x86_64-w64-mingw32/var/lib/pacman/local/$1-$2/desc
}''')
    t.set('SCBI_OS_NAME', 'test')
    t.set('SCBI_TEST_PKGS', 'zlibpkg=1.2 swigpkg=4.1 cunitpkg=2.1')
    T = '--target=x86_64-w64-mingw32'

    # the target distribution and its discriminant
    t.runs(f'./scbi {T} --stat')
    t.grep('^target distribution   : xw [(]0 packages in .*/.root/builds/sysroot/x86_64-w64-mingw32[)]$')
    t.grep('target-xw')
    t.runs('./scbi --stat')
    t.ngrep('target distribution')
    t.ngrep('target-xw')

    # the first distribution matching: mgw of the table of the driver for
    # the UCRT runtime
    t.runs('./scbi --target=x86_64-w64-mingw32ucrt --stat')
    t.grep('^target distribution   : mgw ')

    # nothing in the sysroot: the target package is missing, not the host
    # tool (build-depends)
    t.nruns(f'./scbi {T} xlib')
    t.grep('error: mingw-zlib should be installed in the sysroot .*/sysroot/x86_64-w64-mingw32$')
    t.ngrep('swig')

    # installed in the sysroot
    t.sh('mkpkg mingw-zlib 1.3.1-2')
    t.runs(f'./scbi {T} xlib')
    t.grep('build completed')
    t.runs(f'./scbi {T} --stat')
    t.grep('^target distribution   : xw [(]1 packages in ')

    # the packages listed: the target ones, the host ones for build-depends
    t.runs(f'./scbi show {T} --depends:full --externals:only xlib')
    t.grep('mingw-zlib')
    t.grep('swigpkg')
    t.ngrep('zlibpkg')
    t.ngrep('mingw-swig')

    # a test dependency is a target package too
    t.nruns(f'./scbi {T} --force --tests xlib')
    t.grep('error: mingw-cunit should be installed in the sysroot ')
    t.sh('mkpkg mingw-cunit 2.1-3')
    t.runs(f'./scbi {T} --force --tests xlib')
    t.grep('^tests$')

    # a native build: the packages of the host
    t.runs('./scbi show --depends:full --externals:only xlib')
    t.grep('zlibpkg')
    t.grep('swigpkg')
    t.ngrep('mingw-')
    t.runs('./scbi xlib')

    # a target without target distribution: the packages of the host
    t.runs('./scbi --target=aarch64-linux-gnu show --depends:full --externals:only xlib')
    t.grep('zlibpkg')
    t.ngrep('mingw-')

    # the target distribution given
    t.set('SCBI_TARGET_OS_NAME', 'xw')
    t.runs('./scbi --target=aarch64-linux-gnu show --depends:full --externals:only xlib')
    t.grep('mingw-zlib')
    t.grep('swigpkg')
    t.set('SCBI_TARGET_OS_NAME', 'nosuch')
    t.nruns(f'./scbi {T} xlib')
    t.grep('error: unknown target distribution nosuch [(]SCBI_TARGET_OS_NAME[)]')
    # none: no target distribution, the packages of the host
    t.set('SCBI_TARGET_OS_NAME', 'none')
    t.runs(f'./scbi {T} show --depends:full --externals:only xlib')
    t.grep('zlibpkg')
    t.ngrep('mingw-')
    t.runs(f'./scbi {T} --stat')
    t.ngrep('target distribution')
    t.unset('SCBI_TARGET_OS_NAME')

    # the auto variant checks the packages of the target distribution
    t.runs(f'./scbi {T} xa/auto')
    t.grep('xa.* using native variant')
    t.grep('mingw-zlib 1.3.1 used')
    t.runs('./scbi xa/auto')
    t.grep('xa.* using native variant')
    t.grep('zlibpkg 1.2 used')
