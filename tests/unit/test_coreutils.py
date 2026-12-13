"""scbi.coreutils: the file commands done in Python."""

import hashlib
import os
import shutil
import subprocess
import sys
import time

import pytest

from scbi import coreutils


def _readlink(path) -> str:
    """The target of a link with / separators (Windows: \\)."""
    target = os.readlink(path)
    if sys.platform != "win32":
        return target
    #  an absolute target is read back as \\?\D:\x
    return target.removeprefix("\\\\?\\").replace("\\", "/")


def _tree(root, *paths):
    for p in paths:
        path = root / p
        if p.endswith("/"):
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(p)


# -------------------------------------------------------------------- mv

def test_mv_rename_and_into(tmp_path):
    _tree(tmp_path, "a/f", "b", "dest/")
    assert coreutils.mv(["a"], "c", str(tmp_path)) == (0, "")
    assert (tmp_path / "c/f").is_file() and not (tmp_path / "a").exists()
    assert coreutils.mv(["c", "b"], "dest", str(tmp_path)) == (0, "")
    assert (tmp_path / "dest/c/f").is_file() and (tmp_path / "dest/b").is_file()


def test_mv_missing(tmp_path):
    _tree(tmp_path, "x", "dest/")
    status, msgs = coreutils.mv(["x", "*", ".*"], "dest", str(tmp_path))
    assert status == 1
    assert msgs == ("mv: cannot stat '*': No such file or directory\n"
                    "mv: cannot stat '.*': No such file or directory\n")
    assert (tmp_path / "dest/x").is_file()


def test_mv_symlink_not_followed(tmp_path):
    _tree(tmp_path, "vcs/f")
    os.symlink("vcs", tmp_path / "src")
    assert coreutils.mv(["src"], "rep", str(tmp_path)) == (0, "")
    assert _readlink(tmp_path / "rep") == "vcs" and (tmp_path / "vcs/f").is_file()


def test_mv_not_a_directory(tmp_path):
    _tree(tmp_path, "a", "b", "c")
    assert coreutils.mv(["a", "b"], "c", str(tmp_path)) == (1, "mv: target 'c': Not a directory\n")


def test_mv_non_empty_directory(tmp_path):
    _tree(tmp_path, "d/x/f", "x/g")
    status, msgs = coreutils.mv(["x"], "d", str(tmp_path))
    assert status == 1 and msgs.startswith("mv: cannot move 'x' to 'd/x': ")


# ------------------------------------------------------------------ ln -s

def test_ln_s(tmp_path):
    assert coreutils.ln_s("../target", "lnk", str(tmp_path)) == (0, "")
    assert _readlink(tmp_path / "lnk") == "../target"
    assert coreutils.ln_s("x", "lnk", str(tmp_path)) == (
        1, "ln: failed to create symbolic link 'lnk': File exists\n")


def test_ln_s_into_directory(tmp_path):
    _tree(tmp_path, "d/")
    assert coreutils.ln_s("../a/vcs", "d", str(tmp_path)) == (0, "")
    assert _readlink(tmp_path / "d/vcs") == "../a/vcs"


# ---------------------------------------------------------- rmdir, mkdir

def test_rmdir_parents(tmp_path):
    _tree(tmp_path, "i/keep", "i/a/b/c/")
    coreutils.rmdir_parents(f"{tmp_path}/i/a/b/c")
    assert not (tmp_path / "i/a").exists() and (tmp_path / "i/keep").is_file()
    coreutils.rmdir_parents(f"{tmp_path}/i/nothere")
    assert (tmp_path / "i").is_dir()


def test_mkdir_p(tmp_path):
    assert coreutils.mkdir_p("a/b/c", str(tmp_path)) == (0, "")
    assert coreutils.mkdir_p("a/b/c", str(tmp_path)) == (0, "")
    _tree(tmp_path, "f")
    status, msgs = coreutils.mkdir_p("f/x", str(tmp_path))
    assert status == 1 and msgs.startswith("mkdir: cannot create directory 'f/x': ")


# ------------------------------------------------------------- checksums

@pytest.mark.parametrize("algo", ["md5", "sha1", "sha256"])
def test_checksum(tmp_path, algo):
    _tree(tmp_path, "a.tar.gz")
    status, out, err = coreutils.checksum(algo, ["a.tar.gz", "none"], str(tmp_path))
    digest = hashlib.new(algo, b"a.tar.gz").hexdigest()
    assert (status, out, err) == (1, f"{digest}  a.tar.gz\n", f"{algo}sum: none: No such file or directory\n")
    tool = shutil.which(f"{algo}sum")
    #  Windows: the tools of MSYS2 mark the binary mode (*name)
    if tool and sys.platform != "win32":
        real = subprocess.run([tool, "a.tar.gz"], cwd=tmp_path, capture_output=True, text=True).stdout
        assert out == real


# ------------------------------------------------------------------ find

