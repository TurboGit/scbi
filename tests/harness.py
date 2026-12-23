"""Harness of the regression testsuite (tests/drivers/testNNN.py).

Each driver is a pytest test using the fixture ``t`` (a :class:`Driver`):
it runs in its own copy of the test root (scripts.d, .root/repos...), so
drivers are independent and can run in parallel (pytest-xdist).

    def test(t):
        t.runs("./scbi -s -c test1")
        t.clean_diff('''\\
    xxxx/xx/xx xx:xx:xx : Building test1 [default] (master)
    ...
    ''')

- ``t.runs(cmd)`` / ``t.nruns(cmd)``: run a command line (status 0 /
  not 0 expected), its output (standard output and error) becomes the
  *output* the next checks look at. ``./scbi ...`` runs the driver in the
  test process (``SCBI_TEST_SUBPROCESS=1``: in a process), other commands
  with bash;
- checks on the output: ``diff``, ``clean_diff`` (time stamps, the
  current directory... masked), ``grep``, ``ngrep``; on values: ``ok``,
  ``nok`` (as the ``test`` command), ``is_``, ``isnt``;
- output filters: ``trim_output``, ``clean_output``, ``sort_output``,
  ``no_output_version``, ``sort_output_n_first_lines``,
  ``sort_output_but_n_lines``, ``sort_output_but_first_line``;
- shell state: ``t.sh(code)`` runs bash code (the output is available as
  the file ``$TEST_OUTPUT``, changes to it are kept), ``t.set``,
  ``t.unset``, ``t.cd``, ``t.value``.

A failing check does not stop the driver: all failures are reported at
the end, with their line in the driver.
"""

from __future__ import annotations

import difflib
import functools
import inspect
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TESTS = REPO / "tests"
SRC = REPO / "src"

