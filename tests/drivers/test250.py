import os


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
    header-aliases:
      - WinSock2.h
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

    # nothing to install; the pkg-config files of the packages made
    # absolute (their prefix /xw64 in the sysroot), the libtool archives
    # removed, the CMake toolchain file written
    t.sh('''P=.root/builds/sysroot/x86_64-w64-mingw32/xw64
mkdir -p $P/lib/pkgconfig
printf 'prefix=/xw64\\nlibdir=${prefix}/lib\\nLibs: -L/xw64/lib -lz\\nCflags: -I/xw64/include\\n' > $P/lib/pkgconfig/zlib.pc
touch $P/lib/libz.la''')
    t.runs(f'./scbi {T} --plan=y250 sysroot yapp')
    t.ngrep('installing')
    t.grep('^CMake toolchain file: .*/.root/builds/sysroot/x86_64-w64-mingw32/toolchain.cmake$')
    t.runs('cat .root/builds/sysroot/x86_64-w64-mingw32/xw64/lib/pkgconfig/zlib.pc')
    t.clean_diff('''\
prefix=<pwd>/.root/builds/sysroot/x86_64-w64-mingw32/xw64
libdir=${prefix}/lib
Libs: -L<pwd>/.root/builds/sysroot/x86_64-w64-mingw32/xw64/lib -lz
Cflags: -I<pwd>/.root/builds/sysroot/x86_64-w64-mingw32/xw64/include
''')
    t.nruns('test -e .root/builds/sysroot/x86_64-w64-mingw32/xw64/lib/libz.la')
    # (without the emulator, wine being installed or not, nor the directory
    # of a cross compiler of the host: MSYS2 has x86_64-w64-mingw32-gcc)
    t.runs('grep -v "^#" .root/builds/sysroot/x86_64-w64-mingw32/toolchain.cmake | grep -v EMULATOR | cat -s'
           ' | sed -e "s| [^ ]*/x86_64-w64-mingw32 | |"')
    t.clean_diff('''\
set(CMAKE_SYSTEM_NAME Windows)
set(CMAKE_SYSTEM_PROCESSOR x86_64)

set(CMAKE_C_COMPILER x86_64-w64-mingw32-gcc)
set(CMAKE_CXX_COMPILER x86_64-w64-mingw32-g++)
set(CMAKE_Fortran_COMPILER x86_64-w64-mingw32-gfortran)
set(CMAKE_RC_COMPILER x86_64-w64-mingw32-windres)

set(CMAKE_FIND_ROOT_PATH <pwd>/.root/builds/sysroot/x86_64-w64-mingw32/xw64 <pwd>/.root/builds)
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)

if(DEFINED ENV{SCBI_CMAKE_TOOLCHAIN_INCLUDES})
  string(REPLACE ":" ";" _scbi_includes "$ENV{SCBI_CMAKE_TOOLCHAIN_INCLUDES}")
  foreach(_scbi_include IN LISTS _scbi_includes)
    if(_scbi_include AND EXISTS "${_scbi_include}")
      include("${_scbi_include}")
    endif()
  endforeach()
endif()
''')
    # a cross compiler in PATH: the directory of its target (its headers
    # and libraries) is a root too
    t.sh('''mkdir -p cc/bin cc/x86_64-w64-mingw32/include
touch cc/x86_64-w64-mingw32/include/windows.h cc/x86_64-w64-mingw32/include/winsock2.h
touch cc/x86_64-w64-mingw32/include/_mingw.h cc/x86_64-w64-mingw32/include/Real.h
mkdir -p .root/builds/sysroot/x86_64-w64-mingw32/xw64/include
touch .root/builds/sysroot/x86_64-w64-mingw32/xw64/include/zlib.h
printf '#!/bin/sh\\n' > cc/bin/x86_64-w64-mingw32-gcc
chmod +x cc/bin/x86_64-w64-mingw32-gcc
cp cc/bin/x86_64-w64-mingw32-gcc cc/bin/x86_64-w64-mingw32-gcc.exe
OLDPATH=$PATH
export PATH=$PWD/cc/bin:$PATH''')
    t.runs(f'./scbi {T} --plan=y250 sysroot yapp')
    t.runs('grep "CMAKE_FIND_ROOT_PATH " .root/builds/sysroot/x86_64-w64-mingw32/toolchain.cmake')
    t.clean_diff('''\
set(CMAKE_FIND_ROOT_PATH <pwd>/.root/builds/sysroot/x86_64-w64-mingw32/xw64 <pwd>/cc/x86_64-w64-mingw32 <pwd>/.root/builds)
''')
    # Windows target: the headers under the names with capitals of the
    # Windows sources (links to the lowercase headers, none hiding a real one)
    # (none on a case-insensitive file system: Windows, macOS)
    probe = os.path.join(t.root, 'case-probe')
    open(probe, 'w').close()
    sensitive = not os.path.exists(os.path.join(t.root, 'CASE-PROBE'))
    os.unlink(probe)
    if sensitive:
        t.runs('cd .root/builds/sysroot/x86_64-w64-mingw32/include-case && '
               'for f in *; do echo $f $(readlink $f); done')
        t.clean_diff('''\
WinSock2.h <pwd>/cc/x86_64-w64-mingw32/include/winsock2.h
Windows.h <pwd>/cc/x86_64-w64-mingw32/include/windows.h
Winsock2.h <pwd>/cc/x86_64-w64-mingw32/include/winsock2.h
Zlib.h <pwd>/.root/builds/sysroot/x86_64-w64-mingw32/xw64/include/zlib.h
''')
    else:
        t.is_(' '.join(os.listdir(os.path.join(t.root, '.root', 'builds', 'sysroot',
                                              'x86_64-w64-mingw32', 'include-case'))), '==', '')
    t.sh('export PATH=$OLDPATH')

    # a second time: the files already fixed are kept
    t.runs(f'./scbi {T} --plan=y250 sysroot yapp')
    t.runs('cat .root/builds/sysroot/x86_64-w64-mingw32/xw64/lib/pkgconfig/zlib.pc')
    t.clean_diff('''\
prefix=<pwd>/.root/builds/sysroot/x86_64-w64-mingw32/xw64
libdir=${prefix}/lib
Libs: -L<pwd>/.root/builds/sysroot/x86_64-w64-mingw32/xw64/lib -lz
Cflags: -I<pwd>/.root/builds/sysroot/x86_64-w64-mingw32/xw64/include
''')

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

    # the plug-ins of the tests-depends and all their dependencies; a
    # plug-in with a variant is no package
    t.sh('''cat > scripts.d/ytest.yaml <<'XEOF'
plugin: ytest

depends:
  - yvar/v1
  - os@-cunit

build: echo build
XEOF
cat > scripts.d/yvar.yaml <<'XEOF'
plugin: yvar

depends:
  common:
    - os@-zlib
  v1:
    - os@-png

build: echo build
XEOF
cat > scripts.d/ytop.yaml <<'XEOF'
plugin: ytop

tests-depends:
  - ytest

build: echo build
XEOF''')
    t.runs(f'./scbi {T} sysroot --list ytop')
    t.clean_diff('''\
mingw-cunit 2.1-3 (ytest)
mingw-png 1.6.59-2 (yvar)
mingw-png-tools 1.6.59-2 (yvar)
mingw-zlib 1.3.1-2 (yvar)
''')

    # upgrade: the new versions of the repository
    t.set('SCBI_TEST_SYSROOT_PKGS',
          'mingw-zlib=1.3.2-1 mingw-png=1.6.59-2 mingw-png-tools=1.6.59-2 mingw-cunit=2.1-3 mingw-qt=5.15.19-3')
    t.runs(f'./scbi {T} sysroot --upgrade')
    t.runs('grep mingw-zlib .root/builds/sysroot/x86_64-w64-mingw32/packages.lock')
    t.diff('''\
mingw-zlib 1.3.2-1
''')
