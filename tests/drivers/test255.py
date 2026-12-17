import sys
from pathlib import Path


def test(t):
    # scbi sysroot: the install scriptlets of the packages of the sysroot,
    # interpreted, their programs of the target run by the emulator
    # (SCBI_SYSROOT_EMULATOR: the Python of the tests here), once per
    # version (post_install, then post_upgrade for a newer one)

    t.sh('''cat > scripts.d/.os-packages-t255.yaml <<'XEOF'
distributions:
  xw:
    family: pacman
    targets:
      - "*-w64-mingw32"
    prefix: xw64
packages:
  os@-dot:
    test: dotpkg
    xw: mingw-dot
  os@-zlib:
    test: zlibpkg
    xw: mingw-zlib
XEOF
cat > scripts.d/zl.yaml <<'XEOF'
plugin: zl

depends:
  - os@-dot
  - os@-zlib

build: echo build
XEOF
S=.root/builds/sysroot/x86_64-w64-mingw32
#  a program of the target: a Python script, run by the emulator
mkdir -p $S/xw64/bin $S/xw64/lib
cat > $S/xw64/bin/mkconf.exe <<'XEOF'
import sys
if sys.argv[1:] == ["-fail"]:
    sys.exit(3)
open("xw64/lib/conf", "w").write("configured " + " ".join(sys.argv[1:]) + "\\n")
XEOF
#  the scriptlet of a package (pacman keeps it in its database entry)
scriptlet() {
    cat > $S/var/lib/pacman/local/$1/install <<'XEOF'
PFX=xw64

post_install() {
  echo "configuring $1"
  ${PFX}/bin/mkconf -c
  mkdir -p ${PFX}/etc
  cp -f ${PFX}/lib/conf ${PFX}/etc/conf
}

post_upgrade() {
  echo "upgrading from $2"
  post_install $1
}

post_remove() {
  cat << _EOF
  removed
_EOF
}
XEOF
}''')
    t.set('SCBI_OS_NAME', 'test')
    t.set('SCBI_TEST_SYSROOT_PKGS', 'mingw-dot=2.0-1 mingw-zlib=1.3.1-2')
    T = '--target=x86_64-w64-mingw32'
    S = '.root/builds/sysroot/x86_64-w64-mingw32'

    # installed, no scriptlet
    t.set('SCBI_SYSROOT_EMULATOR', 'none')
    t.runs(f'./scbi {T} sysroot zl')
    t.grep('^installing mingw-dot 2.0-1$')
    t.ngrep('scriptlet')

    # a scriptlet, no emulator: not run, reported
    t.sh('scriptlet mingw-dot-2.0-1')
    t.runs(f'./scbi {T} sysroot zl')
    t.grep('^warning: the install scriptlets of 1 packages not run: no emulator for x86_64-w64-mingw32 '
           '[(]SCBI_SYSROOT_EMULATOR[)]$')

    # run once for a package installed before (post_install), the program of
    # the target by the emulator in the root of the sysroot
    t.set('SCBI_SYSROOT_EMULATOR', Path(sys.executable).as_posix())
    t.runs(f'./scbi {T} sysroot zl')
    t.grep('^post_install mingw-dot 2.0-1$')
    t.grep('^configuring 2.0-1$')
    t.ngrep('warning')
    t.runs(f'cat {S}/xw64/etc/conf {S}/var/lib/pacman/scbi-scriptlets')
    t.diff('''\
configured -c
mingw-dot 2.0-1
''')
    t.runs(f'./scbi {T} sysroot zl')
    t.ngrep('post_install')

    # a newer version: post_upgrade, with the new and the old versions
    t.set('SCBI_TEST_SYSROOT_PKGS', 'mingw-dot=2.1-1 mingw-zlib=1.3.1-2')
    t.runs(f'./scbi {T} sysroot --upgrade')
    t.sh('scriptlet mingw-dot-2.1-1')
    t.runs(f'./scbi {T} sysroot zl')
    t.grep('^post_upgrade mingw-dot 2.1-1$')
    t.grep('^upgrading from 2.0-1$')
    t.grep('^configuring 2.1-1$')
    t.runs(f'cat {S}/var/lib/pacman/scbi-scriptlets')
    t.diff('mingw-dot 2.1-1\n')

    # a scriptlet which cannot be interpreted: not run, reported each time
    t.sh(f'''printf 'post_install() {{\\n  echo $(date)\\n}}\\n' > {S}/var/lib/pacman/local/mingw-zlib-1.3.1-2/install''')
    t.runs(f'./scbi {T} sysroot zl')
    t.grep('^warning: mingw-zlib: install scriptlet not run: command substitution [(][$][(][.][.][.][)][)] '
           'not supported$')
    t.runs(f'./scbi {T} sysroot zl')
    t.grep('^warning: mingw-zlib: install scriptlet not run')

    # a program of the target failing: reported, run again the next time
    t.sh(f'''printf 'post_install() {{\\n  xw64/bin/mkconf -fail\\n}}\\n' > {S}/var/lib/pacman/local/mingw-zlib-1.3.1-2/install''')
    t.runs(f'./scbi {T} sysroot zl')
    t.grep('^warning: mingw-zlib: install scriptlet failed: xw64/bin/mkconf -fail [(]status 3[)]$')
    t.runs(f'cat {S}/var/lib/pacman/scbi-scriptlets')
    t.diff('mingw-dot 2.1-1\n')
    # fixed: run
    t.sh(f'''printf 'post_install() {{\\n  xw64/bin/mkconf zlib\\n}}\\n' > {S}/var/lib/pacman/local/mingw-zlib-1.3.1-2/install''')
    t.runs(f'./scbi {T} sysroot zl')
    t.grep('^post_install mingw-zlib 1.3.1-2$')
    t.runs(f'cat {S}/xw64/lib/conf {S}/var/lib/pacman/scbi-scriptlets')
    t.diff('''\
configured zlib
mingw-dot 2.1-1
mingw-zlib 1.3.1-2
''')
