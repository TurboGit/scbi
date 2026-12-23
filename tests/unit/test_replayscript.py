"""scbi replay --script: the generated Bash script does what the
interpreter does (same output, files and status)."""

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

from scbi.hooks.cmdlang import State, parse
from scbi.steps import replay
from scbi.steps.replayscript import ScriptError, script


def make(tmp_path, run, **kw) -> replay.Replay:
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "LANG": "C"}
    data: dict[str, Any] = {
        "module": "m", "variant": "default", "hook": "build", "function": "m-build", "plugin_file": "m.yaml",
        "cwd": str(tmp_path), "host": "x86_64-linux-gnu", "target": "x86_64-linux-gnu", "run": run,
        "params": {"PREFIX": str(tmp_path / "inst"), "TARGET": "x86_64-linux-gnu", "VARIANT": "default"},
        "variables": {"V": "plugin-var"},
        "driver": {"SCBI_JOBS": "4", "SCBI_CMAKE_BUILD_TYPE": "Debug", "SCBI_BDIR": str(tmp_path)},
        "environment": env, "config_options": ["-DA=1", "-DB=x y"], "version": "1.2"}
    data.update(kw)
    return replay.Replay(**data)


def interpreted(r: replay.Replay) -> tuple[int, str]:
    out: list[str] = []
    state = State(dict(r.variables), dict(r.environment), r.cwd, out.append, lambda t: None)
    status = replay.runner(r, replay.context(r)).run(parse(r.run, r.line), state)
    return status, "".join(out)


