"""The install scriptlets of the packages of a sysroot (scbi/scriptlet.py)."""

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scbi.scriptlet import Scriptlet, ScriptletError, parse


class Recorder:
    """Replaces subprocess.run: records the programs run (relative to the
    sysroot), their status from a table."""

    def __init__(self, root, status=None, effect=None):
        self.root = str(root)
        self.calls = []
        self.envs = []
        self.redirs = []
        self.status = status or {}
        self.effect = effect

    def __call__(self, argv, cwd=None, env=None, stdout=None, stderr=None):
        assert cwd == self.root
        argv = [os.path.relpath(a, self.root).replace(os.sep, "/") if a.startswith(self.root) else a
                for a in argv]
        self.calls.append(argv)
        self.envs.append(env)
        self.redirs.append((stdout, stderr))
        if self.effect:
            self.effect(argv)
        return SimpleNamespace(returncode=self.status.get(argv[1], 0))


@pytest.fixture
def root(tmp_path):
    (tmp_path / "pfx" / "bin").mkdir(parents=True)
    for prog in ("tool", "other"):
        (tmp_path / "pfx" / "bin" / f"{prog}.exe").write_text("")
    return tmp_path


def run(root, text, func="post_install", args=("1.0",), env=None, **kw):
    rec = Recorder(root, **{k: v for k, v in kw.items() if k in ("status", "effect")})
    s = Scriptlet(text, root, ["emu"], ["pfx/bin"], env=env if env is not None else {}, run=rec, windows=True)
    status = s.call(func, list(args)) if s.has(func) else None
    return s, rec, status


# ---------------------------------------------------------------- programs


def test_program_of_the_target(root):
    s, rec, status = run(root, """\
PFX=pfx

post_install() {
  ${PFX}/bin/tool -c
}

post_upgrade() {
  post_install
}
""")
    assert status == 0 and s.failures == []
    assert rec.calls == [["emu", "pfx/bin/tool.exe", "-c"]]
    _, rec, _ = run(root, "PFX=pfx\npost_install() { $PFX/bin/tool; }\npost_upgrade() { post_install; }\n",
                    func="post_upgrade", args=("2.0", "1.0"))
    assert rec.calls == [["emu", "pfx/bin/tool.exe"]]


def test_program_names(root):
    # with .exe, without path (the bin directories), absolute in the chroot
    _, rec, _ = run(root, "post_install() {\n pfx/bin/tool.exe a\n other b\n /pfx/bin/tool c\n}\n")
    assert rec.calls == [["emu", "pfx/bin/tool.exe", "a"], ["emu", "pfx/bin/other.exe", "b"],
                         ["emu", "pfx/bin/tool.exe", "c"]]


def test_program_failure(root):
    s, rec, status = run(root, "post_install() {\n  pfx/bin/tool x\n  pfx/bin/other y\n}\n",
                         status={"pfx/bin/tool.exe": 3})
    assert status == 0
    assert s.failures == ["pfx/bin/tool x (status 3)"]
    assert len(rec.calls) == 2


def test_environment_of_the_programs(root):
    _, rec, _ = run(root, "export LC_ALL=C\nA=1\npost_install() {\n  B=2 pfx/bin/tool\n}\n",
                    env={"HOME": "/h"})
    env = rec.envs[0]
    assert env["LC_ALL"] == "C" and env["B"] == "2" and env["HOME"] == "/h"
    assert "A" not in env


def test_redirections(root):
    _, rec, _ = run(root, "post_install() {\n  pfx/bin/tool >/dev/null 2>&1\n  pfx/bin/tool 2>/dev/null\n}\n")
    import subprocess
    assert rec.redirs[0] == (subprocess.DEVNULL, subprocess.DEVNULL)
    assert rec.redirs[1] == (None, subprocess.DEVNULL)


# ---------------------------------------------------------------- the shell


def test_expansions(root, capsys):
    run(root, r"""
X=a
EMPTY=
post_install() {
  local Y="b  c"
  echo $X "$Y" $Y '$X' "${X}x" ${UNSET:-def} ${EMPTY:-e} ${EMPTY-f} \$X a\ b
  echo "$1" "$@"
  echo -n "no newline "
  echo $?
}
""", args=("v1",))
    out = capsys.readouterr().out
    assert out.splitlines() == ["a b  c b c $X ax def e $X a b", "v1 v1", "no newline 0"]