#  a Windows Python (the MSYS2 tools give bash, grep...): the paths given
#  to the drivers are written C:/x/y, the paths of bash (/c/x/y) converted
WINDOWS = sys.platform == "win32"
#  the environment kept on Windows (the processes need it)
_WINDOWS_ENV = ("SYSTEMROOT", "SystemRoot", "WINDIR", "TEMP", "TMP", "PATHEXT", "COMSPEC", "USERPROFILE",
                "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "MSYSTEM", "MINGW_PREFIX", "MSYS2_PATH_TYPE")


#  bash of the PATH of the harness (a test may change its PATH; on Windows
#  bash.exe of System32 is the WSL launcher)
_BASH = (shutil.which("bash") or "bash") if WINDOWS else "bash"


def native(path: str) -> str:
    """The Windows form of an MSYS2 path (D:/msys64/usr/bin for
    /usr/bin) on Windows, the path elsewhere: the expected outputs of
    Windows."""
    return _cygpath("-m", [path])[0] if WINDOWS else path


def _posix(path) -> str:
    """A path given to the drivers: C:/x/y on Windows."""
    return Path(path).as_posix() if WINDOWS else str(path)


#  cygpath of MSYS2 (a test may write a fake one in its PATH)
_CYGPATH = (shutil.which("cygpath") or "cygpath") if WINDOWS else "cygpath"


def _cygpath(option: str, values: list[str]) -> list[str]:
    """``cygpath OPTION... VALUE...``: the values converted (unchanged when
    cygpath fails)."""
    if not values:
        return []
    proc = subprocess.run([_CYGPATH, *option.split(), *values], capture_output=True, text=True)
    out = proc.stdout.split("\n")
    return out[:len(values)] if proc.returncode == 0 and len(out) > len(values) else list(values)


@functools.cache
def _msys_path(path: str) -> str:
    """The MSYS2 form of a Windows path (/tmp/x, /c/x)."""
    return _cygpath("-u", [path])[0]


def _windows_args(args: list[str]) -> list[str]:
    """The arguments given by bash to a Windows program, as MSYS2 converts
    them: an MSYS2 path (/x, --opt=/x, $PWD expanded) in the Windows form."""
    out = list(args)
    todo = []
    for i, a in enumerate(args):
        m = re.match(r"^(-[-\w:]*=)?(/[^/].*)$", a)
        if m:
            todo.append((i, m.group(1) or "", m.group(2)))
    for (i, opt, _), win in zip(todo, _cygpath("-m", [p for _, _, p in todo])):
        out[i] = opt + win
    return out


def _windows_env(old: dict[str, str], new: dict[str, str]) -> dict[str, str]:
    """The environment printed by bash (MSYS2) for a Windows Python: the
    paths given to bash come back in the MSYS2 form (/tmp/x for D:/...):
    a value bash did not change is the one given, a new or changed
    absolute path is converted (as MSYS2 does for a Windows program)."""
    wpaths = [k for k, v in old.items() if k in new and re.match(r"^[A-Za-z]:[\\/]", v)]
    for k, msys in zip(wpaths, _cygpath("-u", [old[k] for k in wpaths])):
        if new[k] == msys:
            new[k] = old[k]
    changed = [k for k, v in new.items() if old.get(k) != v and v.startswith("/") and k != "PATH"
               and ":" not in v and not k.startswith("BASH_FUNC_")]
    for k, win in zip(changed, _cygpath("-m", [new[k] for k in changed])):
        new[k] = win
    #  PATH: the one given if bash did not change it, else converted
    if "PATH" in new and "PATH" in old:
        if new["PATH"] == _cygpath("-u -p", [old["PATH"]])[0]:
            new["PATH"] = old["PATH"]
        else:
            new["PATH"] = _cygpath("-w -p", [new["PATH"]])[0]
    return new


#  characters needing bash to expand a command line
_SHELL_CHARS = re.compile(r"[$`*?\[\]'\"\\{}~]")
_SHELL_OPS = re.compile(r"[|&;<>()]")


def _git_files(path: Path, new: bool = False) -> list[Path] | None:
    """The tracked files under ``path``, and the new (not ignored) ones
    with ``new`` (None when not in a git tree)."""
    cmd = ["git", "ls-files", "-z", "--cached"] + (["--others", "--exclude-standard"] if new else [])
    try:
        proc = subprocess.run([*cmd, "--", str(path)], cwd=REPO, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    files = [REPO / f for f in proc.stdout.decode().split("\0") if f]
    #  a nested repository is listed as a directory: not a file to copy
    files = [f for f in files if f.is_file() or f.is_symlink()]
    return files or None


def _copy_tree(src: Path, dst: Path, new: bool = False) -> None:
    """Copy the tracked files of ``src`` (and the new ones with ``new``;
    everything when not in git)."""
    files = _git_files(src, new)
    if files is None:
        if src.is_dir():
            shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)
        return
    for f in files:
        target = dst / f.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target, follow_symlinks=False)


def make_root(root: Path) -> None:
    """The test root: the layout of tests/ the drivers expect."""
    #  the test plug-ins being written are used before being committed
    _copy_tree(TESTS / "scripts.d", root / "scripts.d", new=True)
    for pkgs in (REPO / "scripts.d").glob(".os-packages*.yaml"):
        shutil.copy2(pkgs, root / "scripts.d" / pkgs.name)
    for d in ("repos", ".archives", ".store"):
        _copy_tree(TESTS / ".root" / d, root / ".root" / d)
    patches = root / ".root" / ".patches"
    patches.mkdir(parents=True, exist_ok=True)
    for p in (root / ".root" / "repos").glob("*.patch"):
        shutil.copy2(p, patches / p.name)
    (root / ".root" / "builds" / "install").mkdir(parents=True, exist_ok=True)
    (root / "logs").mkdir(exist_ok=True)
    try:
        (root / "fixtures").symlink_to(TESTS / "fixtures")
    except OSError:
        #  Windows without the privilege for symbolic links
        shutil.copytree(TESTS / "fixtures", root / "fixtures")
    wrapper = root / "scbi"
    #  the Python running the tests (Windows: its path and PYTHONPATH in
    #  the Windows form, ; separated)
    sep = os.pathsep
    with open(wrapper, "w", encoding="utf-8", newline="\n") as f:
        f.write("#!/bin/bash\n"
                f'SCBI_ARGV0="$0" PYTHONPATH="{_posix(SRC)}${{PYTHONPATH:+{sep}$PYTHONPATH}}" '
                f'exec "{_posix(sys.executable)}" -m scbi "$@"\n')
    wrapper.chmod(0o755)


