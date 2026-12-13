"""scbi.archives: tar and zip archives in Python."""

import os
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile

import pytest

from scbi import archives


def _readlink(path) -> str:
    """The target of a link with / separators (Windows: \\)."""
    target = os.readlink(path)
    if sys.platform != "win32":
        return target
    #  an absolute target is read back as \\?\D:\x
    return target.removeprefix("\\\\?\\").replace("\\", "/")


def _src(root):
    """rep/ with sources, VCS files, an executable, links."""
    rep = root / "rep"
    (rep / "sub").mkdir(parents=True)
    (rep / "a.c").write_text("int a;\n")
    (rep / "sub" / "run.sh").write_text("#!/bin/sh\n")
    os.chmod(rep / "sub" / "run.sh", 0o755)
    (rep / ".git").mkdir()
    (rep / ".git" / "HEAD").write_text("ref\n")
    (rep / ".gitignore").write_text("*.o\n")
    (rep / "sub" / ".svn").mkdir()
    (rep / "sub" / "__pycache__").mkdir()
    (rep / "sub" / "x.pyc").write_text("")
    os.symlink("a.c", rep / "link.c")
    return rep


COMPRESSIONS = [None, "gz", "bz2", "xz"] + (["zst"] if archives.zstd_python() else [])


@pytest.mark.parametrize("comp", COMPRESSIONS)
def test_tar_round_trip(tmp_path, comp):
    rep = _src(tmp_path)
    out = str(tmp_path / f"r.tar{'.' + comp if comp else ''}")
    assert archives.create_tar(out, [(str(rep), "rep")], comp, 9, exclude_vcs=True) == (0, "")
    assert archives.tar_compression(out) == (comp or "")
    dest = tmp_path / "x"
    dest.mkdir()
    assert archives.extract_tar(out, str(dest)) == (0, "")
    names = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*"))
    assert names == ["rep", "rep/a.c", "rep/link.c", "rep/sub", "rep/sub/__pycache__", "rep/sub/run.sh",
                     "rep/sub/x.pyc"]
    assert _readlink(dest / "rep/link.c") == "a.c"
    #  no permission bits on Windows
    assert sys.platform == "win32" or os.stat(dest / "rep/sub/run.sh").st_mode & 0o111


def test_tar_dereference_exclude(tmp_path):
    rep = _src(tmp_path)
    os.symlink("nothere", rep / "broken")
    out = str(tmp_path / "r.tar")
    status, msgs = archives.create_tar(out, [(str(rep), "rep")], dereference=True, exclude_vcs=True,
                                       exclude=("__pycache__", "*.pyc"))
    assert status == 2 and msgs == f"tar: {os.path.join(rep, 'broken')}: Cannot stat: No such file or directory\n"
    with tarfile.open(out) as tf:
        members = {m.name: m for m in tf.getmembers()}
    assert sorted(members) == ["rep", "rep/a.c", "rep/link.c", "rep/sub", "rep/sub/run.sh"]
    assert members["rep/link.c"].isreg()


def test_tar_arcname_dot(tmp_path):
    """tar cf x.tar --directory=install ."""
    (tmp_path / "install" / "bin").mkdir(parents=True)
    (tmp_path / "install" / "bin" / "t").write_text("t")
    out = str(tmp_path / "b.tar.bz2")
    assert archives.create_tar(out, [(str(tmp_path / "install"), ".")], "bz2", 9) == (0, "")
    with tarfile.open(out) as tf:
        assert tf.getnames() == [".", "./bin", "./bin/t"]


@pytest.mark.skipif(shutil.which("tar") is None, reason="no tar")
def test_tar_as_gnu_tar(tmp_path):
    _src(tmp_path)
    cwd = os.getcwd()
    os.chdir(tmp_path)
    try:
        archives.create_tar("py.tar", [("rep", "rep")], dereference=True, exclude_vcs=True)
        subprocess.run(["tar", "--exclude-vcs", "--dereference", "--create", "--file", "gnu.tar", "rep"], check=True)
    finally:
        os.chdir(cwd)

    def tree(name):
        """The tree extracted by GNU tar (a file read twice, -h, may be
        stored as a hard link by either)."""
        dest = tmp_path / f"x-{name}"
        dest.mkdir()
        #  Windows: D:/x is not a remote archive (host:file)
        subprocess.run(["tar", "xf", str(tmp_path / name), *(["--force-local"] if sys.platform == "win32" else [])],
                       cwd=dest, check=True)
        return sorted((p.relative_to(dest).as_posix(), stat.S_IMODE(os.lstat(p).st_mode),
                       p.read_bytes() if p.is_file() else b"") for p in dest.rglob("*"))

    py = tree("py.tar")
    assert py == tree("gnu.tar") and len(py) == 7


