"""The command language of command hooks (scbi.hooks.cmdlang)."""

import os
import re
import shutil
import stat
import sys
from pathlib import Path

import pytest

from scbi.bashenv import ShellVars
from scbi.env import Environment
from scbi.hooks.cmdlang import CmdSyntaxError, Runner, State, parse, tokenize
from scbi.hooks.context import HookContext


def _readlink(path) -> str:
    """The target of a link with / separators (Windows: \\)."""
    target = os.readlink(path)
    if sys.platform != "win32":
        return target
    #  an absolute target is read back as \\?\D:\x
    return target.removeprefix("\\\\?\\").replace("\\", "/")


def make(tmp_path, env=None, **kw):
    sv = ShellVars({"SCBI_CMAKE_BUILD_TYPE": "Debug", **(env or {})}, set())
    ctx = HookContext(module="m", variant="default", hook="config",
                      params={"PREFIX": "/p", "TARGET": "x86_64", "VARIANT": "default"},
                      env=Environment(sv), host="x86_64", target="x86_64", cwd=tmp_path)
    return Runner(ctx, "m.yaml: config", **kw)


def run(tmp_path, text, env=None, **kw):
    out = []
    state = State({}, {"PATH": os.environ["PATH"], "HOME": str(tmp_path)}, str(tmp_path), out.append, out.append)
    status = make(tmp_path, env, **kw).run(parse(text, 10), state)
    return status, "".join(out), state


def test_tokenize():
    words = tokenize("""a 'b c' "d $X" e\\ f >out 2>&1 g&&h""")
    texts = ["".join(t for t, _ in w.parts) if not isinstance(w, str) else w for w in words]
    assert texts == ["a", "b c", "d $X", "e f", ">", "out", "2>&1", "g", "&&", "h"]


def test_commands_and_status(tmp_path):
    status, out, _ = run(tmp_path, "echo hello $PREFIX\nprintf '%s-%s\\n' a b\nfalse")
    assert out == "hello /p\na-b\n"
    assert status == 1  # status of the last step
    status, out, _ = run(tmp_path, "false || echo yes\ntrue && echo and")
    assert (status, out) == (0, "yes\nand\n")


def test_failing_step_stops_the_body(tmp_path):
    #  two lines are as a && b
    status, out, _ = run(tmp_path, "echo one\nsh -c 'exit 3'\necho never")
    assert (status, out) == (3, "one\n")
    status, out, _ = run(tmp_path, "false && echo no\necho never")
    assert (status, out) == (1, "")
    #  ignored failure
    status, out, _ = run(tmp_path, "false || true\necho after")
    assert (status, out) == (0, "after\n")
    #  in a block: the whole body stops
    status, out, _ = run(tmp_path, "for X in a b:\n    echo $X\n    false\necho never")
    assert (status, out) == (1, "a\n")
    status, out, _ = run(tmp_path, "if empty($NOPE):\n    false\n    echo never\necho never")
    assert (status, out) == (1, "")
    #  ok(...) consumes the status of its command
    status, out, _ = run(tmp_path, 'if not ok("false"):\n    echo failed\necho after')
    assert (status, out) == (0, "failed\nafter\n")
    #  a plug-in function stops, then its caller
    funcs = {"f": ((), parse("echo in\nfalse\necho never"))}
    status, out, _ = run(tmp_path, "f\necho never", functions=funcs)
    assert (status, out) == (1, "in\n")
    #  output: the status of the command
    status, out, _ = run(tmp_path, "X = output sh -c 'echo x; exit 2'\necho never")
    assert (status, out) == (2, "")


def test_variables_and_lists(tmp_path):
    text = """
X = a b c
Y = "one two"
E =
printf '[%s]' $X $Y "$X" $E
echo
Z = ${Y%% *}
echo ${Z:-none} ${UNSET:-def}
"""
    _status, out, _ = run(tmp_path, text)
    assert out == "[a][b][c][one two][a b c]\none def\n"


def test_functions(tmp_path):
    (tmp_path / "d1").mkdir()
    text = """
BT = get-build-type CMAKE Release
OT = get-build-type OTHER Release
OPTS = config-options
L = last-modified-directory d*
V = output printf 'x1\\nx2\\n'
F = first-line $V
B = basename /a/b/c.txt
P = command-path printf
echo $BT $OT $L $F $B
printf '<%s>' $OPTS
"""
    _status, out, state = run(tmp_path, text, config_options=lambda: ["-DA=1", "-DB=2 3"])
    assert out == "Debug Release d1 x1 c.txt\n<-DA=1><-DB=2 3>"
    #  Windows: D:\x/printf.EXE
    assert state.vars["P"].replace("\\", "/").lower().removesuffix(".exe").endswith("/printf")
    assert state.vars["V"] == "x1\nx2"


def test_module_dir(tmp_path):
    dirs = {"SCBI_MODULES_DIR": {"lib1": "/i/lib1", "lib1@src": "/s/lib1", "lib1@build": "/b/lib1"}}
    runner = make(tmp_path)
    runner.ctx.arrays = dirs
    out = []
    state = State({}, {"PATH": os.environ["PATH"]}, str(tmp_path), out.append, out.append)
    runner.run(parse("D = module-dir lib1\nS = module-dir lib1 src\n"
                     "echo $D $S $(module-dir lib1 build) [$(module-dir nope)]", 10), state)
    assert "".join(out) == "/i/lib1 /s/lib1 /b/lib1 []\n"
    assert state.vars["D"] == "/i/lib1"


def test_inline_builtin_and_env_words(tmp_path):
    _status, out, _ = run(tmp_path, "echo -DCMAKE_BUILD_TYPE=$(get-build-type CMAKE Release)\n"
                                   "A=1 B=two env | grep -E '^(A|B)='\nexport C = 3\nprintenv C")
    assert out == "-DCMAKE_BUILD_TYPE=Debug\nA=1\nB=two\n3\n"


def test_if_for_cd_write(tmp_path):
    text = """
if not is-dir(build):
    mkdir build
cd build
for f in a b:
    write $f.txt:
        name $f
        prefix $PREFIX
append a.txt:
    more
write-raw raw.txt:
    $NOT_EXPANDED
if cross:
    echo cross
elif exists(a.txt):
    echo native
else:
    echo never
ls
"""
    _status, out, state = run(tmp_path, text)
    assert out == "native\na.txt\nb.txt\nraw.txt\n"
    assert (tmp_path / "build" / "a.txt").read_text() == "name a\nprefix /p\nmore\n"
    assert (tmp_path / "build" / "raw.txt").read_text() == "$NOT_EXPANDED\n"
    assert state.cwd == str(tmp_path / "build")


def test_conditions(tmp_path):
    text = """
V = 1.2
if $V > 1.10:
    echo version
if ok("test -d /"):
    echo ok
if not ok("false"):
    echo notok
false || true
if status == 0:
    echo status
if empty($NOPE) and $TARGET == x86_64:
    echo empty
"""
    _status, out, _ = run(tmp_path, text)
    assert out == "ok\nnotok\nstatus\nempty\n"


def test_redirections_and_pipes(tmp_path):
    text = """
echo one > f
echo two >> f
cat < f | wc -l > n
ls nothere 2> err || true
ls nothere 2>&1 > /dev/null | wc -l > n2
"""
    _status, _out, _ = run(tmp_path, text)
    assert (tmp_path / "f").read_text() == "one\ntwo\n"
    assert (tmp_path / "n").read_text().strip() == "2"
    assert "nothere" in (tmp_path / "err").read_text()
    assert (tmp_path / "n2").read_text().strip() == "1"


def test_globs(tmp_path):
    for f in ("a.c", "b.c", "c.h"):
        (tmp_path / f).write_text("")
    _status, out, _ = run(tmp_path, "echo *.c '*.c' x*.none")
    assert out == "a.c b.c *.c x*.none\n"


def test_return_and_plugin_functions(tmp_path):
    funcs = {"greet": (("WHO",), parse("echo hi $WHO\nreturn 3")),
             "nice": (("WHO",), parse("echo hi $WHO\nreturn 0"))}
    status, out, _ = run(tmp_path, "nice bob\nS = status\necho $S\nreturn 5\necho never", functions=funcs)
    assert (status, out) == (5, "hi bob\n0\n")
    #  a function returning non-zero stops the caller
    status, out, _ = run(tmp_path, "greet bob\necho never", functions=funcs)
    assert (status, out) == (3, "hi bob\n")