def test_local_and_global(root, capsys):
    run(root, """\
V=global
f() {
  local V=local
  W=set
  echo $V
}
post_install() {
  f
  echo $V $W
}
""")
    assert capsys.readouterr().out.splitlines() == ["local", "global set"]


def test_control(root, capsys):
    run(root, """\
post_install() {
  if [ -n "$MISSING" ]; then
    echo one
  elif test "$1" = 2.0; then
    echo two
  else
    echo three
  fi
  true && echo and
  false || echo or
  ! false && echo not
  { echo group; }
  if test ! -f pfx/none; then echo absent; fi
  [ -d pfx/bin ] && echo dir
  [ 3 -gt 2 ] && echo gt
  return 4
  echo never
}
""", args=("2.0",))
    assert capsys.readouterr().out.splitlines() == ["two", "and", "or", "not", "group", "absent", "dir", "gt"]


def test_return_status(root):
    s, _, status = run(root, "post_install() {\n  return 4\n}\n")
    assert status == 4
    s, _, status = run(root, "g() { exit 5; }\npost_install() {\n  g\n  echo never\n}\n")
    assert status == 5


def test_environment_variables(root, capsys):
    run(root, 'post_install() {\n  if [ -n "${SKIP}" ]; then echo skip; else echo run; fi\n}\n',
        env={"SKIP": "1"})
    assert capsys.readouterr().out == "skip\n"


def test_comments_continuations_crlf(root, capsys):
    run(root, "# a comment\r\npost_install() {\r\n  echo a \\\r\n    b # c\r\n  #pfx/bin/tool\r\n}\r\n")
    assert capsys.readouterr().out == "a b\n"


def test_heredoc_parsed_not_run(root):
    text = """\
post_install() {
  echo ok
}
post_remove() {
  cat << _EOF
  text $X
_EOF
}
"""
    s, _, status = run(root, text)
    assert status == 0 and s.has("post_remove")
    with pytest.raises(ScriptletError):
        run(root, text, func="post_remove")


# ---------------------------------------------------------------- files


def test_file_commands(root):
    s, _, status = run(root, """\
post_install() {
  mkdir -p pfx/etc/x
  usr/bin/mkdir -p pfx/etc/y
  touch pfx/etc/x/a
  cp -f pfx/etc/x/a pfx/etc/y/b
  cp pfx/etc/x/a pfx/etc/y
  cp -r pfx/etc/x pfx/etc/z
  mv pfx/etc/y/b pfx/etc/y/c
  ln -sf a pfx/etc/x/l
  chmod 644 pfx/etc/x/a
  rm -f pfx/etc/none
  rm -rf pfx/etc/z
  rm pfx/etc/x/*.none
}
""")
    etc = root / "pfx" / "etc"
    assert (etc / "y" / "a").is_file() and (etc / "y" / "c").is_file()
    assert not (etc / "y" / "b").exists() and not (etc / "z").exists()
    if sys.platform != "win32":
        assert os.readlink(etc / "x" / "l") == "a"
    # rm of a missing file without -f fails (a glob without match stays)
    assert s.failures == ["rm pfx/etc/x/*.none"]


def test_globs(root, capsys):
    (root / "pfx" / "etc").mkdir()
    for n in ("b.conf", "a.conf"):
        (root / "pfx" / "etc" / n).write_text("")
    run(root, 'post_install() {\n  echo pfx/etc/*.conf /pfx/etc/a* "pfx/etc/*.conf"\n}\n')
    assert capsys.readouterr().out == "pfx/etc/a.conf pfx/etc/b.conf /pfx/etc/a.conf pfx/etc/*.conf\n"


@pytest.mark.parametrize("cmd", [
    "rm -rf ../outside",
    "mkdir -p /../../outside",
    "cp pfx/bin/tool.exe ../outside",
    "ln -s ../../outside pfx/l",
    "../outside/tool",
])
def test_confined_to_the_sysroot(root, cmd):
    with pytest.raises(ScriptletError, match="out of the sysroot"):
        run(root, f"post_install() {{\n  {cmd}\n}}\n")


# ---------------------------------------------------------------- not supported