def test_extract_tar_corrupted(tmp_path):
    out = tmp_path / "bad.tar.gz"
    out.write_bytes(b"\x1f\x8b\x08\x00garbage" * 10)
    res = archives.extract_tar(str(out), str(tmp_path))
    assert res is not None
    status, msgs = res
    assert status == 2 and msgs.startswith(f"tar: {out}: ")


def test_extract_tar_unsupported(tmp_path):
    out = tmp_path / "x.tar.lz"
    out.write_bytes(b"LZIP\x01" + b"\x00" * 600)
    assert archives.tar_compression(str(out)) is None
    assert archives.extract_tar(str(out), str(tmp_path)) is None


def test_zip_round_trip(tmp_path):
    rep = _src(tmp_path)
    shutil.rmtree(rep / ".git")
    cwd = os.getcwd()
    os.chdir(tmp_path)
    try:
        assert archives.create_zip("r.zip", "rep") == (0, "")
    finally:
        os.chdir(cwd)
    with zipfile.ZipFile(tmp_path / "r.zip") as zf:
        names = sorted(zf.namelist())
    assert "rep/" in names and "rep/sub/" in names and "rep/link.c" in names
    dest = tmp_path / "x"
    dest.mkdir()
    assert archives.extract_zip(str(tmp_path / "r.zip"), str(dest)) == (0, "")
    assert (dest / "rep/link.c").read_text() == "int a;\n"
    #  no permission bits on Windows
    assert sys.platform == "win32" or os.stat(dest / "rep/sub/run.sh").st_mode & 0o111


@pytest.mark.skipif(sys.platform == "win32", reason="the permissions recorded by zip (Windows: none)")
@pytest.mark.skipif(shutil.which("zip") is None, reason="no zip")
def test_zip_as_zip(tmp_path):
    rep = _src(tmp_path)
    shutil.rmtree(rep / ".git")
    cwd = os.getcwd()
    os.chdir(tmp_path)
    try:
        archives.create_zip("py.zip", "rep")
        subprocess.run(["zip", "-qr", "real.zip", "rep"], check=True)
    finally:
        os.chdir(cwd)

    def members(name):
        with zipfile.ZipFile(tmp_path / name) as zf:
            return sorted((i.filename, i.file_size, (i.external_attr >> 16) & 0o777) for i in zf.infolist())

    assert members("py.zip") == members("real.zip")


def test_extract_zip_links_modes_names(tmp_path):
    out = tmp_path / "x.zip"
    with zipfile.ZipFile(out, "w") as zf:
        info = zipfile.ZipInfo("top/lnk", (2020, 1, 2, 3, 4, 6))
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "target")
        info = zipfile.ZipInfo("top/bin/run", (2020, 1, 2, 3, 4, 6))
        info.external_attr = (stat.S_IFREG | 0o750) << 16
        zf.writestr(info, "#!")
        zf.writestr("../../evil", "x")
    dest = tmp_path / "d"
    dest.mkdir()
    assert archives.extract_zip(str(out), str(dest)) == (0, "")
    assert _readlink(dest / "top/lnk") == "target"
    #  no permission bits on Windows
    assert sys.platform == "win32" or stat.S_IMODE(os.stat(dest / "top/bin/run").st_mode) == 0o750
    assert (dest / "evil").read_text() == "x" and not (tmp_path / "evil").exists()


@pytest.mark.skipif(shutil.which("unzip") is None, reason="no unzip")
def test_extract_zip_as_unzip(tmp_path):
    rep = _src(tmp_path)
    shutil.rmtree(rep / ".git")
    os.unlink(rep / "link.c")
    cwd = os.getcwd()
    os.chdir(tmp_path)
    try:
        subprocess.run(["zip", "-qry", "r.zip", "rep"], check=True)
    finally:
        os.chdir(cwd)
    py, real = tmp_path / "py", tmp_path / "real"
    py.mkdir()
    real.mkdir()
    archives.extract_zip(str(tmp_path / "r.zip"), str(py))
    subprocess.run(["unzip", "-q", str(tmp_path / "r.zip")], cwd=real, check=True)

    def tree(root):
        return sorted((p.relative_to(root).as_posix(), stat.S_IMODE(os.lstat(p).st_mode), int(os.lstat(p).st_mtime))
                      for p in root.rglob("*") if not p.is_dir())

    assert tree(py) == tree(real)
