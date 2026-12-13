"""Archives (tar, compressed or not, and zip) created and extracted in
Python (tarfile, zipfile, gzip, bz2, lzma, compression.zstd) as GNU tar,
zip and unzip did, without the tools (Windows).

zstd is in the standard library from Python 3.14 only: before, the zstd
tool is still used for it (``zstd_python``). The formats Python does not
read (lzip, compress, 7z) are left to the tools by the callers
(``extract`` returns None).
"""

from __future__ import annotations

import fnmatch
import os
import stat
import sys
import tarfile
import time
import zipfile
from typing import Callable

from scbi.errors import strerror

#  the files of the version control systems (GNU tar --exclude-vcs)
VCS_NAMES = frozenset({
    "CVS", ".cvsignore", "RCS", "SCCS", ".git", ".gitignore", ".gitattributes", ".gitmodules",
    ".arch-ids", "{arch}", "=RELEASE-ID", "=meta-update", "=update", ".bzr", ".bzrignore",
    ".bzrtags", ".hg", ".hgignore", ".hgtags", "_darcs", ".svn",
})

#  compression -> (tarfile mode suffix, keyword of the level)
_TAR_MODES = {None: ("", None), "gz": (":gz", "compresslevel"), "bz2": (":bz2", "compresslevel"),
              "xz": (":xz", "preset"), "zst": (":zst", None)}


def zstd_python() -> bool:
    """Whether Python reads and writes zstd (compression.zstd, 3.14)."""
    try:
        import compression.zstd  # noqa: F401
    except ImportError:
        return False
    return True


def _zstd_options(level: int) -> dict:
    from compression.zstd import CompressionParameter

    return {CompressionParameter.compression_level: level,
            CompressionParameter.nb_workers: os.cpu_count() or 1}


def _strerror(e: OSError) -> str:
    return strerror(e)


# ------------------------------------------------------------------ create

class _Adder:
    """Adds a tree to an archive as tar (or zip -r) does: depth first, the
    files excluded by name skipped with their contents, the symbolic links
    followed with ``dereference``; the errors reported as tar does (the
    entry skipped, the status 2)."""

    def __init__(self, prog: str, add, dereference: bool, exclude):
        self.prog, self.add, self.dereference, self.exclude = prog, add, dereference, exclude
        self.status, self.msgs = 0, []

    def tree(self, path: str, arcname: str, seen: frozenset = frozenset()) -> None:
        if self.exclude(os.path.basename(path.rstrip("/")) or path):
            return
        try:
            st = os.stat(path) if self.dereference else os.lstat(path)
        except OSError as e:
            self.msgs.append(f"{self.prog}: {path}: Cannot stat: {_strerror(e)}\n")
            self.status = 2
            return
        isdir = stat.S_ISDIR(st.st_mode)
        if isdir and (st.st_dev, st.st_ino) in seen:
            self.msgs.append(f"{self.prog}: {path}: File system loop detected\n")
            self.status = 2
            return
        try:
            self.add(path, arcname, st)
        except OSError as e:
            self.msgs.append(f"{self.prog}: {path}: Cannot open: {_strerror(e)}\n")
            self.status = 2
            return
        if isdir:
            try:
                names = sorted(os.listdir(path))
            except OSError as e:
                self.msgs.append(f"{self.prog}: {path}: Cannot open: {_strerror(e)}\n")
                self.status = 2
                return
            inner = seen | {(st.st_dev, st.st_ino)}
            for name in names:
                self.tree(os.path.join(path, name), f"{arcname.rstrip('/')}/{name}", inner)


def _excluder(vcs: bool, patterns) -> Callable[[str], bool]:
    def exclude(name: str) -> bool:
        return (vcs and name in VCS_NAMES) or any(fnmatch.fnmatchcase(name, p) for p in patterns)
    return exclude


def _tar_entries(tf: tarfile.TarFile, entries, dereference: bool, exclude) -> tuple[int, str]:
    def add(path: str, arcname: str, st) -> None:
        info = tf.gettarinfo(path, arcname)
        if info.isreg():
            with open(path, "rb") as f:
                tf.addfile(info, f)
        else:
            tf.addfile(info)

    adder = _Adder("tar", add, dereference, exclude)
    for path, arcname in entries:
        adder.tree(path, arcname)
    return adder.status, "".join(adder.msgs)


def create_tar(out: str, entries, compression: str | None = None, level: int | None = None,
               dereference: bool = False, exclude_vcs: bool = False, exclude=(),
               fileobj=None) -> tuple[int, str]:
    """``tar cf OUT`` of the trees ``entries`` ((path, name in the
    archive)...), compressed (gz, bz2, xz, zst) at ``level`` (the default
    of the compressor if None), the symbolic links followed with
    ``dereference`` (-h), the files of the version control systems skipped
    with ``exclude_vcs``, the files matching a pattern of ``exclude``
    skipped (--exclude). With ``fileobj`` the tar (not compressed) is
    written there (a stream). Returns (status, messages)."""
    excl = _excluder(exclude_vcs, exclude)
    if fileobj is not None:
        with tarfile.open(fileobj=fileobj, mode="w|", format=tarfile.GNU_FORMAT, dereference=dereference) as tf:
            return _tar_entries(tf, entries, dereference, excl)
    suffix, kw = _TAR_MODES[compression]
    kwargs: dict = {}
    if compression == "zst":
        kwargs["options"] = _zstd_options(3 if level is None else level)
    elif level is not None and kw:
        kwargs[kw] = level
    try:
        #  ty: the overloads of tarfile.open need a literal mode
        with tarfile.open(out, "w" + suffix, format=tarfile.GNU_FORMAT,  # ty: ignore[no-matching-overload]
                          dereference=dereference, **kwargs) as tf:
            return _tar_entries(tf, entries, dereference, excl)
    except (OSError, tarfile.TarError) as e:
        return 2, f"tar: {out}: Cannot write: {e}\n"


