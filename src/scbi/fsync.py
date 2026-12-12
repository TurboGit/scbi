"""Directories synchronized in Python as ``rsync -a`` did locally (the
global installation, the source trees hard-linked to the sources), without
the tool (Windows).

``sync(SRC, DST)`` follows rsync: the contents of SRC with a trailing
``/`` (or ``/.``), else the directory itself in DST; the quick check (same
size and modification time: kept); the files updated through a temporary
file renamed (the hard links of the old file broken, no "text file busy");
--link-dest (an identical file hard-linked instead of copied), --exclude,
--delete (the excluded files kept), --force.

``python -m scbi.fsync [--delete] [--force] [--exclude=P]... [--link-dest=D]
SRC DST`` is the command (run with sudo for a global installation).
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import shutil
import stat
import sys

from scbi.errors import strerror

_O_BINARY = getattr(os, "O_BINARY", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_FD_CHMOD = os.chmod in os.supports_fd
_FD_UTIME = os.utime in os.supports_fd


#  the (source, destination) devices copy_file_range does not support
_NO_CFR: set = set()


def _copy_fd(sfd: int, dfd: int, size: int, devs=None) -> None:
    """Copies the file ``sfd`` to ``dfd``: in the kernel
    (copy_file_range, sendfile) when possible, else read/write. ``devs``:
    the devices of both files (copy_file_range not tried again for them
    after a failure)."""
    if size and hasattr(os, "copy_file_range") and devs not in _NO_CFR:
        try:
            while os.copy_file_range(sfd, dfd, 1 << 30):
                pass
            return
        except OSError:
            #  not supported by the file systems: from the start
            _NO_CFR.add(devs)
            os.lseek(sfd, 0, os.SEEK_SET)
            os.lseek(dfd, 0, os.SEEK_SET)
            os.ftruncate(dfd, 0)
    if size and hasattr(os, "sendfile") and sys.platform.startswith("linux"):
        try:
            while os.sendfile(dfd, sfd, None, 1 << 30):
                pass
            return
        except OSError:
            os.lseek(sfd, 0, os.SEEK_SET)
            os.lseek(dfd, 0, os.SEEK_SET)
            os.ftruncate(dfd, 0)
    while True:
        buf = os.read(sfd, 1 << 20)
        if not buf:
            return
        view = memoryview(buf)
        while view:
            view = view[os.write(dfd, view):]

#  rsync: "some files/attrs were not transferred"
PARTIAL = 23


class _Pattern:
    """An --exclude pattern of rsync: matched against the last component
    of the name without a /, against the end of the name (from the root of
    the transfer with a leading /) with one; a trailing / for the
    directories only; * and ? not matching a /, ** anything."""

    def __init__(self, pattern: str):
        self.dir_only = pattern.endswith("/") and pattern != "/"
        p = pattern.rstrip("/") if self.dir_only else pattern
        self.anchored = p.startswith("/")
        p = p.lstrip("/") if self.anchored else p
        self.full = self.anchored or "/" in p or "**" in p
        rx = _translate(p)
        if self.anchored:
            self.rx = re.compile(f"{rx}\\Z", re.DOTALL)
        elif self.full:
            self.rx = re.compile(f"(?:.*/)?{rx}\\Z", re.DOTALL)
        else:
            self.rx = re.compile(f"{rx}\\Z", re.DOTALL)

    def match(self, name: str, isdir: bool) -> bool:
        if self.dir_only and not isdir:
            return False
        subject = name if self.full else name.rsplit("/", 1)[-1]
        return self.rx.match(subject) is not None


def _translate(p: str) -> str:
    out, i = [], 0
    while i < len(p):
        c = p[i]
        if c == "*":
            if p[i:i + 2] == "**":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = p.find("]", i + 2 if p[i + 1:i + 2] in ("!", "^") else i + 1)
            if j < 0:
                out.append(re.escape(c))
            else:
                body = p[i + 1:j]
                if body[:1] in ("!", "^"):
                    body = "^" + body[1:]
                out.append(f"[{body}]")
                i = j
        elif c == "\\" and i + 1 < len(p):
            i += 1
            out.append(re.escape(p[i]))
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


class _Sync:
    def __init__(self, delete: bool, excludes, link_dest: str | None, force: bool, out):
        self.delete, self.force = delete, force
        self.patterns = [_Pattern(p) for p in excludes]
        self.link_dest = link_dest
        self.out = out
        self.status = 0
        self.root = os.geteuid() == 0 if hasattr(os, "geteuid") else False
        #  the groups a file can be given (not as super-user)
        self.groups = set(os.getgroups()) | {os.getegid()} if hasattr(os, "getgroups") else set()

    # ------------------------------------------------------------ helpers

    def error(self, what: str, path: str, e: OSError) -> None:
        self.out(f'rsync: [receiver] {what} "{path}" failed: {strerror(e)} ({e.errno})\n')
        self.status = PARTIAL

    def excluded(self, name: str, isdir: bool) -> bool:
        return any(p.match(name, isdir) for p in self.patterns)

    def remove(self, path: str, st: os.stat_result) -> bool:
        """Removes the destination entry ``path`` replaced by another type
        (a non-empty directory only with --force or --delete)."""
        try:
            if stat.S_ISDIR(st.st_mode):
                if self.force or self.delete:
                    shutil.rmtree(path)
                else:
                    os.rmdir(path)
            else:
                os.unlink(path)
        except OSError as e:
            self.error("delete", path, e)
            return False
        return True

    def attrs(self, path: str, sst: os.stat_result, dst: os.stat_result | None, link: bool = False) -> None:
        """The permissions, group (owner as root) and times of the source
        (-pgot), the ones already right not set again."""
        try:
            if not link and (dst is None or stat.S_IMODE(dst.st_mode) != stat.S_IMODE(sst.st_mode)):
                os.chmod(path, stat.S_IMODE(sst.st_mode))
            if hasattr(os, "chown") and (
                    (self.root and (dst is None or dst.st_uid != sst.st_uid or dst.st_gid != sst.st_gid))
                    or ((dst is None or dst.st_gid != sst.st_gid) and sst.st_gid in self.groups)):
                try:
                    os.chown(path, sst.st_uid if self.root else -1, sst.st_gid, follow_symlinks=not link)
                except OSError:
                    #  not a member of the group: kept (as rsync)
                    pass
            if dst is None or dst.st_mtime_ns != sst.st_mtime_ns:
                if link and os.utime not in os.supports_follow_symlinks:
                    return
                os.utime(path, ns=(sst.st_atime_ns, sst.st_mtime_ns), follow_symlinks=not link)
        except OSError as e:
            self.error("set attributes of", path, e)

    @staticmethod
    def _lstat(path: str) -> os.stat_result | None:
        try:
            return os.lstat(path)
        except OSError:
            return None

    def tmp(self, path: str) -> str:
        """A temporary name next to ``path`` (.<name>.XXXXXX, as rsync),
        not existing."""
        d, name = os.path.split(path)
        while True:
            t = os.path.join(d, f".{name}.{secrets.token_hex(3)}")
            if not os.path.lexists(t):
                return t

    # --------------------------------------------------------------- tree

    def entry(self, spath: str, dpath: str, name: str, sst: os.stat_result) -> None:
        """One entry: ``name`` its name from the root of the transfer."""
        try:
            dst = os.lstat(dpath)
        except FileNotFoundError:
            dst = None
        except OSError as e:
            self.error("stat", dpath, e)
            return
        mode = sst.st_mode
        if stat.S_ISDIR(mode):
            if dst is not None and not stat.S_ISDIR(dst.st_mode):
                if not self.remove(dpath, dst):
                    return
                dst = None
            if dst is None:
                try:
                    os.mkdir(dpath, 0o700)
                except OSError as e:
                    self.error("mkdir", dpath, e)
                    return
            self.directory(spath, dpath, name)
            #  its time changed by its entries: checked now
            self.attrs(dpath, sst, self._lstat(dpath))
            return
        if dst is not None and stat.S_ISDIR(dst.st_mode):
            if not self.remove(dpath, dst):
                return
            dst = None
        if stat.S_ISLNK(mode):
            self.symlink(spath, dpath, sst, dst)
        elif stat.S_ISREG(mode):
            self.file(spath, dpath, name, sst, dst)
        #  devices, fifos, sockets: not copied (not as super-user)

    def _copy_link(self, spath: str, target: str, dpath: str, dst) -> bool:
        """Windows, no privilege for a symbolic link: a copy of what the
        link ``spath`` points to (a dangling link is not copied)."""
        real = os.path.realpath(os.path.join(os.path.dirname(spath), target))
        try:
            if dst is not None:
                os.unlink(dpath)
            if os.path.isdir(real):
                shutil.copytree(real, dpath, symlinks=False)
            elif os.path.isfile(real):
                shutil.copy2(real, dpath)
            else:
                return False
        except OSError:
            return False
        return True

    def symlink(self, spath: str, dpath: str, sst, dst) -> None:
        try:
            target = os.readlink(spath)
        except OSError as e:
            self.error("readlink", spath, e)
            return
        if dst is not None and stat.S_ISLNK(dst.st_mode):
            try:
                if os.readlink(dpath) == target:
                    self.attrs(dpath, sst, dst, link=True)
                    return
            except OSError:
                pass
        try:
            if dst is None:
                os.symlink(target, dpath)
            else:
                t = self.tmp(dpath)
                os.symlink(target, t)
                os.replace(t, dpath)
        except OSError as e:
            if sys.platform == "win32" and self._copy_link(spath, target, dpath, dst):
                return
            self.error("symlink", dpath, e)
            return
        self.attrs(dpath, sst, self._lstat(dpath), link=True)

    def file(self, spath: str, dpath: str, name: str, sst, dst) -> None:
        if (dst is not None and stat.S_ISREG(dst.st_mode) and dst.st_size == sst.st_size
                and dst.st_mtime_ns == sst.st_mtime_ns):
            #  quick check: up to date, only its attributes
            self.attrs(dpath, sst, dst)
            return
        if self.link_dest is not None:
            cand = os.path.join(self.link_dest_root, name)
            try:
                cst = os.lstat(cand)
            except OSError:
                cst = None
            if (cst is not None and stat.S_ISREG(cst.st_mode) and cst.st_size == sst.st_size
                    and cst.st_mtime_ns == sst.st_mtime_ns
                    and stat.S_IMODE(cst.st_mode) == stat.S_IMODE(sst.st_mode)
                    and (not self.root or cst.st_uid == sst.st_uid)):
                try:
                    t = self.tmp(dpath)
                    os.link(cand, t)
                    os.replace(t, dpath)
                    return
                except OSError:
                    #  another file system...: copied
                    pass
        #  a new file written in place, an existing one replaced
        target = dpath if dst is None else self.tmp(dpath)
        try:
            self.copy(spath, target, sst)
        except OSError as e:
            self.error("copy", spath, e)
            with contextlib.suppress(OSError):
                os.unlink(target)
            return
        if target != dpath:
            try:
                os.replace(target, dpath)
            except OSError as e:
                self.error("rename", dpath, e)
                with contextlib.suppress(OSError):
                    os.unlink(target)

    def copy(self, spath: str, target: str, sst: os.stat_result) -> None:
        """The contents of ``spath`` in the new file ``target`` (copied by
        the kernel when it can), its attributes set."""
        sfd = os.open(spath, os.O_RDONLY | _O_BINARY | _O_CLOEXEC)
        try:
            dfd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY | _O_CLOEXEC, 0o600)
            try:
                dst = os.fstat(dfd)
                _copy_fd(sfd, dfd, sst.st_size, (sst.st_dev, dst.st_dev))
                os.chmod(dfd if _FD_CHMOD else target, stat.S_IMODE(sst.st_mode))
                if hasattr(os, "fchown") and (self.root or (dst.st_gid != sst.st_gid and sst.st_gid in self.groups)):
                    with contextlib.suppress(OSError):
                        os.fchown(dfd, sst.st_uid if self.root else -1, sst.st_gid)
                os.utime(dfd if _FD_UTIME else target, ns=(sst.st_atime_ns, sst.st_mtime_ns))
            finally:
                os.close(dfd)
        finally:
            os.close(sfd)

    def directory(self, sdir: str, ddir: str, name: str) -> None:
        """The contents of the directory ``sdir`` into ``ddir``."""
        prefix = f"{name}/" if name else ""
        try:
            with os.scandir(sdir) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as e:
            self.error("opendir", sdir, e)
            return
        keep: set[str] = set()
        todo = []
        for e in entries:
            try:
                sst = e.stat(follow_symlinks=False)
            except OSError as ex:
                self.error("stat", e.path, ex)
                continue
            rel = prefix + e.name
            if self.excluded(rel, stat.S_ISDIR(sst.st_mode)):
                continue
            keep.add(e.name)
            todo.append((e, rel, sst))
        if self.delete:
            try:
                with os.scandir(ddir) as it:
                    existing = list(it)
            except OSError:
                existing = []
            for d in existing:
                if d.name in keep:
                    continue
                try:
                    isdir = d.is_dir(follow_symlinks=False)
                except OSError:
                    isdir = False
                if self.excluded(prefix + d.name, isdir):
                    #  excluded: protected from the deletion
                    continue
                try:
                    shutil.rmtree(d.path) if isdir else os.unlink(d.path)
                except OSError as ex:
                    self.error("delete", d.path, ex)
        for e, rel, sst in todo:
            self.entry(e.path, os.path.join(ddir, e.name), rel, sst)

    def run(self, src: str, dst: str) -> int:
        contents = src.endswith(("/", "/.")) or src in (".", "")
        name = "" if contents else os.path.basename(src.rstrip("/"))
        if self.link_dest is not None:
            self.link_dest_root = os.path.join(dst, self.link_dest)
        try:
            sst = os.lstat(src)
        except OSError as e:
            self.out(f'rsync: [sender] change_dir "{src}" failed: {strerror(e)} ({e.errno})\n')
            self.status = PARTIAL
            return self.end()
        try:
            os.makedirs(dst, exist_ok=True)
        except OSError as e:
            self.error("mkdir", dst, e)
            return self.end()
        if contents:
            self.directory(src, dst, "")
            self.attrs(dst, os.stat(src), self._lstat(dst))
        else:
            self.entry(src, os.path.join(dst, name), name, sst)
        return self.end()

    def end(self) -> int:
        if self.status:
            self.out("rsync error: some files/attrs were not transferred (see previous errors) (code 23)\n")
        return self.status


def sync(src: str, dst: str, *, delete: bool = False, excludes=(), link_dest: str | None = None,
         force: bool = False, out=None) -> int:
    """``rsync -a [--delete] [--force] [--exclude=P...] [--link-dest=D]
    SRC DST``: the status (0, 23 when some files were not transferred),
    the messages to ``out`` (a function, stderr by default)."""
    if out is None:
        def out(text: str) -> None:
            sys.stderr.write(text)
            sys.stderr.flush()
    return _Sync(delete, excludes, link_dest or None, force, out).run(src, dst)


def command(src: str, dst: str, *, delete: bool = False, excludes=(), link_dest: str | None = None,
            force: bool = False) -> list[str]:
    """The command running ``sync`` (with sudo for a global
    installation): this Python, this package (sudo resets the
    environment)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    args = [*(["--delete"] if delete else []), *(["--force"] if force else []),
            *[f"--exclude={p}" for p in excludes], *([f"--link-dest={link_dest}"] if link_dest else []),
            src, dst]
    code = f"import sys; sys.path.insert(0, {root!r}); from scbi.fsync import main; sys.exit(main(sys.argv[1:]))"
    return [sys.executable, "-I", "-c", code, *args]


def main(argv: list[str]) -> int:
    from scbi.getopt import error_text, getopt

    opts, errors = getopt(argv, "", "delete,force,exclude:,link-dest:", unquoted=False)
    if errors:
        sys.stderr.write(error_text(errors))
        return 1
    kw: dict = {"excludes": []}
    i = 0
    while opts[i] != "--":
        a = opts[i]
        if a == "--delete":
            kw["delete"] = True
        elif a == "--force":
            kw["force"] = True
        elif a == "--exclude":
            kw["excludes"].append(opts[i + 1])
            i += 1
        elif a == "--link-dest":
            kw["link_dest"] = opts[i + 1]
            i += 1
        i += 1
    rest = opts[i + 1:]
    if len(rest) != 2:
        sys.stderr.write("usage: python -m scbi.fsync [--delete] [--force] [--exclude=P]... "
                         "[--link-dest=D] SRC DST\n")
        return 1
    return sync(rest[0], rest[1], **kw)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