def test_errors(tmp_path):
    status, out, _ = run(tmp_path, "nothere-cmd a || true\n./nothere")
    assert status == 127
    assert out == ("m.yaml: config: line 10: nothere-cmd: command not found\n"
                   "m.yaml: config: line 11: ./nothere: No such file or directory\n")
    status, out, _ = run(tmp_path, "cd nodir")
    assert status == 1 and "cd: nodir: No such file or directory" in out


@pytest.mark.parametrize("text, line", [
    ("if cross\n  echo", 1),
    ("if cross:\necho", 1),
    ("  echo", 1),
    ("else:\n  echo", 1),
    ("echo 'x", 1),
    ("if version(:\n  echo", 1),
    ("X = a | b", 1),
    ("echo a |", 1),
    ("echo >", 1),
    ("while true:\n  echo", 1),
])
def test_syntax_errors(text, line):
    with pytest.raises(CmdSyntaxError) as e:
        parse(text)
    assert e.value.line == line


def test_streaming_large_output(tmp_path):
    status, out, _ = run(tmp_path, "seq 1 20000")
    assert out.splitlines()[-1] == "20000" and status == 0


def test_escapes_pwd_and_status(tmp_path):
    text = """
echo "a \\$PREFIX $PREFIX" \\$X
write f:
    run \\$1 in $PREFIX \\\\ \\`x\\`
echo $PWD
return -1
"""
    status, out, _ = run(tmp_path, text)
    #  $PWD: the directory as the OS writes it (Windows: \)
    lines = out.split("\n")
    assert lines[0] == "a $PREFIX /p $X" and Path(lines[1]) == tmp_path and lines[2:] == [""]
    assert (tmp_path / "f").read_text() == "run $1 in /p \\ `x`\n"
    assert status == 255  # modulo 256, as Bash
    #  an escape inside ${...} is the one of its pattern or word
    status, _, _ = run(tmp_path, 'X = /p/lib\nwrite g:\n    ${X/$PREFIX/\\$R} \\$X ${X#\\$}')
    assert (tmp_path / "g").read_text() == "$R/lib $X /p/lib\n" and status == 0


def test_variant_builtins(tmp_path):
    text = """
V = all-variants a.b
D = all-variants default
printf '<%s>' $V $D
check-versions 1.10 ">" 1.9 && echo gt
check-versions 1.2 ">" 1.9 || echo le
"""
    _status, out, _ = run(tmp_path, text)
    assert out == "<a><b>gt\nle\n"


def test_trace_and_script_without_shebang(tmp_path):
    script = tmp_path / "configure"
    script.write_text("echo configured $1\n")
    script.chmod(0o755)
    lines = []
    out = []
    state = State({}, {"PATH": os.environ["PATH"], "HOME": str(tmp_path)}, str(tmp_path), out.append, out.append)
    runner = make(tmp_path, trace=lines.append)
    status = runner.run(parse("X = a 'b c'\nA=1 ./configure --prefix=$PREFIX"), state)
    assert status == 0 and "".join(out) == "configured --prefix=/p\n"
    assert lines == ["_TRACE: X=a 'b c'", "_TRACE: A=1 ./configure --prefix=/p"]


def test_string_functions_and_if(tmp_path):
    text = """
BT = get-build-type CMAKE Release
A = if $BT == Debug then ON else OFF
B = if build-type(CMAKE,Release) != Debug then ON else OFF
U = uppercase $VARIANT
L = lowercase ABC
echo $A $B $U $L
echo -DX=$(if $BT == Debug then yes) $(uppercase $L)
"""
    status, out, _ = run(tmp_path, text)
    assert (status, out) == (0, "ON OFF DEFAULT abc\n-DX=yes ABC\n")


def test_timestamp(tmp_path):
    text = """
T = timestamp
Y = timestamp %Y
echo $T
echo $Y $(timestamp +%Y) $(timestamp '%m %d')
"""
    status, out, _ = run(tmp_path, text)
    lines = out.splitlines()
    assert status == 0 and re.fullmatch(r"\d{4}/\d\d/\d\d \d\d:\d\d:\d\d", lines[0])
    year = lines[0][:4]
    assert re.fullmatch(rf"{year} {year} \d\d \d\d", lines[1])


def test_if_assign_syntax_error():
    with pytest.raises(CmdSyntaxError):
        parse("A = if $BT == Debug ON else OFF", 1)


def test_copy(tmp_path):
    sb = {"SCBI_BDIR": str(tmp_path)}  # the whole test directory is the sandbox
    (tmp_path / "d" / "sub").mkdir(parents=True)
    (tmp_path / "d" / "sub" / "f").write_text("f")
    (tmp_path / "d" / "lnk").symlink_to("sub/f")
    (tmp_path / "a.h").write_text("a")
    (tmp_path / "b.h").write_text("b")
    (tmp_path / "out").mkdir()
    text = """
copy a.h one.h
copy *.h out
copy d out
copy d out
copy d newdir
copy d newdir
"""
    status, out, _ = run(tmp_path, text, env=sb)
    assert (status, out) == (0, "")
    assert (tmp_path / "one.h").read_text() == "a"
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["a.h", "b.h", "d", "one.h"]
    #  recursive, links kept as links, an existing directory is merged
    assert (tmp_path / "out" / "d" / "sub" / "f").read_text() == "f"
    assert _readlink(tmp_path / "out" / "d" / "lnk") == "sub/f"
    #  as cp -r: the first copy creates newdir, the second one copies into it
    assert (tmp_path / "newdir" / "sub" / "f").is_file() and (tmp_path / "newdir" / "d" / "sub" / "f").is_file()
    #  existing file replaced
    (tmp_path / "one.h").write_text("old")
    assert run(tmp_path, "copy b.h one.h", env=sb)[0] == 0 and (tmp_path / "one.h").read_text() == "b"


def test_copy_only_in_the_sandbox(tmp_path):
    sandbox = tmp_path / "bdir"
    sandbox.mkdir()
    (sandbox / "a.h").write_text("a")
    (tmp_path / "secret").write_text("s")
    (sandbox / "lnk").symlink_to(tmp_path / "secret")
    env = {"SCBI_BDIR": str(sandbox)}
    #  sources and destination in the sandbox: fine
    assert run(sandbox, "copy a.h b.h", env=env)[0] == 0 and (sandbox / "b.h").read_text() == "a"
    #  destination outside the sandbox (also through ..): error, nothing copied
    for dest in ((tmp_path / "outside.h").as_posix(), "../escape.h"):
        status, out, _ = run(sandbox, f"copy a.h {dest}", env=env)
        assert status == 1 and "not in the sandbox" in out and "nothing copied" in out
    assert not (tmp_path / "outside.h").exists() and not (tmp_path / "escape.h").exists()
    #  a source outside the sandbox, directly or through a symbolic link:
    #  error, nothing copied (not even the other sources)
    for src in ((tmp_path / "secret").as_posix(), "lnk"):
        status, out, _ = run(sandbox, f"copy a.h {src} out.h", env=env)
        assert status == 1 and "not in the sandbox" in out
    assert not (sandbox / "out.h").exists()
    #  the install prefix (--prefix outside the sandbox) is part of it
    prefix = tmp_path / "opt"
    prefix.mkdir()
    env2 = {**env, "SCBI_PREFIX": str(prefix)}
    assert run(sandbox, f"copy a.h {prefix.as_posix()}/a.h", env=env2)[0] == 0 and (prefix / "a.h").is_file()
    #  no sandbox at all: error
    status, out, _ = run(sandbox, "copy a.h c.h")
    assert status == 1 and "SCBI_BDIR" in out and not (sandbox / "c.h").exists()


def test_copy_into_the_prefix_itself(tmp_path):
    """The install prefix (or the sandbox) itself is a destination."""
    sandbox, prefix = tmp_path / "bdir", tmp_path / "opt"
    (sandbox / "lib").mkdir(parents=True)
    (sandbox / "lib" / "l.so").write_text("l")
    prefix.mkdir()
    env = {"SCBI_BDIR": str(sandbox), "SCBI_PREFIX": str(prefix)}
    assert run(sandbox, f"copy lib {prefix.as_posix()}", env=env)[0] == 0 and (prefix / "lib" / "l.so").is_file()
    assert run(sandbox, f"copy {prefix.as_posix()}/lib copied", env=env)[0] == 0
    assert (sandbox / "copied" / "l.so").is_file()