def base_env(root: Path) -> dict[str, str]:
    """The environment of the drivers (the settings of the former
    tests/run)."""
    keep = ("HOME", "USER", "LOGNAME", "SHELL", "TERM", "TMPDIR") + (_WINDOWS_ENV if WINDOWS else ())
    env = {k: os.environ[k] for k in keep if k in os.environ}
    sroot = _posix(root / ".root")
    env.update({
        "LANG": "C", "CDPATH": "", "PATH": f"{_posix(root)}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}",
        "ROOTDIR": _posix(root), "TESTREPOS": f"{sroot}/repos",
        "SCBI_TESTSUITE": "yes", "SCBI_ROOT": sroot, "SCBI_ARCHIVES": f"{sroot}/.archives",
        "SCBI_PATCH": f"{sroot}/.patches", "SCBI_GIT_REPO": f"{sroot}/git", "SCBI_SVN_REPO": "",
        "SCBI_HG_REPO": "", "TODAY": "", "SCBI_EMAIL_NOTIFICATION": "no",
        "SCBI_BINARY_STORE_ASYNC": "no", "SCBI_PLUGINS": _posix(root / "scripts.d"),
    })
    if WINDOWS:
        #  the host of the expected outputs
        env["SCBI_TEST_HOST"] = "x86_64-linux-gnu"
        #  the Python of the standalone packages: the one of the tests
        #  (python3 may be the one of MSYS2)
        env["SCBI_PYTHON"] = _msys_path(Path(sys.executable).as_posix())
    return env


# ------------------------------------------------------------- filters


def _drop_last_empty(lines: list[str]) -> list[str]:
    #  sed '${/^$/d;}'
    return lines[:-1] if lines and lines[-1] == "" else lines


def _split(text: str) -> list[str]:
    lines = text.split("\n")
    return lines[:-1] if text.endswith("\n") else lines


def _join(lines: list[str]) -> str:
    return "".join(ln + "\n" for ln in lines)


_TS = re.compile(r"^[0-9/]* [0-9:]* :")


class CheckFailed(AssertionError):
    pass


