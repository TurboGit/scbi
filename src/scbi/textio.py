"""Text files written by the driver: UTF-8 and ``\\n`` line ends on every
OS (no ``\\r\\n`` on Windows: the files are read by the MSYS2 tools and
compared with the ones written on Linux)."""

from __future__ import annotations

import os
import re


def home_text(text: str, home: str | None) -> str:
    """``text``, to be displayed, with the home directory in its paths
    written ``~`` (not a directory whose name only starts as it). A
    Windows one (``C:\\x``, as MSYS2 gives $HOME, or ``C:/x``) is found with
    both separators, whatever the case."""
    home = home or ""
    if re.match(r"[A-Za-z]:[\\/]", home):
        parts = re.split(r"[\\/]+", home.rstrip("\\/"))
        pattern, flags = r"[\\/]".join(re.escape(p) for p in parts), re.IGNORECASE
        if len(parts) == 1:
            #  the root of a drive
            return text
    else:
        home = home.rstrip("/")
        if not home or home not in text:
            return text
        pattern, flags = re.escape(home), 0
    return re.sub(rf"(?<![\w.-]){pattern}(?![\w-]|\.\w)", "~", text, flags=flags)


def write_text(path: str | os.PathLike, text: str, errors: str | None = None) -> int:
    """``Path(path).write_text(text)`` in UTF-8 with ``\\n`` line ends
    (``Path.write_text`` has no ``newline`` before Python 3.10)."""
    with open(path, "w", encoding="utf-8", errors=errors, newline="\n") as f:
        return f.write(text)