def test_sync_tree(tmp_path):
    sb = {"SCBI_BDIR": str(tmp_path)}
    (tmp_path / "src" / "sub").mkdir(parents=True)
    (tmp_path / "src" / "sub" / "f").write_text("f")
    (tmp_path / "src" / "a.c").write_text("a")
    (tmp_path / "src" / ".git").mkdir()
    (tmp_path / "src" / "lnk").symlink_to("a.c")
    (tmp_path / "install" / "old").mkdir(parents=True)
    (tmp_path / "install" / "keep.o").write_text("k")
    text = """
sync-tree --delete --exclude=.git --exclude=*.o src/. install
sync-tree src copy
sync-tree src/* flat
"""
    status, out, _ = run(tmp_path, text, env=sb)
    assert (status, out) == (0, "")
    #  the contents of src/., the others deleted (not the excluded ones)
    assert sorted(p.name for p in (tmp_path / "install").iterdir()) == ["a.c", "keep.o", "lnk", "sub"]
    assert _readlink(tmp_path / "install" / "lnk") == "a.c"
    #  without the trailing /: the directory itself
    assert (tmp_path / "copy" / "src" / "sub" / "f").read_text() == "f"
    #  several sources (a glob pattern)
    assert sorted(p.name for p in (tmp_path / "flat").iterdir()) == ["a.c", "lnk", "sub"]
    #  only what changed: a file of the destination not replaced when the
    #  same (size, time)
    ino = os.stat(tmp_path / "install" / "a.c").st_ino
    assert run(tmp_path, "sync-tree src/. install", env=sb)[0] == 0
    assert os.stat(tmp_path / "install" / "a.c").st_ino == ino


def test_sync_tree_only_in_the_sandbox(tmp_path):
    sandbox, prefix = tmp_path / "bdir", tmp_path / "opt"
    (sandbox / "src").mkdir(parents=True)
    (sandbox / "src" / "f").write_text("f")
    prefix.mkdir()
    (tmp_path / "secret").mkdir()
    (sandbox / "lnk").symlink_to(tmp_path / "secret")
    env = {"SCBI_BDIR": str(sandbox), "SCBI_PREFIX": str(prefix)}
    #  to the prefix (itself) and from it: fine
    assert run(sandbox, f"sync-tree src/. {prefix.as_posix()}", env=env)[0] == 0 and (prefix / "f").is_file()
    assert run(sandbox, f"sync-tree {prefix.as_posix()}/. back", env=env)[0] == 0 and (sandbox / "back" / "f").is_file()
    #  outside (directly, through .. or a link): refused, the hook stops
    for text in (f"sync-tree src {tmp_path.as_posix()}/out", "sync-tree src ../out",
                 f"sync-tree {tmp_path.as_posix()}/secret s",
                 "sync-tree lnk/. s", "sync-tree src lnk"):
        status, out, _ = run(sandbox, text + "\necho never", env=env)
        assert status == 1 and "not in the sandbox" in out and "nothing synchronized" in out
        assert "never" not in out
    assert not (tmp_path / "out").exists() and not (sandbox / "s").exists()
    assert not (tmp_path / "secret" / "f").exists()
    #  --delete on the sandbox or the prefix itself: refused
    for dest in (sandbox.as_posix(), prefix.as_posix()):
        status, out, _ = run(sandbox, f"sync-tree --delete src/. {dest}", env=env)
        assert status == 1 and "itself" in out
    assert (prefix / "f").is_file()
    #  no sandbox
    status, out, _ = run(sandbox, "sync-tree src s")
    assert status == 1 and "SCBI_BDIR" in out


@pytest.mark.parametrize("text, message", [
    ("sync-tree -a src out", "sync-tree: unknown option: -a (--delete, --exclude=PATTERN)"),
    ("sync-tree src", "sync-tree: missing destination"),
    ("sync-tree --delete src src2 out", "sync-tree: --delete with one source only"),
    ("sync-tree nothere out", "sync-tree: cannot stat 'nothere': No such file or directory"),
])
def test_sync_tree_errors(tmp_path, text, message):
    (tmp_path / "src").mkdir()
    (tmp_path / "src2").mkdir()
    status, out, _ = run(tmp_path, text, env={"SCBI_BDIR": str(tmp_path)})
    assert status == 1 and out.rstrip("\n").endswith(message)


def test_edit_file(tmp_path):
    sb = {"SCBI_BDIR": str(tmp_path)}
    (tmp_path / "c.txt").write_text("CFLAGS = -O2\nx\n")
    os.chmod(tmp_path / "c.txt", 0o640)
    os.link(tmp_path / "c.txt", tmp_path / "linked.txt")
    text = """
edit-file 's/-O2/-O3/;s/^x$/y/' c.txt
edit-file 's/CFLAGS/LDFLAGS/' c.txt out.txt
"""
    assert run(tmp_path, text, env=sb)[:2] == (0, "")
    assert (tmp_path / "c.txt").read_text() == "CFLAGS = -O3\ny\n"
    assert (tmp_path / "out.txt").read_text() == "LDFLAGS = -O3\ny\n"
    #  in place: a new file (its hard links not changed), the mode kept
    assert (tmp_path / "linked.txt").read_text() == "CFLAGS = -O2\nx\n"
    #  no permission bits on Windows
    assert sys.platform == "win32" or stat.S_IMODE(os.stat(tmp_path / "c.txt").st_mode) == 0o640
    #  nothing changed: the file not written again
    ino = os.stat(tmp_path / "c.txt").st_ino
    assert run(tmp_path, "edit-file s/nothere/x/ c.txt", env=sb)[0] == 0 and os.stat(tmp_path / "c.txt").st_ino == ino


def test_edit_file_only_in_the_sandbox(tmp_path):
    sandbox, plugins = tmp_path / "bdir", tmp_path / "scripts.d"
    sandbox.mkdir()
    plugins.mkdir()
    (sandbox / "f").write_text("a\n")
    (plugins / "tmpl").write_text("__V__\n")
    (tmp_path / "outside").write_text("o\n")
    env = {"SCBI_BDIR": str(sandbox), "SCBI_PLUGINS": str(plugins)}
    #  a template of the plug-ins directory edited into the sandbox: fine
    assert run(sandbox, f"edit-file s/__V__/1.0/ {plugins.as_posix()}/tmpl setup", env=env)[0] == 0
    assert (sandbox / "setup").read_text() == "1.0\n"
    #  outside, the plug-ins directory in place, a destination outside:
    #  refused, the hook stops
    for text in (f"edit-file s/o/x/ {tmp_path.as_posix()}/outside", f"edit-file s/V/x/ {plugins.as_posix()}/tmpl",
                 "edit-file s/a/b/ f ../out", f"edit-file s/o/x/ {tmp_path.as_posix()}/outside copied"):
        status, out, _ = run(sandbox, text + "\necho never", env=env)
        assert status == 1 and "not in the sandbox" in out and "never" not in out
    assert (tmp_path / "outside").read_text() == "o\n" and (plugins / "tmpl").read_text() == "__V__\n"
    assert not (tmp_path / "out").exists() and not (sandbox / "copied").exists()


@pytest.mark.parametrize("text, message", [
    ("edit-file s/a/b/", "edit-file: SCRIPT FILE [DEST] expected"),
    ("edit-file y/a/b/ f", "edit-file: -e expression #1: unknown command: `y' (s, d, a, i, c supported)"),
    ("edit-file s/a/b/ nothere", "edit-file: can't read nothere: No such file or directory"),
])
def test_edit_file_errors(tmp_path, text, message):
    (tmp_path / "f").write_text("a\n")
    status, out, _ = run(tmp_path, text, env={"SCBI_BDIR": str(tmp_path)})
    assert status != 0 and out.rstrip("\n").endswith(message)


def test_sed_system(tmp_path):
    """sed is always the system tool; edit-file is refused in a pipe."""
    if shutil.which("sed") is None:
        raise pytest.skip.Exception("no sed")
    (tmp_path / "f").write_text("a\n")
    status, out, _ = run(tmp_path, "sed s/a/b/ f\nsed -e s/a/c/ f\nprintf 'x\\n' | sed s/x/y/")
    assert (status, out) == (0, "b\nc\ny\n")
    assert (tmp_path / "f").read_text() == "a\n"
    status, out, _ = run(tmp_path, "printf 'x\\n' | edit-file s/x/y/ f", env={"SCBI_BDIR": str(tmp_path)})
    assert status != 0 and "built-ins cannot be used in a pipe" in out