def create_zip(out: str, root: str) -> tuple[int, str]:
    """``zip -qr OUT ROOT``: the directories as entries, the symbolic
    links followed, deflated (level 6). Returns (status, messages)."""

    def add(path: str, arcname: str, st) -> None:
        if stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode):
            zf.write(path, arcname)

    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            adder = _Adder("zip warning", add, True, lambda name: False)
            adder.tree(root, root.rstrip("/"))
    except OSError as e:
        return 15, f"zip error: {out}: {_strerror(e)}\n"
    #  zip goes on (status 0) on a missing file
    return 0, "".join(adder.msgs)


# ----------------------------------------------------------------- extract

#  magic numbers -> tarfile compression (None: no Python support)
_MAGICS = ((b"\x1f\x8b", "gz"), (b"BZh", "bz2"), (b"\xfd7zXZ\x00", "xz"), (b"\x28\xb5\x2f\xfd", "zst"))


def tar_compression(path: str) -> str | None:
    """The compression of a tar archive: "" (none), gz, bz2, xz, zst, or
    None when it is not one Python reads (lzip, compress...)."""
    try:
        with open(path, "rb") as f:
            head = f.read(512)
    except OSError:
        return ""
    for magic, comp in _MAGICS:
        if head.startswith(magic):
            return comp if comp != "zst" or zstd_python() else None
    if head[257:262] == b"ustar" or len(head) == 0:
        return ""
    return None


def _extractall(tf: tarfile.TarFile, dest: str) -> None:
    if hasattr(tarfile, "tar_filter"):
        #  the members out of DEST refused, the leading / removed (as tar)
        tf.extractall(dest, filter="tar")
    else:
        tf.extractall(dest)


def extract_tar(path: str | None, dest: str, fileobj=None) -> tuple[int, str] | None:
    """``tar xf PATH`` in DEST (or the uncompressed tar stream ``fileobj``):
    (status, messages), or None when Python cannot read the compression
    (the tar tool is needed)."""
    try:
        if fileobj is not None:
            with tarfile.open(fileobj=fileobj, mode="r|") as tf:
                _extractall(tf, dest)
            return 0, ""
        assert path is not None
        comp = tar_compression(path)
        if comp is None:
            return None
        with tarfile.open(path, "r:" + comp) as tf:  # ty: ignore[no-matching-overload]
            _extractall(tf, dest)
    except Exception as e:  # noqa: BLE001 - also the zlib, lzma, zstd errors (corrupted data)
        return 2, f"tar: {path or '-'}: {e}\ntar: Error is not recoverable: exiting now\n"
    return 0, ""


def _safe_name(name: str) -> str:
    """The name of a zip member as unzip extracts it: no leading /, no ..
    component."""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".", "..")]
    return "/".join(parts)


def _zip_mtime(info: zipfile.ZipInfo) -> float:
    """The modification time of a zip member: the one of the extended
    timestamp field (UT, written by zip on Unix) as unzip, else the DOS
    time (2 s resolution, local time)."""
    extra, i = info.extra, 0
    while i + 4 <= len(extra):
        tag = int.from_bytes(extra[i:i + 2], "little")
        size = int.from_bytes(extra[i + 2:i + 4], "little")
        data = extra[i + 4:i + 4 + size]
        if tag == 0x5455 and len(data) >= 5 and data[0] & 1:
            return int.from_bytes(data[1:5], "little", signed=True)
        i += 4 + size
    return time.mktime(info.date_time + (0, 0, -1))


def extract_zip(path: str, dest: str) -> tuple[int, str]:
    """``unzip PATH`` in DEST: the permissions, the symbolic links and the
    modification times of the members restored. Returns (status,
    messages)."""
    try:
        with zipfile.ZipFile(path) as zf:
            dirs = []
            links: list[tuple[str, str]] = []
            for info in zf.infolist():
                name = _safe_name(info.filename)
                if not name:
                    continue
                target = os.path.join(dest, name)
                mode = info.external_attr >> 16
                mtime = _zip_mtime(info)
                if info.is_dir():
                    os.makedirs(target, exist_ok=True)
                    dirs.append((target, mode, mtime))
                    continue
                os.makedirs(os.path.dirname(target) or dest, exist_ok=True)
                if os.path.lexists(target) and not os.path.isdir(target):
                    os.unlink(target)
                if stat.S_ISLNK(mode):
                    link = zf.read(info).decode("utf-8", "surrogateescape")
                    if sys.platform == "win32":
                        #  made at the end: a junction or a copy of its
                        #  target, which must exist
                        links.append((link, target))
                    else:
                        os.symlink(link, target)
                    continue
                with zf.open(info) as src, open(target, "wb") as f:
                    while True:
                        chunk = src.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                if mode & 0o777:
                    os.chmod(target, mode & 0o777)
                os.utime(target, (mtime, mtime))
            if links:
                from scbi.hooks.sandbox import make_link

                for link, target in links:
                    make_link(link, target)
            for target, mode, mtime in reversed(dirs):
                if mode & 0o777:
                    os.chmod(target, mode & 0o777 | 0o700)
                os.utime(target, (mtime, mtime))
    except Exception as e:  # noqa: BLE001 - also the zlib errors (corrupted data)
        return 9, f"unzip: {path}: {e}\n"
    return 0, ""