#  Windows: bash of MSYS2 (from PATH), with the variables Windows needs
_BASH = (shutil.which("bash") or "bash") if sys.platform == "win32" else "/bin/bash"
#  (links readable by readlink: ln -s of MSYS2 copies without the privilege
#  of the Windows symbolic links, winsymlinks:sys needs none)
_BASH_ENV = {**{k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH") if k in os.environ},
             "MSYS": "winsymlinks:sys"} if sys.platform == "win32" else {}


def scripted(r: replay.Replay, inline: bool = False) -> tuple[int, str]:
    #  standard output and status (the error messages differ)
    #  from a file, as a user runs it (bash step.sh); on Windows the
    #  command line of bash -c is parsed again by the MSYS2 runtime
    fd, path = tempfile.mkstemp(suffix=".sh")
    try:
        with os.fdopen(fd, "w", newline="\n") as f:
            f.write(script(r, inline=inline))
        proc = subprocess.run([_BASH, Path(path).as_posix()], capture_output=True, text=True, cwd="/",
                              env=_BASH_ENV)
    finally:
        os.unlink(path)
    #  shown with a failure (pytest captures it)
    sys.stderr.write(proc.stderr)
    return proc.returncode, proc.stdout


def masked(out: str, path) -> str:
    """``out`` with ``path`` replaced by @, in all its forms: on Windows
    D:\\x and D:/x, and the one of MSYS2 (pwd: /d/x, /tmp/x)."""
    forms = {str(path), Path(path).as_posix()}
    if sys.platform == "win32":
        forms.add(subprocess.run([shutil.which("cygpath") or "cygpath", "-u", str(path)],
                                 capture_output=True, text=True).stdout.strip())
    for form in sorted(forms - {""}, key=len, reverse=True):
        out = out.replace(form, "@")
    return out


BODIES = [
    "echo $PREFIX $TARGET $VARIANT $V $SCBI_JOBS",
    "printf '<%s>' $(config-options) end\necho",
    'O = config-options\nprintf "<%s>" $O\necho',
    'printf "<%s>" "$(config-options)"\necho',
    "BT = get-build-type CMAKE Release\necho $BT $(get-version)",
    "X = a b\nprintf '<%s>' $X\necho\nY = \"a b\"\nprintf '<%s>' $Y\necho",
    "if cross:\n    echo cross\nelif variant == default:\n    echo native default\nelse:\n    echo other",
    "mkdir -p d/e\nif is-dir(d/e) and not is-file(d/e):\n    echo dir\nif exists(nope):\n    echo no",
    "E =\nif empty($E):\n    echo empty\nF = x\nif not empty($F):\n    echo full",
    'if ok("test -d /"):\n    echo ok\nif not ok("ls /nope 2> /dev/null"):\n    echo ko',
    "false || true\nif status == 0:\n    echo ignored",
    "echo one\nfalse\necho never",
    "for X in a b:\n    echo $X\n    false\necho never",
    "if variant == default:\n    false\n    echo never\necho never",
    "false || echo or\ntrue && echo and",
    "for X in a b c:\n    echo item $X",
    "S = output echo hello world\necho [$S]\nW = output-words echo a b\nprintf '<%s>' $W\necho",
    ("write f.txt:\n    value $V\n    \\$HOME kept\nappend f.txt:\n    more\nwrite-raw g.txt:\n    $V raw\n"
     "cat f.txt g.txt"),
    "mkdir -p src/sub\necho x > src/sub/a\ncopy src dst\ncat dst/sub/a",
    "check-versions 1.10 '>' 1.9 && echo newer",
    "if version(m) >= 1.0:\n    echo v\nif ref == 1.2:\n    echo ref",
    "echo $(uppercase $VARIANT) $(basename /a/b/c)",
    #  the time when the script runs: the year, the default format
    "T = timestamp %Y\necho $T $(timestamp +%Y)\nF = %Y-x\necho $(timestamp $F)\nD = timestamp\necho ${D//[0-9]/N}",
    "X = output echo plugin-var/x/y\necho ${X#$V/} ${X/$V/@}",
    "L = a 1 b 2 c\nfor N W in $L:\n    echo $N=$W",
    "log 1 step $V\nlog 2 50% done \\n\nlog 0 x 2> /dev/null || echo bad\nlog 1 a > f\ncat f",
    "X = output echo plugin-var/x\nwrite f:\n    ${X/$V/\\$R} \\$V ${X#\\$}\ncat f",
    "Z = dirname /a/b\necho $Z\nU = uppercase $VARIANT x\necho $U",
    "cd inst-not-there || echo nocd\nmkdir -p w\ncd w\npwd",
    "X = $(if cross then a else b)\necho $X",
    "echo one\nreturn 3\necho never",
    r"""echo 'single $V' "double $V" a\;b""",
    "mkdir -p d/e\ntouch d/f\ndelete-tree d/e d/nope\nls d\ndelete d/f\nls d\ncp -r /dev/null n\ndelete n",
    #  a refusal stops the hook (status 1)
    "mkdir -p d/e\necho before\ndelete d/e || echo never\necho never",
    "echo before\ndelete-tree /tmp || echo never\necho never",
    #  delete with a glob pattern: the directories matched skipped
    "mkdir -p d/e g\ntouch d/f d/g g/h\ndelete d/* 'g'/[h]\nls d g\necho done",
    "echo before\ncopy /etc/hostname h || echo never\necho never",
    "make-dir d/e/f d/e\nls d/e\nmake-dir -p x || echo noopt\nls",
    "echo before\nmake-dir /tmp/scbi-x || echo never\necho never",
    ("mkdir -p t/sub d\ntouch t/f\nlink-dir t l\nlink-dir ../t d/l\nls l d/l\nreadlink l d/l\nlink-dir t/sub l\n"
     "readlink l\nlink-dir t d || echo dir\nlink-dir f x || echo nodir\nlink-dir -s t x || echo noopt"),
    "echo before\nlink-dir /tmp l || echo never\necho never",
    "echo before\nlink-dir . /tmp/scbi-l || echo never\necho never",
    #  link-dir TARGET... DIR: a link named as each target, files too
    ("mkdir -p s/a s/b d e/a\ntouch s/f\ncd d\nlink-dir ../s/* .\nls\nreadlink a f\nlink-dir ../s/a ./\n"
     "readlink a\ncd ..\nlink-dir ../s/b d/\nreadlink d/b\nlink-dir ../s/a ../s/f ../s/nope e "
     "|| echo failed\nls e\nreadlink e/f\nlink-dir s/a nope/ || echo nodir"),
    "echo before\nlink-dir /tmp . || echo never\necho never",
    "mkdir s\necho before\nlink-dir s /tmp/ || echo never\necho never",
    "mkdir s\necho before\nlink-dir s/. d/ || echo never\necho never",
    ("printf 'c-aws-lib git master sha-1 db3b\\n\\na  b\\tc d e f\\nx y' > r\nprintf '1 2\\n' > s\n"
     "format-line '%-12s %-5s %-8s %-6s' r s\nformat-line '[%-4s|%.3s] 100%% %3s;' r\nformat-line '>' s >> o\n"
     "format-line %s s >> o\ncat o\nformat-line '%d' s || echo bad\nformat-line %s nope || echo nofile\n"
     "format-line -x s || echo noopt"),
    "mkdir -p src/sub d/old\necho x > src/sub/a\nsync-tree --delete src/. d\nsync-tree src d2\nls d d2\ncat d/sub/a",
    "echo before\nsync-tree /etc d || echo never\necho never",
    "printf 'a=1\\nb=2\\n' > f\nedit-file 's/=/: /;2d' f\nedit-file 's/a/A/' f g\ncat f g\nsed s/1/one/ f",
    "echo before\nedit-file s/a/b/ /etc/hostname || echo never\necho never",
    #  an unquoted variable: a glob pattern, not split, removed when empty
    ("mkdir -p d/e\ntouch d/f d/g 'd/x y'\nP = 'd/*'\nprintf '<%s>' $P\necho\nS = 'd/x y'\nprintf '<%s>' $S x$P\necho\n"
     "E =\nprintf '<%s>' $E end\necho\nN = 'd/nope*'\nprintf '<%s>' $N \"$P\" '$P' d/*\necho"),
    "mkdir -p d/e\ntouch d/f\nP = 'd/*'\nX = output echo $P\nprintf '<%s>' $X $(output echo $P)\necho",
    "mkdir -p d/e\ntouch d/f\nP = 'd/*'\ndelete $P\nls d\nQ = d/e\ndelete $Q || echo never\necho never",
    "mkdir -p d/e\nP = d/e\nA=1 ls $P",
    "echo $(replace 3.12 . _) $(replace a-b -)\nX = output echo 1.2\necho $(replace $X . _) $(replace $X .)",
    #  integer arithmetic and printf formats, static and known when run
    ("touch a b\necho $(calc 2 + 3 * 4) $(calc (2+3)*4) $(calc -7 / 2) $(calc -7 % 2)\n"
     "L = output echo 0007\nN = format %04d $(calc $L + 1)\necho $N $(calc $L*2) $(calc 10 - $L)\n"
     "echo $(format '%-4s|%x' $L 255)"),
    #  NAME += value
    "G = -g -m\nG += -x\nprintf '<%s>' $G\necho\nN += a b\nN += c\nprintf '<%s>' $N\necho",
    "O = -O2\nO += config-options\nprintf '<%s>' $O\necho\nS = one\nS += two\necho $S",
    "export E = a\nexport E += b\nsh -c 'echo $E'\nK = k\nK +=\necho $K",
    "export L = a b\nsh -c 'echo $L'",
]


@pytest.mark.parametrize("body", BODIES)
@pytest.mark.parametrize("inline", [False, True], ids=["script", "inline"])
def test_script_same_as_interpreter(tmp_path, body, inline):
    (tmp_path / "inst").mkdir()
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    ra, rb = make(a, body), make(b, body)
    rb.params["PREFIX"] = str(b / "inst")
    sa, outa = interpreted(ra)
    sb, outb = scripted(rb, inline)
    assert (sb, masked(outb, b)) == (sa, masked(outa, a))


@pytest.mark.parametrize("refused", ["copy f.h $P/g.h", "copy /etc/hostname h"])
@pytest.mark.parametrize("inline", [False, True], ids=["script", "inline"])
def test_copy_from_the_plugins_directory(tmp_path, inline, refused):
    #  the sources may be in $SCBI_PLUGINS, not the destination; a refusal
    #  stops the hook
    body = f"copy $P/f.h f.h && cat f.h\nls $P\n{refused} || echo never\necho never"
    results = []
    for name, run_it in (("a", interpreted), ("b", lambda r: scripted(r, inline))):
        d = tmp_path / name
        (d / "inst").mkdir(parents=True)
        plugins = tmp_path / f"plugins-{name}"
        plugins.mkdir()
        (plugins / "f.h").write_text("from plug-ins\n")
        r = make(d, body, variables={"P": str(plugins)},
                 driver={"SCBI_BDIR": str(d), "SCBI_PLUGINS": str(plugins)})
        results.append(run_it(r))
    assert results[0] == results[1] == (1, "from plug-ins\nf.h\n")


def test_functions_and_header(tmp_path):
    r = make(tmp_path, "greet world", functions={"greet": {"params": ["WHO"], "run": "echo hello $WHO\nreturn 0\n"}})
    text = script(r)
    assert text.startswith("#!/bin/bash\n")
    #  only the environment: the other variables are replaced by their value
    assert "export PATH=" in text and "SCBI_" not in text and "CONFIG_OPTIONS" not in text
    #  the variables of the user's terminal are not written
    assert "HOME=" not in text and "LANG=" not in text
    assert "greet()\n{\n    local WHO=$1\n" in text
    assert scripted(r) == scripted(r, inline=True) == interpreted(r) == (0, "hello world\n")


def test_values_written(tmp_path):
    r = make(tmp_path, "cmake -DP=$PREFIX $(config-options) -j$SCBI_JOBS ../src\nX = output date\necho $X")
    lines = script(r).splitlines()
    #  a failing step stops the hook, the last one gives its status
    #  the words of the line (a Windows path quoted)
    cmake = [ln for ln in lines if ln.startswith("cmake ")]
    assert len(cmake) == 1 and cmake[0].endswith(" || exit $?"), cmake
    assert shlex.split(cmake[0][:-len(" || exit $?")]) == \
        ["cmake", f"-DP={tmp_path / 'inst'}", "-DA=1", "-DB=x y", "-j4", "../src"], cmake
    assert "X=$(date) || exit $?" in lines
    #  a variable of the hook, unquoted: a glob pattern, one word
    assert '_scbi_glob echo --scbi-g "$X"' in lines
    inline = script(r, inline=True)
    assert inline.startswith(f"( cd {shlex.quote(str(tmp_path))} || exit 1; export ") and inline.endswith(" )\n")
    assert inline.count("\n") == 1


def test_build_records(tmp_path):
    #  the values known when the script is generated
    target = tmp_path / "lib" / "x86_64-linux-gnu-default"
    target.mkdir(parents=True)
    (tmp_path / "lib" / "build").symlink_to(target.name)
    (target / "state.yaml").write_text(
        "format: 1\nmodule: lib\ntarget: x86_64-linux-gnu\nvariant: default\nsources:\n  source-id: vcs-dev\n"
        "  refs:\n    - {module: lib, origin: git, ref: dev, id-kind: sha-1, id: db3b}\n")
    r = make(tmp_path, "echo $(build-info source-id lib)\nsource-refs '%-5s %s' lib nope\nsource-refs lib > o\ncat o")
    expected = (0, "vcs-dev\nlib   git dev sha-1 db3b\nlib git dev sha-1 db3b\n")
    assert interpreted(r) == expected
    assert scripted(r) == expected
    with pytest.raises(ScriptError, match="source-refs of a module known only"):
        script(make(tmp_path, "X = output date\nsource-refs $X"))


def test_not_available(tmp_path):
    with pytest.raises(ScriptError, match="all-modules"):
        script(make(tmp_path, "for M in $(all-modules):\n    echo $M"))


@pytest.mark.parametrize("body", ['echo "${1}"', "echo ${#V}", "echo ${}", "touch ${1}*",
                                  "write f.txt:\n    ${1}"])
def test_unsupported_expansion(tmp_path, body):
    #  refused as by the interpreter, not a crash of the translator
    with pytest.raises(ScriptError, match="unsupported expansion"):
        script(make(tmp_path, body))


@pytest.mark.parametrize("inline", [False, True], ids=["script", "inline"])
def test_read_from_the_module_sources(tmp_path, inline):
    #  $SCBI_BDIR/<module>/src a developer's checkout outside the sandbox:
    #  read (copy, sync-tree, edit-file with DEST, link-dir), never written
    body = ("link-dir ../../src/.git ../src/.git\ncopy ../../src/f g\nsync-tree ../../src/. ../s\n"
            "edit-file s/1/2/ ../../src/f h\nreadlink ../src/.git\ncat g ../s/f h\n"
            "edit-file s/1/2/ ../../src/f || echo never\necho never")
    results = []
    for name, run_it in (("a", interpreted), ("b", lambda r: scripted(r, inline))):
        d = tmp_path / name
        checkout = tmp_path / f"checkout-{name}"
        (checkout / ".git").mkdir(parents=True)
        (checkout / "f").write_text("a=1\n")
        (d / "m" / "tv" / "src").mkdir(parents=True)
        (d / "m" / "tv" / "build").mkdir()
        (d / "m" / "src").symlink_to(checkout)
        r = make(d, body, cwd=str(d / "m" / "tv" / "build"), driver={"SCBI_BDIR": str(d)})
        results.append(run_it(r))
        assert (checkout / "f").read_text() == "a=1\n"
    assert results[0] == results[1] == (1, "../../src/.git\na=1\na=1\na=2\n")


def test_script_on_windows(tmp_path, monkeypatch, capsys):
    """scbi replay --script on Windows: the same Bash script, run by the
    bash of MSYS2 (the PATH of the hook converted by cygpath)."""
    import types

    from scbi.tools import replay as replay_tool

    path = tmp_path / "build.cmd"
    replay.write(str(path), make(tmp_path, "echo $V"))
    driver = types.SimpleNamespace(get=lambda name: "", argv0="scbi")
    monkeypatch.setattr(sys, "platform", "win32")
    assert replay_tool.main(driver, ["--script", str(path)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("#!/bin/bash\n")
    assert 'PATH=$(/usr/bin/cygpath -u -p "$PATH")' in out.split("\n")
    assert replay_tool.main(driver, ["--script:inline", str(path)]) == 0
    assert 'PATH=$(/usr/bin/cygpath -u -p "$PATH")' in capsys.readouterr().out


def test_sandbox_paths_on_windows(tmp_path, monkeypatch):
    """Windows: the paths of the sandbox checks in the form of MSYS2
    (cygpath -u) before realpath -m, which keeps D:/x."""
    r = make(tmp_path, "copy f g", driver={"SCBI_BDIR": "D:/b", "SCBI_PREFIX": "D:\\p"})
    monkeypatch.setattr(sys, "platform", "win32")
    lines = script(r).split("\n")
    assert lines.count("_scbi_realpath()") == 1
    assert '    realpath -m -- "$(/usr/bin/cygpath -u -- "$1")"' in lines
    assert not [ln for ln in lines if "realpath -m" in ln and "cygpath" not in ln]
    #  the sources of the module: a root used as is
    (tmp_path / "m" / "src").mkdir(parents=True)
    r = make(tmp_path, "link-dir ../src/x x", driver={"SCBI_BDIR": str(tmp_path)})
    assert "sources=\"$(_scbi_realpath " in script(r)
    monkeypatch.setattr(sys, "platform", "linux")
    assert "_scbi_realpath" not in script(r)