def test_copy_from_the_plugins_directory(tmp_path):
    sandbox = tmp_path / "bdir"
    plugins = tmp_path / "scripts.d"
    (plugins / "patches").mkdir(parents=True)
    sandbox.mkdir()
    (plugins / "patches" / "f.h").write_text("p")
    (plugins / "lnk").symlink_to(tmp_path / "secret")
    (tmp_path / "secret").write_text("s")
    env = {"SCBI_BDIR": str(sandbox), "SCBI_PLUGINS": str(plugins)}
    #  a source in the plug-ins directory (a file, a directory): fine
    assert run(sandbox, f"copy {plugins.as_posix()}/patches/f.h f.h", env=env)[0] == 0
    assert (sandbox / "f.h").read_text() == "p"
    assert run(sandbox, f"copy {plugins.as_posix()}/patches d", env=env)[0] == 0 and (sandbox / "d" / "f.h").is_file()
    #  the plug-ins directory is read only: not a destination
    status, out, _ = run(sandbox, f"copy f.h {plugins.as_posix()}/g.h", env=env)
    assert status == 1 and "not in the sandbox" in out and not (plugins / "g.h").exists()
    #  a link of the plug-ins directory to a file outside: error
    status, out, _ = run(sandbox, f"copy {plugins.as_posix()}/lnk s", env=env)
    assert status == 1 and "or the plug-ins directory" in out and not (sandbox / "s").exists()
    #  without SCBI_PLUGINS: only the sandbox
    status, out, _ = run(sandbox, f"copy {plugins.as_posix()}/patches/f.h h.h", env={"SCBI_BDIR": str(sandbox)})
    assert status == 1 and "not in the sandbox" in out and not (sandbox / "h.h").exists()


@pytest.mark.parametrize("text, message", [
    ("copy -r a.h out", "copy: no option supported: -r"),
    ("copy a.h", "copy: missing destination"),
    ("copy nothere out", "copy: cannot stat 'nothere': No such file or directory"),
    ("copy a.h b.h nodir", "copy: target 'nodir' is not a directory"),
])
def test_copy_errors(tmp_path, text, message):
    (tmp_path / "a.h").write_text("a")
    (tmp_path / "b.h").write_text("b")
    (tmp_path / "out").mkdir()
    status, out, _ = run(tmp_path, text, env={"SCBI_BDIR": str(tmp_path)})
    assert status == 1 and out == f"m.yaml: config: line 10: {message}\n"
    #  not a refusal: the failure can be ignored (as with cp)
    status, out, _ = run(tmp_path, f"{text} || true\necho after", env={"SCBI_BDIR": str(tmp_path)})
    assert status == 0 and out.endswith("\nafter\n")


@pytest.mark.parametrize("text", [
    "copy /etc/hostname h || echo never\necho never",
    "copy a.h ../out.h\necho never",
    "delete-tree / || echo never\necho never",
    "delete d\necho never",
    #  in a plug-in function, $(output ...), ok(...), a word: the whole hook stops
    "f\necho never",
    "X = output f\necho never",
    "if ok(\"f\"):\n    echo never\necho never",
    "echo $(output f) never",
])
def test_refusal_stops_the_hook(tmp_path, text):
    sandbox = tmp_path / "bdir"
    (sandbox / "d").mkdir(parents=True)
    (sandbox / "a.h").write_text("a")
    reported = []
    status, out, _ = run(sandbox, "echo before\n" + text, env={"SCBI_BDIR": str(sandbox)},
                         functions={"f": ((), parse("copy /etc/hostname h || echo never\necho never", 1))},
                         fatal=reported.append)
    assert status == 1 and out.startswith("before\n") and "never" not in out, out
    #  the message, once to the errors of the hook, once to the fatal callback
    assert len(reported) == 1 and out == f"before\n{reported[0]}\n"
    assert "is not in the sandbox" in reported[0] or "use delete-tree" in reported[0]
    assert not (sandbox / "h").exists() and (sandbox / "d").is_dir()


def test_ok_external_command(tmp_path):
    text = ('if ok("sh -c \'echo out; exit {}\'"):\n    echo yes\nelse:\n    echo no')
    assert run(tmp_path, text.format(0))[:2] == (0, "yes\n")  # stdout discarded
    assert run(tmp_path, text.format(3))[:2] == (0, "no\n")
    text = 'if ok("ls $(if cross then --nope) . 2> /dev/null"):\n    echo yes'
    assert run(tmp_path, text)[:2] == (0, "yes\n")  # empty word removed, redirection
    assert run(tmp_path, 'if ok("ls --nope 2> /dev/null"):\n    echo yes\nelse:\n    echo no')[:2] == (0, "no\n")


def test_function_in_words(tmp_path):
    def go(text):
        out = []
        state = State({}, {"PATH": os.environ["PATH"]}, str(tmp_path), out.append, out.append)
        r = make(tmp_path, config_options=lambda: ["-DA=1", "-DB=x y"])
        return r.run(parse(text, 10), state), "".join(out)
    #  a list alone in an unquoted word: one argument per element
    assert go('printf "<%s>" $(config-options) end') == (0, "<-DA=1><-DB=x y><end>")
    #  in a larger word or quoted: joined with spaces
    assert go('printf "<%s>" -D$(config-options)') == (0, "<-D-DA=1 -DB=x y>")
    assert go('printf "<%s>" "$(all-variants a.b)" $(all-variants default) z') == (0, "<a b><z>")
    assert go('printf "<%s>" $(output-words echo "u  v") $(output echo "u  v")') == (0, "<u><v><u  v>")
    assert go('printf "<%s>" $(dirname /a/b/c)$(uppercase x)') == (0, "</a/bX>")
    #  same value as an assignment
    assert go('O = config-options\nprintf "<%s>" $O') == go('printf "<%s>" $(config-options)')
    status, out = go("echo $(nope x)")
    assert status == 1 and out.startswith("m.yaml: config: line 10: unknown function $(nope ...)")


def test_delete_only_in_the_sandbox(tmp_path):
    sandbox = tmp_path / "bdir"
    (sandbox / "m" / "install" / "lib").mkdir(parents=True)
    (sandbox / "m" / "install" / "lib" / "a.la").write_text("x")
    (sandbox / "m" / "install" / "lib" / "b.la").write_text("x")
    (sandbox / "m" / "install" / "bin").mkdir()
    outside = tmp_path / "outside"
    (outside / "keep").mkdir(parents=True)
    (outside / "keep" / "f").write_text("x")
    #  a link in the sandbox to a directory outside, and a link to a file
    (sandbox / "m" / "link").symlink_to(outside / "keep")
    env = {"SCBI_BDIR": str(sandbox)}

    def go(text, cwd=sandbox / "m"):
        out = []
        state = State({}, {"PATH": os.environ["PATH"]}, str(cwd), out.append, out.append)
        return make(tmp_path, env).run(parse(text, 10), state), "".join(out)

    #  globs, files and directories (recursively), missing paths ignored
    #  delete: a directory is an error (nothing deleted)
    status, out = go("delete install/lib/a.la install/bin")
    assert status == 1 and "is a directory (use delete-tree)" in out
    assert (sandbox / "m" / "install" / "lib" / "a.la").exists()
    assert go("delete-tree install/lib/*.la install/bin nope") == (0, "")
    assert not (sandbox / "m" / "install" / "bin").exists()
    assert list((sandbox / "m" / "install" / "lib").iterdir()) == []
    #  a symbolic link is removed, not its target
    assert go("delete link") == (0, "")
    assert not (sandbox / "m" / "link").exists() and (outside / "keep" / "f").exists()
    (sandbox / "m" / "link").symlink_to(outside / "keep")
    #  outside the sandbox: refused, nothing deleted
    #  link/../keep: m/keep on Windows (.. removed before the link is read)
    for path in ((outside / "keep").as_posix(), "../../outside/keep", "link/f",
                 *(["link/../keep"] if sys.platform != "win32" else []), "..", sandbox.as_posix(),
                 f"{sandbox.as_posix()}/m/..", "/"):
        status, out = go(f"delete-tree install {path}")
        assert status == 1 and "is not in the sandbox" in out and "nothing deleted" in out, path
        assert (outside / "keep" / "f").exists() and (sandbox / "m" / "install").exists(), path
    #  inside: a directory reached through .. but still in the sandbox
    assert go("delete-tree ../m/install") == (0, "")
    assert not (sandbox / "m" / "install").exists()
    #  no option, no operand, no sandbox
    assert go("delete -fr x")[0] == 1 and go("delete")[0] == 1
    out = []
    state = State({}, {"PATH": os.environ["PATH"]}, str(sandbox), out.append, out.append)
    assert make(tmp_path).run(parse("delete m", 10), state) == 1 and "SCBI_BDIR" in "".join(out)
    assert (sandbox / "m").exists()


