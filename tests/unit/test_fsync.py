"""scbi.fsync: rsync -a in Python, checked against rsync."""

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from scbi import fsync


def _readlink(path) -> str:
    """The target of a link with / separators (Windows: \\)."""
    target = os.readlink(path)
    if sys.platform != "win32":
        return target
    #  an absolute target is read back as \\?\D:\x
    return target.removeprefix("\\\\?\\").replace("\\", "/")

#  Windows: rsync of MSYS2 cannot be compared (other paths, no permissions)
HAS_RSYNC = shutil.which("rsync") is not None and sys.platform != "win32"


def _write(path, text, mode=0o644, mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    os.chmod(path, mode)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def _source(root):
    s = root / "src"
    _write(s / "a.c", "a\n", mtime=1_600_000_000)
    _write(s / "bin" / "run", "#!\n", 0o755, mtime=1_600_000_100)
    _write(s / "sub" / "deep" / "x.h", "x\n", mtime=1_600_000_200)
    _write(s / ".git" / "HEAD", "ref\n")
    _write(s / ".gitignore", "*.o\n")
    _write(s / "doc" / ".svn" / "e", "e\n")
    _write(s / "CVS" / "Root", "r\n")
    _write(s / "gen" / "out.txt", "g\n")
    os.symlink("a.c", s / "lnk")
    os.symlink("sub", s / "dlnk")
    os.chmod(s / "sub", 0o750)
    _fix_times(s)
    return s


def _fix_times(root, t=1_600_000_500):
    """The same times in every copy of a fixture (files with none set and
    directories, deepest first)."""
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for n in filenames:
            p = os.path.join(dirpath, n)
            if not os.path.islink(p) and os.stat(p).st_mtime > 1_700_000_000:
                os.utime(p, (t, t))
        os.utime(dirpath, (t, t))


def _tree(root, src=None):
    """(name, kind, mode, mtime, link target or content, shares the inode
    of the source)."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        for n in sorted(dirnames + filenames):
            p = os.path.join(dirpath, n)
            st = os.lstat(p)
            rel = Path(os.path.relpath(p, root)).as_posix()
            if stat.S_ISLNK(st.st_mode):
                out.append((rel, "l", _readlink(p)))
            elif stat.S_ISDIR(st.st_mode):
                out.append((rel, "d", stat.S_IMODE(st.st_mode), st.st_mtime_ns))
            else:
                shared = None
                if src is not None:
                    sp = os.path.join(src, rel)
                    shared = os.path.exists(sp) and os.lstat(sp).st_ino == st.st_ino
                text = Path(p).read_text(encoding="utf-8")
                out.append((rel, "f", stat.S_IMODE(st.st_mode), st.st_mtime_ns, text, shared))
    return sorted(out)


def _rsync_args(delete, excludes, link_dest, force):
    return ["rsync", "-a", *(["--delete"] if delete else []), *(["--force"] if force else []),
            *[f"--exclude={p}" for p in excludes], *([f"--link-dest={link_dest}"] if link_dest else [])]


SCENARIOS = {
    "contents": {"src": "src/.", "dst": "d/"},
    "contents-slash": {"src": "src/", "dst": "d"},
    "directory": {"src": "src", "dst": "d/."},
    "excludes": {"src": "src/.", "dst": "d/", "excludes": [".git", ".gitignore", ".svn", "CVS", "/gen", "deep/x.h"]},
    "link-dest": {"src": "src/.", "dst": "d/", "link_dest": "../src", "excludes": [".git"]},
    "link-dest-dir": {"src": "src", "dst": "d/.", "link_dest": "../src"},
    "delete": {"src": "src/.", "dst": "d/", "delete": True, "excludes": ["/keep", "*.o"],
               "before": ["keep/k", "old/o", "z.o", "stale"]},
    "update": {"src": "src/.", "dst": "d/", "before": ["a.c", "sub/deep/x.h=same"]},
    "type-change": {"src": "src/.", "dst": "d/", "force": True, "before": ["lnk/", "bin/run/", "dlnk"]},
    "wildcards": {"src": "src/.", "dst": "d/", "excludes": ["*.h", "b?n/", "su*/**/x.h", "[ab].c"]},
}


def _prepare(base, spec):
    _source(base)
    d = base / spec["dst"].rstrip("/.").rstrip("/")
    if spec["dst"].endswith("/."):
        d.mkdir(parents=True, exist_ok=True)
    for b in spec.get("before", []):
        name, _, content = b.partition("=")
        target = d / name.rstrip("/")
        if name.endswith("/"):
            _write(target / "inside", "i\n")
        elif content == "same":
            src = base / "src" / name
            _write(target, src.read_text(), mtime=os.stat(src).st_mtime)
        else:
            _write(target, "old\n")
    if d.exists():
        _fix_times(d, 1_650_000_000)
    return d


def _run_py(base, spec):
    out = []
    cwd = os.getcwd()
    os.chdir(base)
    try:
        rc = fsync.sync(spec["src"], spec["dst"], delete=spec.get("delete", False),
                        excludes=spec.get("excludes", ()), link_dest=spec.get("link_dest"),
                        force=spec.get("force", False), out=out.append)
    finally:
        os.chdir(cwd)
    return rc, "".join(out)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_sync(tmp_path, name):
    spec = SCENARIOS[name]
    base = tmp_path / "py"
    d = _prepare(base, spec)
    rc, out = _run_py(base, spec)
    assert (rc, out) == (0, "")
    tree = _tree(d, base / "src")
    names = [t[0] for t in tree]
    if name == "directory":
        assert "src/a.c" in names
    if name == "excludes":
        assert ".git" not in names and "gen" not in names and "sub/deep/x.h" not in names
        assert "doc" in names and "doc/.svn" not in names
    if name == "link-dest":
        assert all(t[5] for t in tree if t[1] == "f")
    if name == "delete":
        assert "keep/k" in names and "z.o" in names and "stale" not in names and "old" not in names
    if name == "type-change":
        assert ("lnk", "l", "a.c") in tree and ("dlnk", "l", "sub") in tree
    if HAS_RSYNC:
        rbase = tmp_path / "rsync"
        rd = _prepare(rbase, spec)
        args = _rsync_args(spec.get("delete"), spec.get("excludes", ()), spec.get("link_dest"), spec.get("force"))
        subprocess.run([*args, str(spec["src"]), str(spec["dst"])], cwd=rbase, check=True)
        assert tree == _tree(rd, rbase / "src")


def test_quick_check_and_update(tmp_path):
    s = _source(tmp_path)
    d = tmp_path / "d"
    assert fsync.sync(f"{s}/.", f"{d}/") == 0
    ino = os.lstat(d / "a.c").st_ino
    os.link(d / "a.c", tmp_path / "other")
    #  nothing changed: the file kept
    assert fsync.sync(f"{s}/.", f"{d}/") == 0
    assert os.lstat(d / "a.c").st_ino == ino
    #  changed: replaced (the hard link of the old file not changed)
    _write(s / "a.c", "new\n", mtime=1_700_000_000)
    assert fsync.sync(f"{s}/.", f"{d}/") == 0
    assert (d / "a.c").read_text() == "new\n" and (tmp_path / "other").read_text() == "a\n"


def test_link_dest_fallback(tmp_path, monkeypatch):
    s = _source(tmp_path)

    def nolink(*a, **k):
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(os, "link", nolink)
    assert fsync.sync(f"{s}/.", f"{tmp_path}/d/", link_dest="../src") == 0
    assert (tmp_path / "d/a.c").read_text() == "a\n"
    assert os.lstat(tmp_path / "d/a.c").st_ino != os.lstat(s / "a.c").st_ino


def test_non_empty_directory_without_force(tmp_path):
    s = _source(tmp_path)
    _write(tmp_path / "d" / "a.c" / "inside", "i\n")
    out = []
    assert fsync.sync(f"{s}/.", f"{tmp_path}/d/", out=out.append) == fsync.PARTIAL
    assert out[0].startswith('rsync: [receiver] delete "') and out[-1].startswith("rsync error:")
    assert fsync.sync(f"{s}/.", f"{tmp_path}/d/", force=True) == 0
    assert (tmp_path / "d/a.c").read_text() == "a\n"


def test_missing_source(tmp_path):
    out = []
    assert fsync.sync(f"{tmp_path}/none/.", f"{tmp_path}/d/", out=out.append) == fsync.PARTIAL
    assert "change_dir" in out[0]


def test_command(tmp_path):
    s = _source(tmp_path)
    cmd = fsync.command(f"{s}/.", f"{tmp_path}/d/.", force=True, excludes=[".git"])
    assert subprocess.run(cmd, env={"PATH": os.environ["PATH"]}).returncode == 0
    assert (tmp_path / "d/bin/run").is_file() and not (tmp_path / "d/.git").exists()