class Driver:
    """The state of a driver: its root, environment, directory and the
    output of the last command."""

    def __init__(self, root: Path, test_file: str):
        self.root = root
        self.test_file = test_file
        self.env = base_env(root)
        self.cwd = _posix(root)
        self.output = ""
        self.status = 0
        self.checks = 0
        self.failures: list[str] = []
        self.subprocess = os.environ.get("SCBI_TEST_SUBPROCESS") == "1"

    # -------------------------------------------------------- reports

    def _line(self) -> int:
        for frame in inspect.stack():
            if frame.filename == self.test_file:
                return frame.lineno
        return 0

    def _check(self, ok: bool, what: str, detail: str = "") -> bool:
        self.checks += 1
        if not ok:
            msg = f"{Path(self.test_file).name}:{self._line()}: {what}"
            if detail:
                msg += "\n" + detail.rstrip("\n")
            self.failures.append(msg)
        return ok

    def report(self) -> str:
        return f"{len(self.failures)} of {self.checks} checks failed\n\n" + "\n\n".join(self.failures)

    # ---------------------------------------------------------- shell

    def _bash(self, code: str, capture: bool = True, **kw) -> subprocess.CompletedProcess:
        return subprocess.run([_BASH, "-c", code], cwd=self.cwd, env=self.env, capture_output=capture, **kw)

    def value(self, word: str) -> str:
        """A Bash word expanded (variables, $(...), quotes...)."""
        if not _SHELL_CHARS.search(word):
            return word
        proc = self._bash(f"printf '%s' {word}")
        return proc.stdout.decode(errors="surrogateescape")

    def text(self, text: str) -> str:
        """A here-document with an unquoted delimiter: variables, $(...)
        and backslash escapes expanded by Bash."""
        delim = "SCBI_TEST_EOF"
        proc = self._bash(f"cat <<{delim}\n{text}{delim}\n")
        return proc.stdout.decode(errors="surrogateescape")

    def words(self, line: str) -> list[str]:
        """A command line split into expanded words, as Bash does."""
        if not _SHELL_CHARS.search(line):
            return line.split()
        proc = self._bash(f"printf '%s\\0' {line}")
        return [w for w in proc.stdout.decode(errors="surrogateescape").split("\0")[:-1]]

    def set(self, name: str, word: str = "", export: bool = True) -> None:
        """``NAME=word`` (all variables are given to the commands)."""
        self.env[name] = self.value(word)
        if WINDOWS and name == "PATH" and ";" not in self.env[name]:
            #  as MSYS2 gives PATH to a Windows program (the driver)
            self.env[name] = _cygpath("-m -p", [self.env[name]])[0]
        elif WINDOWS and self.env[name].startswith("/") and ":" not in self.env[name]:
            #  an MSYS2 path ($PWD/x expanded by bash) for the driver
            self.env[name] = _cygpath("-m", [self.env[name]])[0]

    def binary_store_on(self, on: bool = True) -> None:
        """The binary stores used by the runs (as --binary-store: the ini
        key ``binary-store = yes`` of an ini file of the test), or not."""
        if not on:
            self.env.pop("SCBI_INI_FILE", None)
            return
        ini = self.root / ".binary-store.ini"
        ini.write_text("binary-store = yes\n")
        self.env["SCBI_INI_FILE"] = str(ini)

    def binary_stores(self, *entries) -> None:
        """The ``binary-stores`` of the test, in ``scripts.d/.env-stores.yaml``
        inherited by the default environment file (``.env.yaml``, written
        when missing; another environment file of the test has them with
        ``inherit: [stores]``), and the stores used (binary_store_on): each
        entry a URL or a mapping (url, mode, async), the strings expanded
        as Bash words; none without entries."""
        sdir = self.root / "scripts.d"
        if not (sdir / ".env.yaml").exists():
            (sdir / ".env.yaml").write_text("inherit: [stores]\n")
        lines = []
        for e in entries:
            if isinstance(e, str):
                e = self.value(e)
            else:
                e = {k: self.value(v) if isinstance(v, str) else v for k, v in e.items()}
            lines.append(f"  - {json.dumps(e)}")
        (sdir / ".env-stores.yaml").write_text("binary-stores:\n" + "".join(x + "\n" for x in lines)
                                              if lines else "binary-stores: []\n")
        self.binary_store_on()

    def unset(self, *names: str) -> None:
        for n in names:
            self.env.pop(n, None)

    def cd(self, path: str) -> None:
        path = self.value(path)
        if WINDOWS and path.startswith("/"):
            #  an MSYS2 path (/tmp)
            path = _cygpath("-m", [path])[0]
        self.cwd = _posix(os.path.normpath(os.path.join(self.cwd, path)))

    def sh(self, code: str) -> int:
        """Run Bash code (setup commands) as in the shell of the former
        drivers: the variables it sets (all exported, ``set -a``), the
        functions it exports and its current directory are kept for the
        following commands. ``$TEST_OUTPUT`` is the file of the output
        (the changes made to it are kept)."""
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=self.root, prefix=".output.") as f:
            f.write(self.output)
            path = f.name
        mark = "__SCBI_TEST_STATE__"
        pwd = '"$(/usr/bin/cygpath -m "$PWD")"' if WINDOWS else '"$PWD"'
        script = (f"set -a\n{code}\n__status=$?\nprintf '\\0{mark}\\0%s\\0' {pwd}\n"
                  "printenv -0\nexit $__status\n")
        try:
            env = dict(self.env, TEST_OUTPUT=path)
            proc = subprocess.run([_BASH, "-c", script], cwd=self.cwd, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.output = Path(path).read_text(encoding="utf-8", errors="surrogateescape")
        finally:
            os.unlink(path)
        data = proc.stdout.decode(errors="surrogateescape")
        if f"\0{mark}\0" in data:
            state = data.split(f"\0{mark}\0", 1)[1].split("\0")
            self.cwd = state[0]
            env = {}
            for item in state[1:]:
                name, sep, value = item.partition("=")
                if sep and name not in ("TEST_OUTPUT", "PWD", "OLDPWD", "SHLVL", "_", "__status"):
                    env[name] = value
            self.env = _windows_env(self.env, env) if WINDOWS else env
        return proc.returncode

    # -------------------------------------------------------- running

    def _run(self, cmd: str) -> tuple[int, str]:
        first = cmd.split(None, 1)[0] if cmd.split() else ""
        if first in ("./scbi", "scbi") and not self.subprocess and not _SHELL_OPS.search(cmd):
            args = self.words(cmd)[1:]
            return self._scbi(first, _windows_args(args) if WINDOWS else args)
        proc = self._bash(cmd, capture=False, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          stdin=subprocess.DEVNULL)
        out = proc.stdout.decode(errors="surrogateescape")
        return proc.returncode, out.replace("\r\n", "\n") if WINDOWS else out

    def _scbi(self, argv0: str, argv: list[str]) -> tuple[int, str]:
        """The driver in this process: environment, directory and standard
        streams of the process set for the call and restored after."""
        from scbi import cli

        saved_env, saved_cwd = dict(os.environ), os.getcwd()
        saved_streams = (sys.stdout, sys.stderr, sys.argv)
        sys.stdout.flush()
        sys.stderr.flush()
        fds = (os.dup(1), os.dup(2))
        with tempfile.TemporaryFile() as out:
            try:
                os.dup2(out.fileno(), 1)
                os.dup2(out.fileno(), 2)
                sys.stdout = io.TextIOWrapper(io.FileIO(1, "w", closefd=False), encoding="utf-8",
                                              errors="surrogateescape", write_through=True, newline="\n")
                sys.stderr = io.TextIOWrapper(io.FileIO(2, "w", closefd=False), encoding="utf-8",
                                              errors="surrogateescape", write_through=True, newline="\n")
                sys.argv = [argv0, *argv]
                os.environ.clear()
                os.environ.update(self.env)
                os.environ["SCBI_ARGV0"] = argv0
                os.chdir(self.cwd)
                try:
                    status = cli.main(argv)
                except SystemExit as e:
                    status = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
            finally:
                try:
                    sys.stdout.flush()
                    sys.stderr.flush()
                except (OSError, ValueError):
                    pass
                os.dup2(fds[0], 1)
                os.dup2(fds[1], 2)
                os.close(fds[0])
                os.close(fds[1])
                sys.stdout, sys.stderr, sys.argv = saved_streams
                os.environ.clear()
                os.environ.update(saved_env)
                os.chdir(saved_cwd)
                if WINDOWS:
                    #  the conversions of cygpath cached by the driver: a
                    #  test may have given a fake cygpath (test114)
                    from scbi import winexec

                    winexec.native_path.cache_clear()
                    winexec.msys_path.cache_clear()
            out.seek(0)
            text = out.read().decode(errors="surrogateescape")
            if WINDOWS:
                #  the \r\n of the Windows programs (scbi shell --run), as
                #  the MSYS2 terminal shows them
                text = text.replace("\r\n", "\n")
        return status or 0, text

    def runs(self, cmd: str) -> bool:
        """RUNS: the command succeeds."""
        self.status, self.output = self._run(cmd)
        return self._check(self.status == 0, f"RUNS {cmd}: status {self.status}", self.output[-3000:])

    def nruns(self, cmd: str) -> bool:
        """NRUNS: the command fails."""
        self.status, self.output = self._run(cmd)
        return self._check(self.status != 0, f"NRUNS {cmd}: status 0", self.output[-3000:])

    # --------------------------------------------------------- checks

    def diff(self, expected: str, windows: str | None = None) -> bool:
        """DIFF: the output is ``expected`` (on Windows ``windows`` when
        given: the outputs of Windows, ; lists, prog.exe...)."""
        if WINDOWS and windows is not None:
            expected = windows
        if self.output == expected:
            return self._check(True, "")
        d = "".join(difflib.unified_diff(expected.splitlines(True), self.output.splitlines(True),
                                         "expected", "output"))
        return self._check(False, "DIFF", d)

    def clean_diff(self, expected: str, windows: str | None = None) -> bool:
        """CLEAN-DIFF: DIFF after masking time stamps, directories,
        hashes... in the output and time stamps in ``expected``. The
        ``timing:`` lines (printed for builds taking 5s or more) are
        removed. On Windows ``windows`` when given."""
        if WINDOWS and windows is not None:
            expected = windows
        self.clean_output()
        self.trim_output()
        exp = _drop_last_empty([_TS.sub("xxxx/xx/xx xx:xx:xx :", ln) for ln in _split(expected)])
        self.output = _join([ln for ln in _split(self.output)
                             if not re.search(r"_[_]*TRACE:", ln)
                             and not re.search(r"^xxxx/xx/xx xx:xx:xx : timing: [0-9:]+$", ln)])
        return self.diff(_join(exp))

    def _grep(self, args: tuple[str, ...]) -> int:
        """``grep -q ARGS <output>`` (as osht: files given in ARGS are
        searched too), in the directory of the driver."""
        if not WINDOWS:
            with tempfile.NamedTemporaryFile("wb", dir=self.root, prefix=".output.") as f:
                f.write(self.output.encode(errors="surrogateescape"))
                f.flush()
                return subprocess.run(["grep", "-q", *args, f.name], cwd=self.cwd, env=self.env).returncode
        #  Windows: the file closed before grep reads it; the arguments
        #  given by the environment (a pattern with \ and " is changed by
        #  the command line of Windows, read by MSYS2)
        with tempfile.NamedTemporaryFile("wb", dir=self.root, prefix=".output.", delete=False) as f:
            f.write(self.output.encode(errors="surrogateescape"))
        try:
            argv = [*args, f.name]
            env = dict(self.env, **{f"_SCBI_GREP_{i}": a for i, a in enumerate(argv)})
            script = "set --" + "".join(f' "$_SCBI_GREP_{i}"' for i in range(len(argv))) + '\ngrep -q "$@"\n'
            return subprocess.run([_BASH, "-c", script], cwd=self.cwd, env=env).returncode
        finally:
            os.unlink(f.name)

    def grep(self, *args: str) -> bool:
        """GREP: ``grep -q args`` matches (the output, and the files of
        args)."""
        return self._check(self._grep(args) == 0, f"GREP {' '.join(args)}", self.output[-3000:])

    def ngrep(self, *args: str) -> bool:
        """NGREP: ``grep -q args`` does not match."""
        return self._check(self._grep(args) != 0, f"NGREP {' '.join(args)}", self.output[-3000:])

    def state(self, path: str, *keys: str) -> str:
        """The value ``keys`` of the build records (state.yaml) of the
        directory ``path`` of a module or of a build, as the output: a list
        of mappings gives a line per mapping (its values), "" without
        value."""
        import yaml

        path = self.value(path)
        if path.startswith("/"):
            #  Windows: an MSYS2 path ($PWD/x expanded by bash)
            path = native(path)
        try:
            with open(os.path.join(self.cwd, path, "state.yaml"), encoding="utf-8") as f:
                data = yaml.safe_load(f)
        except FileNotFoundError:
            data = {}
        for k in keys:
            data = (data or {}).get(k)
        if isinstance(data, list):
            text = "".join(" ".join(i.values()) + "\n" for i in data)
        else:
            text = "" if data is None else f"{data}\n"
        self.output = text
        return text

    def ok(self, test: str) -> bool:
        """OK: ``test <test>`` (Bash words) is true."""
        return self._check(self._bash(f"test {test}").returncode == 0, f"OK {test}")

    def nok(self, test: str) -> bool:
        """NOK: ``test ! <test>`` is true."""
        return self._check(self._bash(f"test ! {test}").returncode == 0, f"NOK {test}")

    def is_(self, left: str, op: str, right: str) -> bool:
        """IS: the values compared (osht semantics: == != =~, else the
        operator of test)."""
        ok = self._compare(left, op, right)
        return self._check(ok, f"IS {left!r} {op} {right!r}")

    def isnt(self, left: str, op: str, right: str) -> bool:
        ok = not self._compare(left, op, right)
        return self._check(ok, f"ISNT {left!r} {op} {right!r}")

    def _compare(self, left: str, op: str, right: str) -> bool:
        if op in ("=", "=="):
            return self._bash(f"[[ {left} == {right} ]]").returncode == 0
        if op == "!=":
            return self._bash(f"[[ {left} != {right} ]]").returncode == 0
        if op == "=~":
            return self._bash(f"[[ {left} =~ {right} ]]").returncode == 0
        return self._bash(f'[ {left} {op} {right} ]').returncode == 0

    # -------------------------------------------------------- filters

    def clean_output(self) -> None:
        """clean-up-osht-output: time stamps, the current directory,
        hashes, versions of squid, the reproduce lines."""
        home = self.env.get("HOME", "")
        pwd2 = self.cwd.replace(home, "~") if home else self.cwd
        #  Windows: the directory also as C:\x\y and /c/x/y
        pwds = [self.cwd.replace("/", "\\"), _msys_path(self.cwd)] if WINDOWS else []
        lines = []
        for ln in _split(self.output):
            ln = _TS.sub("xxxx/xx/xx xx:xx:xx :", ln)
            ln = re.sub(r"squid-cgi [0-9.]*", "squid-cgi v.vv", ln)
            ln = re.sub(r"\(....................\)", "(xxxxxxxxxxxxxxxxxxxx)", ln)
            ln = ln.replace(self.cwd, "<pwd>").replace(pwd2, "<pwd>")
            for p in pwds:
                ln = ln.replace(p, "<pwd>")
            ln = re.sub(r"\(FAILED\) (bash|scbi replay) (.*\.cmd)$", r"(FAILED) <reproduce> \2", ln)
            ln = re.sub(r"\(FAILED\) use (bash -x|--trace) option for debug$",
                        "(FAILED) use <debug> option for debug", ln)
            lines.append(ln)
        self.output = _join(_drop_last_empty(lines))

    def trim_output(self) -> None:
        """trim-osht-output: trailing blanks removed."""
        self.output = _join([re.sub(r" +$", "", ln) for ln in _split(self.output)])

    def sort_output(self) -> None:
        self.output = _join(sorted(_split(self.output), key=_sort_key))

    def no_output_version(self) -> None:
        """no-osht-output-version: versions (:1.2.3) masked as :x.x."""
        self.output = _join([re.sub(r":[0-9]*\.[0-9]*\.?[0-9]*", ":x.x", ln) for ln in _split(self.output)])

    def sort_output_n_first_lines(self, n: int) -> None:
        self.clean_output()
        lines = _split(self.output)
        self.output = _join(sorted(lines[:n], key=_sort_key) + lines[n:])

    def sort_output_but_n_lines(self, n: int) -> None:
        """sort-osht-output-but-n-lines: the n first lines kept, the n-th
        line removed from the rest (as the Bash version), the rest sorted."""
        lines = _split(self.output)
        rest = lines[: n - 1] + lines[n:]
        self.output = _join(lines[:n] + sorted(rest, key=_sort_key))

    def sort_output_but_first_line(self) -> None:
        self.sort_output_but_n_lines(1)


def _sort_key(line: str):
    #  sort with LANG=C: byte order
    return line.encode(errors="surrogateescape")