def test_make_dir_only_in_the_sandbox(tmp_path):
    sandbox = tmp_path / "bdir"
    (sandbox / "m").mkdir(parents=True)
    prefix = tmp_path / "pfx"
    outside = tmp_path / "outside"
    outside.mkdir()
    (sandbox / "m" / "link").symlink_to(outside)
    (sandbox / "m" / "file").write_text("x")
    env = {"SCBI_BDIR": str(sandbox), "SCBI_PREFIX": str(prefix)}

    def go(text, cwd=sandbox / "m", env=env):
        out = []
        state = State({"PREFIX": str(prefix)}, {"PATH": os.environ["PATH"]}, str(cwd), out.append, out.append)
        return make(tmp_path, env).run(parse(text, 10), state), "".join(out)

    #  the parents created (mkdir -p), an existing directory not an error;
    #  the install prefix itself and under it
    assert go("make-dir a/b/c a/b ../n\nmake-dir $PREFIX $PREFIX/lib/x") == (0, "")
    assert (sandbox / "m" / "a" / "b" / "c").is_dir() and (sandbox / "n").is_dir()
    assert (prefix / "lib" / "x").is_dir()
    #  outside the sandbox (also through a link, ..): refused, nothing
    #  created, the hook stops
    for path in ((outside / "d").as_posix(), "link/d", "../../outside/d", "../..", "/tmp/scbi-x"):
        status, out = go(f"make-dir new {path} || echo never\necho never")
        assert status == 1 and "is not in the sandbox" in out and "nothing created" in out, path
        assert "never" not in out and not (sandbox / "m" / "new").exists(), path
    assert list(outside.iterdir()) == []
    #  a file in the way: an error, the hook goes on
    status, out = go("make-dir file/d || echo failed")
    assert status == 0 and "cannot create directory 'file/d'" in out and "failed" in out
    #  no option, no operand, no sandbox
    assert go("make-dir -p x")[0] == 1 and go("make-dir")[0] == 1 and not (sandbox / "m" / "x").exists()
    status, out = go("make-dir x", env={})
    assert status == 1 and "SCBI_BDIR" in out and not (sandbox / "m" / "x").exists()


def test_link_dir_only_in_the_sandbox(tmp_path):
    sandbox = tmp_path / "bdir"
    (sandbox / "m" / "t" / "sub").mkdir(parents=True)
    (sandbox / "m" / "t" / "f").write_text("x")
    (sandbox / "m" / "d").mkdir()
    (sandbox / "m" / "file").write_text("x")
    prefix = tmp_path / "pfx"
    prefix.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (sandbox / "m" / "out").symlink_to(outside)
    env = {"SCBI_BDIR": str(sandbox), "SCBI_PREFIX": str(prefix)}

    def go(text, env=env):
        out = []
        state = State({"PREFIX": str(prefix)}, {"PATH": os.environ["PATH"]}, str(sandbox / "m"), out.append, out.append)
        return make(tmp_path, env).run(parse(text, 10), state), "".join(out)

    #  a relative target is relative to the directory of the link, kept
    #  as written; an existing link is replaced (ln -sfn)
    assert go("link-dir t l\nlink-dir ../t d/l\nlink-dir $PREFIX pl") == (0, "")
    assert _readlink(sandbox / "m" / "l") == "t" and (sandbox / "m" / "l" / "f").is_file()
    assert _readlink(sandbox / "m" / "d" / "l") == "../t" and (sandbox / "m" / "d" / "l" / "sub").is_dir()
    assert _readlink(sandbox / "m" / "pl") == prefix.as_posix()
    assert go("link-dir t/sub l") == (0, "") and _readlink(sandbox / "m" / "l") == "t/sub"
    assert go("link-dir ../bdir/m/t $PREFIX/src") == (0, "") and (prefix / "src" / "f").is_file()
    #  the target or the link outside the sandbox (also through a link,
    #  ..): refused, nothing linked, the hook stops
    for args in (f"{outside.as_posix()} x", "out x", "../../outside x", "/tmp x", "t out/x", "t ../../x",
                 "t /tmp/scbi-x", "t ../..", f"t {sandbox.as_posix()}"):
        status, out = go(f"link-dir {args} || echo never\necho never")
        assert status == 1 and "nothing linked" in out and "never" not in out, args
    assert list(outside.iterdir()) == [] and not (sandbox / "m" / "x").exists()
    #  not a directory, a file or a directory in the way: an error, the
    #  hook goes on
    for args, msg in (("file x", "is not a directory"), ("nope x", "is not a directory"),
                      ("t d", "'d' exists and is a directory"), ("t file", "'file' exists and is a file")):
        status, out = go(f"link-dir {args} || echo failed")
        assert status == 0 and msg in out and "failed" in out, args
    assert (sandbox / "m" / "d").is_dir() and not (sandbox / "m" / "d").is_symlink()
    #  no option, one operand, no sandbox
    for text in ("link-dir -s t x", "link-dir t", "link-dir t x y", "link-dir"):
        assert go(text)[0] == 1 and not os.path.lexists(sandbox / "m" / "x"), text
    status, out = go("link-dir t x", env={})
    assert status == 1 and "SCBI_BDIR" in out and not os.path.lexists(sandbox / "m" / "x")
    #  link-dir TARGET... DIR (ln -s /some/dir/* .): a link in DIR named as
    #  each target, a file or a directory, relative to DIR as written
    (sandbox / "m" / "into").mkdir()
    assert go(f"link-dir {sandbox.as_posix()}/m/t/* into/") == (0, "")
    assert _readlink(sandbox / "m" / "into" / "f") == f"{sandbox.as_posix()}/m/t/f"
    assert (sandbox / "m" / "into" / "sub").is_dir()
    assert (
        go(f"link-dir {sandbox.as_posix()}/m/t/sub {prefix.as_posix()}/") == (0, "")
        and _readlink(prefix / "sub") == f"{sandbox.as_posix()}/m/t/sub"
    )
    assert go("link-dir ../t/sub into/") == (0, "") and _readlink(sandbox / "m" / "into" / "sub") == "../t/sub"
    #  a file or directory in the way, a missing target: that one not
    #  linked, the others are, the hook goes on
    (sandbox / "m" / "d" / "f").write_text("x")
    status, out = go("link-dir ../t/sub ../nope ../t/f ../file d/ || echo failed")
    assert status == 0 and "'d/f' exists and is a file, '../t/f' not linked" in out and "failed" in out
    assert "'../nope' (" in out and "does not exist" in out and _readlink(sandbox / "m" / "d" / "sub") == "../t/sub"
    assert _readlink(sandbox / "m" / "d" / "file") == "../file" and (sandbox / "m" / "d" / "f").read_text() == "x"
    status, out = go("link-dir t . || echo failed")
    assert status == 0 and f"'{os.path.join('.', 't')}' exists and is a directory" in out and "failed" in out
    assert go("link-dir t nodir/ || echo failed")[1].count("is not a directory") == 1
    #  refused: all checked first, nothing linked, the hook stops
    for args in (f"t {outside.as_posix()}/", f"{outside.as_posix()} .", "t/sub out/", "t/sub /tmp/", "t/.. .",
                 f"t/sub {outside.as_posix()} into"):
        status, out = go(f"link-dir {args} || echo never\necho never")
        assert status == 1 and "nothing linked" in out and "never" not in out, args
    assert list(outside.iterdir()) == [] and not os.path.lexists(sandbox / "m" / "into" / "t")


def test_read_from_the_module_sources(tmp_path):
    #  a developer's checkout: $SCBI_BDIR/<module>/src a link outside the
    #  sandbox, read (copy, sync-tree, edit-file with DEST, the target of
    #  link-dir), never written
    sandbox = tmp_path / "bdir"
    checkout = tmp_path / "checkout"
    (checkout / ".git").mkdir(parents=True)
    (checkout / "f").write_text("a=1\n")
    (sandbox / "m" / "tv" / "src").mkdir(parents=True)
    (sandbox / "m" / "tv" / "build").mkdir()
    (sandbox / "m" / "vcs").symlink_to(checkout)
    (sandbox / "m" / "src").symlink_to("vcs")
    other = tmp_path / "other"
    other.mkdir()
    env = {"SCBI_BDIR": str(sandbox)}

    def go(text):
        out = []
        state = State({}, {"PATH": os.environ["PATH"]}, str(sandbox / "m" / "tv" / "build"), out.append, out.append)
        return make(tmp_path, env).run(parse(text, 10), state), "".join(out)

    assert go("link-dir ../../src/.git ../src/.git\ncopy ../../src/f g\nsync-tree ../../src/. ../s\n"
              "edit-file s/1/2/ ../../src/f h") == (0, "")
    assert _readlink(sandbox / "m" / "tv" / "src" / ".git") == "../../src/.git"
    assert (sandbox / "m" / "tv" / "build" / "g").read_text() == "a=1\n"
    assert (sandbox / "m" / "tv" / "s" / "f").is_file()
    assert (sandbox / "m" / "tv" / "build" / "h").read_text() == "a=2\n"
    #  written: refused, the checkout unchanged
    for text in ("edit-file s/1/2/ ../../src/f", "copy g ../../src/x", "sync-tree g ../../src",
                 "link-dir ../tv ../../src/l", "make-dir ../../src/d", "delete ../../src/f"):
        status, out = go(f"{text} || echo never\necho never")
        assert status == 1 and "is not in the sandbox" in out and "never" not in out, text
    assert sorted(os.listdir(checkout)) == [".git", "f"] and (checkout / "f").read_text() == "a=1\n"
    #  the sources of another module: not read
    (sandbox / "o").mkdir()
    (sandbox / "o" / "src").symlink_to(other)
    status, out = go("link-dir ../../../o/src l || echo never")
    assert status == 1 and "is not in the sandbox" in out