def test_find_delete_old(tmp_path):
    _tree(tmp_path, "logs/old.log", "logs/x.txt", "logs/m/a.log", "logs/e/f/", "logs/k/keep")
    logs = str(tmp_path / "logs")
    #  ctime cannot be set: the files are now, find runs 3 days later
    coreutils.find_delete_old(logs, "1", now=time.time() + 3 * 86400)
    left = sorted(p.relative_to(tmp_path).as_posix() for p in (tmp_path / "logs").rglob("*"))
    #  m and e/f are emptied/empty but changed now (+3 days): removed; e is
    #  changed by the removal of f, as with find
    assert left == ["logs/k", "logs/k/keep", "logs/x.txt"]
    coreutils.find_delete_old(logs, "5", now=time.time() + 3 * 86400)
    assert (tmp_path / "logs/x.txt").is_file()
    coreutils.find_delete_old(logs, "bad")


@pytest.mark.skipif(sys.platform == "win32", reason="find -ctime (Windows: ctime is the creation time)")
@pytest.mark.skipif(shutil.which("find") is None, reason="no find")
def test_find_delete_old_as_find(tmp_path):
    """Nothing old: neither find nor the Python version removes anything;
    with -ctime -1 semantics (days=-1) everything matching is."""
    for root in ("py", "real"):
        _tree(tmp_path, f"{root}/a.log", f"{root}/b/c.log", f"{root}/e/", f"{root}/k/keep")
    coreutils.find_delete_old(str(tmp_path / "py"), "-1")
    for args in (["-name", "*.log", "-ctime", "+-1", "-delete"], ["-ctime", "+-1", "-empty", "-type", "d", "-delete"]):
        subprocess.run(["find", str(tmp_path / "real"), *args], capture_output=True)

    def files(root):
        return sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) if root.exists() else None

    assert files(tmp_path / "py") == files(tmp_path / "real")


# ------------------------------------------------------------------ grep

def test_grep():
    tags = "v1.2\nv1_2\n1.3\nv2.0+1\n"
    assert coreutils.grep(["1.2"], tags) == (0, "v1.2\nv1_2\n", "")
    assert coreutils.grep(["2.0+1"], tags) == (0, "v2.0+1\n", "")
    assert coreutils.grep(["9"], tags) == (1, "", "")
    assert coreutils.grep([], tags) == (2, "", coreutils.GREP_USAGE)


def test_grep_files(tmp_path):
    _tree(tmp_path, "f")
    assert coreutils.grep(["f", "f", "none"], "", str(tmp_path)) == (
        2, "f:f\n", "grep: none: No such file or directory\n")


@pytest.mark.skipif(shutil.which("grep") is None, reason="no grep")
@pytest.mark.parametrize("pattern", ["1.2", "2.0+1", "(1)", "1|2", "^1", "2$", "1\\+", "[12]"])
def test_grep_as_grep(pattern):
    tags = "v1.2\nv1_2\n1.3\nv2.0+1\nx(1)\n1|2\n11\n"
    real = subprocess.run(["grep", pattern], input=tags, capture_output=True, text=True,
                          env={"LANG": "C", "PATH": os.environ["PATH"]})
    assert coreutils.grep([pattern], tags) == (real.returncode, real.stdout, real.stderr)


def test_ln_s_rm_ln_s(tmp_path):
    """The vcs link of a module made again after its removal (each build):
    on Windows a symbolic link, a junction or a copy, removed as such."""
    from scbi import build

    _tree(tmp_path, ".vcs/repo/f", "m/")
    m = str(tmp_path / "m")
    assert coreutils.ln_s("../.vcs/repo", "vcs", m) == (0, "")
    assert (tmp_path / "m" / "vcs" / "f").is_file()
    build._rm(os.path.join(m, "vcs"))
    assert not os.path.lexists(os.path.join(m, "vcs")) and (tmp_path / ".vcs" / "repo" / "f").is_file()
    assert coreutils.ln_s("../.vcs/repo", "vcs", m) == (0, "")
    assert sorted(os.listdir(tmp_path / ".vcs" / "repo")) == ["f"]


def test_rmtree_writable(tmp_path):
    """Windows: rmtree removes the read-only files (made writable first),
    an error left is raised unless ignore_errors."""
    from scbi import winexec

    f = tmp_path / "ro"
    f.write_text("x")
    f.chmod(0o444)
    calls = []

    def fake(path, ignore_errors=False, onerror=None, **kw):
        handler = kw.get("onexc") or (lambda fn, p, e: onerror(fn, p, (type(e), e, None)))
        handler(lambda p: (calls.append(os.stat(p).st_mode & 0o200), os.unlink(p)), str(f), PermissionError())
        handler(os.unlink, str(tmp_path / "missing"), PermissionError())

    rmtree = winexec._rmtree_writable(fake)
    with pytest.raises(OSError):
        rmtree(str(tmp_path))
    assert calls == [0o200] and not f.exists()
    rmtree(str(tmp_path), ignore_errors=True)