@pytest.mark.parametrize("line", [
    "echo $(date)",
    "echo `date`",
    "pfx/bin/tool | other",
    "pfx/bin/tool &",
    "for f in a b; do echo $f; done",
    "while true; do :; done",
    "case $1 in a) ;; esac",
    "pfx/bin/tool > pfx/out",
    "sed -i s/a/b/ pfx/x",
    "echo ${#X}",
    "echo $#",
    "echo ${X%y}",
    "test -a x",
    "cp -Z a b",
])
def test_not_supported(root, line):
    with pytest.raises(ScriptletError):
        run(root, f"post_install() {{\n  {line}\n}}\n")


def test_syntax_errors():
    for text in ("post_install() {\n  echo\n", "if true; then echo\n", "echo 'a\n", "f() echo\n"):
        with pytest.raises(ScriptletError):
            parse(text)


# ---------------------------------------------------------------- real scriptlets (MSYS2)


GRAPHVIZ = """\
MINGW_INSTALL=ucrt64

post_install() {
  ${MINGW_INSTALL}/bin/dot -c
}

post_upgrade() {
  post_install
}
"""

LIBXML2 = """\
MINGW_INSTALL=ucrt64

post_install() {
  if test ! -f ${MINGW_INSTALL}/etc/xml/catalog; then
    usr/bin/mkdir -p ${MINGW_INSTALL}/etc/xml
    ${MINGW_INSTALL}/bin/xmlcatalog.exe --noout --create ${MINGW_INSTALL}/etc/xml/catalog
  fi
}

post_upgrade() {
  post_install
}
"""

CA_CERTIFICATES = """\
export LC_ALL=C

post_install() {
  local _mingw_prefix=ucrt64
  DEST=${_mingw_prefix}/etc/pki/ca-trust/extracted

  ${_mingw_prefix}/bin/p11-kit.exe extract --format=pem-bundle --filter=ca-anchors --overwrite --comment --purpose server-auth $DEST/pem/tls-ca-bundle.pem

  mkdir -p ${_mingw_prefix}/etc/ssl/certs
  cp -f $DEST/pem/tls-ca-bundle.pem ${_mingw_prefix}/etc/ssl/cert.pem

  #${_mingw_prefix}/bin/update-ca-trust >/dev/null 2>&1
}

post_upgrade() {
  post_install
}
"""


@pytest.fixture
def msys(tmp_path):
    (tmp_path / "ucrt64" / "bin").mkdir(parents=True)
    for prog in ("dot", "xmlcatalog", "p11-kit"):
        (tmp_path / "ucrt64" / "bin" / f"{prog}.exe").write_text("")
    return tmp_path


def msys_run(root, text, func="post_install"):
    def effect(argv):
        # the programs write the file given last
        if argv[-1].startswith("ucrt64/"):
            Path(root, argv[-1]).parent.mkdir(parents=True, exist_ok=True)
            Path(root, argv[-1]).write_text("x")
    rec = Recorder(root, effect=effect)
    s = Scriptlet(text, root, ["wine"], ["ucrt64/bin"], env={}, run=rec, windows=True)
    s.call(func, ["2.0", "1.0"] if func == "post_upgrade" else ["2.0"])
    return s, rec


def test_msys2_graphviz(msys):
    s, rec = msys_run(msys, GRAPHVIZ, "post_upgrade")
    assert rec.calls == [["wine", "ucrt64/bin/dot.exe", "-c"]] and s.failures == []


def test_msys2_libxml2(msys):
    _, rec = msys_run(msys, LIBXML2)
    assert rec.calls == [["wine", "ucrt64/bin/xmlcatalog.exe", "--noout", "--create", "ucrt64/etc/xml/catalog"]]
    # the catalog exists: nothing to do
    _, rec = msys_run(msys, LIBXML2, "post_upgrade")
    assert rec.calls == []


def test_msys2_ca_certificates(msys):
    s, rec = msys_run(msys, CA_CERTIFICATES)
    assert rec.calls[0][:3] == ["wine", "ucrt64/bin/p11-kit.exe", "extract"]
    assert rec.envs[0]["LC_ALL"] == "C"
    assert (msys / "ucrt64" / "etc" / "ssl" / "cert.pem").read_text() == "x"
    assert s.failures == []