def test_format_line(tmp_path):
    ref = "c-aws-lib git master sha-1 db3b4969\nc-aws-tools   git\tmaster sha-1 db3b4969\n"
    (tmp_path / "source-ref").write_text(ref)
    fmt = '"%-25s %-11s %-20s %-9s"'
    expected = ("c-aws-lib                 git         master               sha-1     db3b4969\n"
                "c-aws-tools               git         master               sha-1     db3b4969\n")
    status, out, _ = run(tmp_path, f"format-line {fmt} source-ref")
    assert (status, out) == (0, expected)
    #  appended to a file (twice), several files, a relative path after cd
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "other").write_text("c-x hg default rev 1 extra words")
    status, out, _ = run(tmp_path, f"format-line {fmt} source-ref >> all.txt\n"
                                   f"cd d\nformat-line {fmt} ../source-ref other >> ../all.txt")
    assert (status, out) == (0, "")
    assert (tmp_path / "all.txt").read_text() == expected * 2 + (
        "c-x                       hg          default              rev       1 extra words\n")
    #  fewer words than specs: no trailing blanks; a blank line kept; the
    #  literal text, %%, a precision, a right alignment
    (tmp_path / "f").write_text("a b\n\n  \nlong-word x y\n")
    status, out, _ = run(tmp_path, "format-line '[%-4s|%.3s] 100%% %3s;' f")
    assert (status, out) == (0, "[a   |b\n\n\n[long-word|x] 100%   y;\n")
    #  no spec: the words joined after the text
    assert run(tmp_path, "format-line '>' f")[1] == "> a b\n\n\n> long-word x y\n"
    #  errors: a bad conversion, a missing file (nothing printed), options,
    #  missing operands
    for text, msg in (("format-line '%d' f", "unsupported conversion"),
                      ("format-line %s f nope", "nope: No such file or directory, nothing printed"),
                      ("format-line %s d", "d: Is a directory"),
                      ("format-line -x %s f", "no option supported: -x"),
                      ("format-line %s", "FORMAT and FILE expected"),
                      ("format-line", "missing operand")):
        status, out, _ = run(tmp_path, f"{text} || echo failed")
        assert status == 0 and msg in out and "failed" in out and "[a" not in out, text


def test_build_records(tmp_path):
    from scbi.state import BuildState, SourceRef

    built = {"": BuildState("m", "x86_64", "default", source_id="vcs-dev", build_id="1234"),
             "lib": BuildState("lib", "x86_64", "default", source_id="vcs-NONE", build_id="abcd",
                               refs=[SourceRef("lib", "git", "master", "sha-1", "db3b")]),
             #  an aggregate meta-module: the sources of its modules
             "agg": BuildState("agg", "x86_64", "default", build_id="ef",
                               refs=[SourceRef("a", "git", "v1", "sha-1", "11"), SourceRef("b", "archive", "2.0")])}

    def go(text):
        return run(tmp_path, text, record=built.get)[:2]

    assert go("echo $(build-info source-id) $(build-info build-id)") == (0, "vcs-dev 1234\n")
    assert go("for F in source-id source-origin source-ref source-revision:\n    echo $(build-info $F lib)") == (
        0, "vcs-NONE\ngit\nmaster\ndb3b\n")
    #  not built, several sources: empty
    assert go("echo [$(build-info build-id nope)$(build-info source-ref agg)]") == (0, "[]\n")
    for text in ("build-info", "build-info nofield", "build-info build-id lib agg"):
        status, out = go(f"echo $({text})\necho never")
        assert status == 1 and "build-info: a field (source-id, " in out and "never" not in out, text

    assert go("source-refs agg nope lib") == (0, "a git v1 sha-1 11\nb archive 2.0\nlib git master sha-1 db3b\n")
    assert go("source-refs '%-4s|%s' lib > f\ncat f") == (0, "lib |git master sha-1 db3b\n")
    for text, msg in (("source-refs", "module expected"), ("source-refs %s", "module expected"),
                      ("source-refs -x lib", "module expected"), ("source-refs %d lib", "unsupported conversion")):
        status, out = go(f"{text} || echo failed")
        assert status == 0 and msg in out and "failed" in out, text


def test_link_dir_windows_fallbacks(tmp_path, monkeypatch):
    from scbi.hooks import sandbox

    (tmp_path / "t" / "sub").mkdir(parents=True)
    (tmp_path / "t" / "sub" / "f").write_text("x")
    real = str(tmp_path / "t")
    calls = []

    def symlink(target, link, target_is_directory=False):
        calls.append(("symlink", target, target_is_directory))
        raise OSError(1314, "A required privilege is not held by the client")

    def junction(target, link):
        calls.append(("junction", target))
        raise OSError(5, "Access is denied")

    #  elsewhere: a symbolic link only
    assert sandbox.make_dir_link("t", real, str(tmp_path / "a"), platform="linux") == "symlink"
    assert _readlink(tmp_path / "a") == "t"
    #  Windows: a symbolic link (backslashes), else a junction (absolute
    #  target), else a copy (links followed)
    (tmp_path / "t" / "lnk").symlink_to("sub")
    (tmp_path / "t" / "dangling").symlink_to("nope")
    monkeypatch.setattr(os, "symlink", symlink)
    monkeypatch.setattr(sandbox, "_junction", junction)
    assert sandbox.make_dir_link("x/t", real, str(tmp_path / "c"), platform="win32") == "copy"
    assert calls == [("symlink", "x\\t", True), ("junction", real)]
    assert (tmp_path / "c" / "sub" / "f").read_text() == "x" and (tmp_path / "c" / "lnk" / "f").is_file()
    assert not (tmp_path / "c" / "lnk").is_symlink() and not os.path.lexists(tmp_path / "c" / "dangling")
    monkeypatch.setattr(sandbox, "_junction", lambda target, link: os.mkdir(link))
    assert sandbox.make_dir_link("t", real, str(tmp_path / "j"), platform="win32") == "junction"
    #  never a copy into itself
    with pytest.raises(OSError, match="into itself"):
        monkeypatch.setattr(sandbox, "_junction", junction)
        sandbox.make_dir_link("t", real, str(tmp_path / "t" / "in"), platform="win32")


def test_delete_glob_skips_directories(tmp_path):
    sandbox = tmp_path / "bdir"
    (sandbox / "d" / "sub").mkdir(parents=True)
    (sandbox / "d" / "sub" / "f").write_text("x")
    (sandbox / "d" / "a").write_text("x")
    (sandbox / "d" / "b.la").write_text("x")
    (sandbox / "d" / "lnk").symlink_to("sub")
    env = {"SCBI_BDIR": str(sandbox)}
    #  delete d/*: the files and links, the directories matched skipped
    status, out, _ = run(sandbox, "delete d/*\necho after", env=env)
    assert (status, out) == (0, "after\n")
    assert [p.name for p in (sandbox / "d").iterdir()] == ["sub"]
    assert (sandbox / "d" / "sub" / "f").exists()
    #  a directory written as such (or from a variable) is still refused
    #  Windows: no * in a file name
    for text in ("delete d/sub", "D = d/sub\ndelete $D", *(["delete 'd/*'"] if sys.platform != "win32" else [])):
        if sys.platform != "win32":
            (sandbox / "d" / "*").mkdir(exist_ok=True)
        status, out, _ = run(sandbox, f"{text}\necho never", env=env)
        assert status == 1 and "is a directory (use delete-tree)" in out and "never" not in out, text
    #  a glob matching only directories: nothing deleted, no error
    assert run(sandbox, "delete d/s*", env=env)[:2] == (0, "")
    #  delete-tree d/*: the directories too
    assert run(sandbox, "delete-tree d/*", env=env)[:2] == (0, "")
    assert list((sandbox / "d").iterdir()) == []


