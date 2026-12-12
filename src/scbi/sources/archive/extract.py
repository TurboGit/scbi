"""Extraction of an archive (the second part of get-archive): unpack it
in a temporary directory, then move the sources to archive-src (the
single top directory, or the given sub-directory, or everything)."""

from __future__ import annotations

import os
import sys

from scbi import archives
from scbi.bashcompat import words
from scbi.winexec import which

#  the formats Python does not read: (substring of the archive name, tool
#  checked, command)
UNPACKERS = [
    (".7z", "7z", lambda path: ["7z", "x", path]),
]
MISSING = {"7z": "missing 7z tool to decompress this archive",
           "unzstd": "missing zst tool to decompress this archive"}


def _tool(name: str, env: dict[str, str]) -> bool:
    return which(name, env.get("PATH")) is not None


def unpack(io, tmp: str, path: str, tarsrc: str, env: dict[str, str], elog) -> int | None:
    """Unpack the archive in ``tmp`` (output to the log); None when a tool
    is missing (error reported). The zip and tar archives are extracted in
    Python (scbi.archives), the tools are used for the formats it does not
    read (7z, lzip, zstd before Python 3.14...)."""
    if ".zip" in tarsrc:
        return io.report(archives.extract_zip(path, tmp))
    if not any(marker in tarsrc for marker, _, _ in UNPACKERS):
        res = archives.extract_tar(path, tmp)
        if res is not None:
            return io.report(res)
    if "tar.zst" in tarsrc and not _tool("unzstd", env):
        elog(*MISSING["unzstd"].split())
        return None
    for marker, tool, command in UNPACKERS:
        if marker in tarsrc:
            if not _tool(tool, env):
                elog(*MISSING[tool].split())
                return None
            return io.run(command(path), tmp)
    #  Windows: D:/x is not a remote archive (host:file) for GNU tar
    return io.run(["tar", "xf", path, *(["--force-local"] if sys.platform == "win32" else [])], tmp)


def move_sources(io, tmp: str, dest: str, tardir: str, tarsrc: str, elog) -> bool:
    entries = words("\n".join(sorted(e for e in os.listdir(tmp) if not e.startswith("."))))
    if len(entries) == 1 and os.path.isdir(os.path.join(tmp, entries[0])):
        top = entries[0]
        if tardir:
            if os.path.isdir(os.path.join(tmp, top, tardir)):
                io.mv([f"{top}/{tardir}"], "../archive-src", tmp)
            else:
                elog("no", "directory", *words(tardir), "in", "archive", *words(tarsrc))
                return False
        else:
            io.mv([top], "../archive-src", tmp)
    elif tardir:
        if os.path.isdir(os.path.join(tmp, tardir)):
            io.mv([tardir], "../archive-src", tmp)
        else:
            elog("no", "directory", *words(tardir), "in", "archive", *words(tarsrc))
            return False
    else:
        #  no top directory: everything, hidden files included
        os.makedirs(dest, exist_ok=True)
        #  mv * .* ../archive-src (a pattern without match stays as is)
        names = os.listdir(tmp)
        visible = sorted(e for e in names if not e.startswith(".")) or ["*"]
        hidden = sorted(e for e in names if e.startswith(".")) or [".*"]
        io.mv([*visible, *hidden], "../archive-src", tmp)
    return True