def test_replace(tmp_path):
    status, out, _ = run(tmp_path, "echo $(replace 3.12.1 . _) $(replace a-b_c -_)\nX = replace 'a b' ' ' :\necho $X")
    assert (status, out) == (0, "3_12_1 abc\na:b\n")
    status, out, _ = run(tmp_path, "echo $(replace abc ab x)")
    assert status == 0 and "do not have the same length" in out


def test_calc_and_format(tmp_path):
    (tmp_path / "a").write_text("")
    status, out, _ = run(tmp_path, "LAST = 0007\nNUM = format %04d $(calc $LAST + 1)\necho $NUM\n"
                         "echo $(calc 2 + 3 * 4) $(calc (2+3)*4) $(calc -7 / 2) $(calc -7 % 2) $(calc - -3)\n"
                         "echo $(calc $LAST+1) $(calc $LAST * 2)\nX = calc '(1 + 2) * 3'\necho $X\n"
                         "echo $(format '%-4s|%x|%%|%+d|%05u' ab 255 3 42)")
    assert (status, out) == (0, "0008\n14 20 -3 -1 3\n8 14\n9\nab  |ff|%|+3|00042\n")


@pytest.mark.parametrize("text, error", [
    ("echo $(calc 1 / 0)", "calc: division by zero"),
    ("echo $(calc abc + 1)", "calc: 'abc': integer expected"),
    ("echo $(calc 1.5 + 1)", "calc: '.5': integer expected"),
    ("echo $(calc 1 +)", "calc: syntax error"),
    ("echo $(calc 1 2)", "calc: syntax error"),
    ("X = calc '(1 + 2'", "calc: ')' expected"),
    ("echo $(calc)", "calc: an expression expected"),
    ("echo $(format %d x)", "format: 'x': integer expected"),
    ("echo $(format %d)", "format: missing argument for '%d'"),
    ("echo $(format %d 1 2)", "format: too many arguments for '%d': 2"),
    ("echo $(format %q 1)", "format: unsupported conversion"),
    ("echo $(format)", "format: a format expected"),
])
def test_calc_and_format_errors(tmp_path, text, error):
    #  an error stops the hook
    status, out, _ = run(tmp_path, text + "\necho never")
    assert status == 1 and error in out and "never" not in out


def test_value_functions_in_assignments(tmp_path):
    (tmp_path / "f1").write_text("")
    status, out, _ = run(tmp_path, "Y = ls f1\necho [$Y]\nZ = dirname /a/b\necho [$Z]")
    assert (status, out) == (0, "[f1]\n[/a]\n")


def test_get_version_of_a_plugin_in_commands(tmp_path):
    from scbi.plan import PlanState

    r = make(tmp_path)
    r.ctx.plan = PlanState({"lib2": "lib2:2.0.1"})
    out = []
    state = State({}, {"PATH": os.environ["PATH"]}, str(tmp_path), out.append, out.append)
    assert r.run(parse("V = get-version lib2\necho $V $(get-version lib2)", 10), state) == 0
    assert "".join(out) == "2.0.1 2.0.1\n"


def test_for_several_names(tmp_path):
    status, out, _ = run(tmp_path, "L = a 1 b 2 c\nfor N V in $L:\n    echo $N=$V")
    assert (status, out) == (0, "a=1\nb=2\nc=\n")


def test_log(tmp_path):
    #  with the driver: the callback (level, message)
    logged = []
    status, out, _ = run(tmp_path, "X = b\nlog 1 a $X\nlog 2 50% done\nlog 1", log=lambda n, m: logged.append((n, m)))
    assert (status, out, logged) == (0, "", [(1, "a b"), (2, "50% done"), (1, "")])
    #  without: the message indented, to the output (redirections apply)
    status, out, _ = run(tmp_path, "log 1 a b\nlog 2 c > f\ncat f")
    assert (status, out) == (0, "  a b\n    c\n")
    for bad in ("log 0 x", "log x y", "log", "log -1 x"):
        status, out, _ = run(tmp_path, bad)
        assert status == 1 and "log: level must be an integer >= 1" in out, bad


def test_log_expansion(tmp_path):
    #  the words of the message are expanded as the ones of any command
    (tmp_path / "a.so").write_text("")
    logged = []
    text = """\
N = 2
L = x y
log $N step $N of $PREFIX
log 1 ${VARIANT%ult} ${MISSING:-none} $(uppercase $VARIANT)
log 1 "kept    spaces" $L
log 1 glob *.so , quoted "*.so"
"""
    status, out, _ = run(tmp_path, text, log=lambda n, m: logged.append((n, m)))
    assert status == 0 and out == ""
    assert logged == [(2, "step 2 of /p"), (1, "defa none DEFAULT"), (1, "kept    spaces x y"),
                      (1, "glob a.so , quoted *.so")]


@pytest.mark.parametrize("text, expected", [
    ("write f:\n    new\n", "new\n"),
    ("append f:\n    more\n", "orig\nmore\n"),
    ("write-raw f:\n    $X\n", "$X\n"),
    ("echo new > f", "new\n"),
    ("echo more >> f", "orig\nmore\n"),
    ("printf 'new\\n' > f", "new\n"),             # an external command
    ("printf 'more\\n' >> f", "orig\nmore\n"),
])
def test_write_breaks_hard_links(tmp_path, text, expected):
    #  the source tree of a build is hard-linked to the sources of the
    #  modules: writing to a file of the tree never changes the other link
    src = tmp_path / "checkout.txt"
    src.write_text("orig\n")
    src.chmod(0o640)
    os.link(src, tmp_path / "f")
    status, out, _ = run(tmp_path, text)
    assert status == 0, out
    assert (tmp_path / "f").read_text() == expected
    assert src.read_text() == "orig\n"
    assert (tmp_path / "f").stat().st_nlink == 1
    #  no permission bits on Windows
    assert sys.platform == "win32" or (tmp_path / "f").stat().st_mode & 0o777 == 0o640


def test_append_assignment(tmp_path):
    #  NAME += value: the words added to the current value
    _, out, state = run(tmp_path, "G = -g -m\nG += -x\nprintf '<%s>' $G\necho")
    assert out == "<-g><-m><-x>\n"
    assert state.vars["G"] == ["-g", "-m", "-x"]
    #  an unset variable: the value alone; a single word stays a word
    _, _, state = run(tmp_path, "A += x\nB = one\nB += two\nC = c\nC +=\nD += a b")
    assert state.vars["A"] == "x"
    assert state.vars["B"] == ["one", "two"]
    assert state.vars["C"] == "c"
    assert state.vars["D"] == ["a", "b"]
    #  a function, export
    _, out, state = run(tmp_path, "V = v\nV += uppercase x\nexport E = a\nexport E += b\nsh -c 'echo $E'")
    assert state.vars["V"] == ["v", "X"]
    assert out == "a b\n"
    #  operators: only after output, as with =
    with pytest.raises(CmdSyntaxError):
        parse("X += a | b", 1)


def test_store_set_key(tmp_path):
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    env = {"SCBI_PLUGINS": str(plugins)}
    assert run(tmp_path, "store-set-key LICKEY 89AX", env=env)[0] == 0
    assert (plugins / ".store").read_text() == "LICKEY 89AX\n"
    #  replaces the value, the other keys kept
    assert run(tmp_path, "store-set-key LICKEY 1234", env=env)[0] == 0
    assert run(tmp_path, "store-set-key OTHER x", env=env)[0] == 0
    assert sorted((plugins / ".store").read_text().splitlines()) == ["LICKEY 1234", "OTHER x"]
    #  errors: wrong number of arguments, a key which is not one word
    status, out, _ = run(tmp_path, "store-set-key LICKEY", env=env)
    assert status == 1 and "nothing recorded" in out
    status, out, _ = run(tmp_path, "store-set-key 'A B' x", env=env)
    assert status == 1 and "not a key" in out
    assert sorted((plugins / ".store").read_text().splitlines()) == ["LICKEY 1234", "OTHER x"]


def test_move(tmp_path):
    sandbox = tmp_path / "bdir"
    (sandbox / "d").mkdir(parents=True)
    (sandbox / "a").write_text("a")
    (sandbox / "b").write_text("b")
    (sandbox / "tree" / "sub").mkdir(parents=True)
    (sandbox / "tree" / "sub" / "f").write_text("f")
    (sandbox / "lnk").symlink_to("tree")
    env = {"SCBI_BDIR": str(sandbox)}
    #  renamed; moved into a directory; several into a directory; a link
    #  moved, not its target
    assert run(sandbox, "move a a2", env=env)[:2] == (0, "")
    assert (sandbox / "a2").read_text() == "a" and not (sandbox / "a").exists()
    assert run(sandbox, "move tree d", env=env)[:2] == (0, "")
    assert (sandbox / "d" / "tree" / "sub" / "f").read_text() == "f"
    assert run(sandbox, "move a2 b d/", env=env)[:2] == (0, "")
    assert sorted(p.name for p in (sandbox / "d").iterdir()) == ["a2", "b", "tree"]
    assert run(sandbox, "move lnk lnk2", env=env)[:2] == (0, "")
    assert _readlink(sandbox / "lnk2") == "tree"
    #  refusals: nothing moved, the hook stops
    (sandbox / "c").write_text("c")
    for text, msg in (("move c ../out", "is not in the sandbox"),
                      ("move ../x c2", "is not in the sandbox"),
                      ("move nope c2", "cannot stat 'nope'"),
                      ("move c d/b c3", "is not a directory"),
                      ("move d d/tree", "subdirectory of itself")):
        status, out, _ = run(sandbox, f"{text}\necho never", env=env)
        assert status == 1 and msg in out and "never" not in out, text
        assert (sandbox / "c").exists()
    #  errors: options, operands
    for text, msg in (("move -f c d", "no option supported: -f"),
                      ("move c", "SRC and DEST expected"),
                      ("move", "missing operand")):
        status, out, _ = run(sandbox, f"{text} || echo failed", env=env)
        assert status == 0 and msg in out and "failed" in out, text
    #  no sandbox
    status, out, _ = run(sandbox, "move c c2")
    assert status == 1 and "no sandbox" in out


def test_make_link_windows(tmp_path, monkeypatch):
    from scbi.hooks import sandbox

    (tmp_path / "dir").mkdir()
    (tmp_path / "file").write_text("x")
    #  elsewhere: a symbolic link, even dangling
    sandbox.make_link("nope", str(tmp_path / "l0"), platform="linux")
    assert _readlink(tmp_path / "l0") == "nope"

    def symlink(target, link, target_is_directory=False):
        raise OSError(1314, "A required privilege is not held by the client")

    monkeypatch.setattr(os, "symlink", symlink)
    monkeypatch.setattr(sandbox, "_junction", lambda target, link: os.mkdir(link))
    #  Windows: a directory by make_dir_link, a file copied
    assert sandbox.make_link("dir", str(tmp_path / "l1"), platform="win32") == "junction"
    assert sandbox.make_link("file", str(tmp_path / "l2"), platform="win32") == "copy"
    assert (tmp_path / "l2").read_text() == "x"
    with pytest.raises(OSError):
        sandbox.make_link("nope", str(tmp_path / "l3"), platform="win32")


def test_windows_command(tmp_path):
    from scbi.winexec import windows_command

    bindir = tmp_path / "bin"
    bindir.mkdir()
    #  Windows: shutil.which finds the programs with a PATHEXT suffix
    exe = ".exe" if sys.platform == "win32" else ""
    for name in ("sh", "bash", "python"):
        (bindir / f"{name}{exe}").write_text("")
        (bindir / f"{name}{exe}").chmod(0o755)
    path = str(bindir)
    sh, bash, python = (str(shutil.which(n, path=path)) for n in ("sh", "bash", "python"))
    script = tmp_path / "configure"
    #  a #! line: its interpreter (env NAME, /bin/NAME, an argument kept)
    script.write_text("#!/bin/sh\r\necho\n")
    assert windows_command(["./configure", "-x"], str(script), path) == ([sh, str(script), "-x"], sh)
    script.write_text("#! /usr/bin/env bash -e\n")
    assert windows_command(["c"], str(script), path)[0] == [bash, "-e", str(script)]
    #  python3 not found: python
    script.write_text("#!/usr/bin/env python3\n")
    assert windows_command(["c"], str(script), path)[0] == [python, str(script)]
    #  no #! line: sh
    script.write_text("echo\n")
    assert windows_command(["c"], str(script), path)[0] == [sh, str(script)]
    #  a program, a batch file, an interpreter not found: unchanged
    script.write_bytes(b"MZ\x90\x00")
    assert windows_command(["c"], str(script), path) == (["c"], str(script))
    assert windows_command(["npm"], "C:/n/npm.CMD", path) == (["npm"], "C:/n/npm.CMD")
    script.write_text("#!/usr/bin/perl\n")
    assert windows_command(["c"], str(script), path) == (["c"], str(script))


def test_drain_threads():
    """The output of the commands read by threads (Windows: no select on
    pipes): each stream to its sink, all the data, in order per stream."""
    import subprocess

    from scbi.hooks.cmdlang import _drain_threads

    code = "import sys\nfor i in range(2000):\n    print(i)\n    print('e', i, file=sys.stderr)\n"
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, err = [], []
    _drain_threads([(proc.stdout, out.append), (proc.stderr, err.append)])
    assert proc.wait() == 0
    assert "".join(out).split() == [str(i) for i in range(2000)]
    assert "".join(err).splitlines() == [f"e {i}" for i in range(2000)]


def test_windows_argv(tmp_path, monkeypatch):
    """On Windows, a program by the path found in PATH (not searched again
    by CreateProcess: System32 first), a script given to its interpreter."""
    import types

    from scbi import winexec

    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "prog.exe").write_bytes(b"MZ\x90\x00")
    (bindir / "sh.exe").write_bytes(b"MZ\x90\x00")
    #  sh as shutil.which finds sh.exe on Windows (PATHEXT)
    (bindir / "sh").write_bytes(b"MZ\x90\x00")
    (bindir / "tool").write_text("#!/bin/sh\necho\n")
    for name in ("prog.exe", "sh.exe"):
        (bindir / name).chmod(0o755)
    #  winexec as on Windows (not the rest: shutil.which keeps its rules)
    monkeypatch.setattr(winexec, "sys", types.SimpleNamespace(platform="win32"))
    path = str(bindir)
    exe, tool = str(bindir / "prog.exe"), str(bindir / "tool")
    #  Windows: sh.EXE (PATHEXT); elsewhere the file sh (not executable)
    sh = shutil.which("sh", path=path) or str(bindir / "sh")
    assert winexec.windows_argv(["prog.exe", "a"], path, str(tmp_path)) == [exe, "a"]
    #  a script without extension (found as bash does), run by sh
    assert winexec.windows_argv(["tool", "a"], path, str(tmp_path)) == [sh, tool, "a"]
    assert winexec.windows_argv(["nope", "a"], path, str(tmp_path)) == ["nope", "a"]


def test_drain_threads_crlf():
    """The \\r\\n of a Windows program as \\n, also across the chunks read."""
    import io

    from scbi.hooks.cmdlang import _drain_threads

    class Chunks(io.RawIOBase):
        def __init__(self, parts):
            self.parts = list(parts)

        def read1(self, n=-1):
            return self.parts.pop(0) if self.parts else b""

    out = []
    _drain_threads([(Chunks([b"a\r", b"\nb\r\n", b"c\r"]), out.append)])
    assert "".join(out) == "a\nb\nc\r"


def test_sandbox_host_path_windows(monkeypatch):
    """Windows: an absolute POSIX path of a plug-in is the one of MSYS2
    (cygpath), as for the MSYS2 tools; the real paths with /."""
    from scbi.hooks import sandbox

    if sys.platform != "win32":
        assert sandbox.host_path("/tmp") == "/tmp"
    monkeypatch.setattr(sandbox, "_WINDOWS", True)
    monkeypatch.setattr(sandbox, "native_path", lambda p: "D:/msys64" + p)
    assert sandbox.host_path("/etc/hostname") == "D:/msys64/etc/hostname"
    assert sandbox.host_path("rel/x") == "rel/x" and sandbox.host_path("D:/x") == "D:/x"
    assert sandbox.host_path("//server/share") == "//server/share"
    assert "\\" not in sandbox.real("/usr")


def test_command_line():
    """Windows: the arguments a program of MSYS2 would expand (wildcards)
    or read (single quotes) in double quotes, the others as subprocess
    gives them (backslashes doubled before a quote only)."""
    from scbi.winexec import command_line

    assert command_line(["printf", "%s", "a b"]) == ["printf", "%s", "a b"]
    assert command_line(["printf", "d/*", "a b"]) == 'printf "d/*" "a b"'
    assert command_line(["echo", "it's", 'a"b']) == 'echo "it\'s" a\\"b'
    assert command_line(["x", 'q"*', "e\\*\\"]) == 'x "q\\"*" "e\\*\\\\"'
