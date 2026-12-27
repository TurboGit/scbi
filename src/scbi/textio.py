"""Text files written by the driver: UTF-8 and ``\\n`` line ends on every
OS (no ``\\r\\n`` on Windows: the files are read by the MSYS2 tools and
compared with the ones written on Linux)."""

from __future__ import annotations

import os
import re


def home_text(text: str, home: str | None) -> str:
    """``text``, to be displayed, with the home directory in its paths
    written ``~`` (not a directory whose name only starts as it)."""
    home = (home or "").rstrip("/")
    if not home or home not in text:
        return text
    return re.sub(rf"(?<![\w.-]){re.escape(home)}(?![\w-]|\.\w)", "~", text)


def write_text(path: str | os.PathLike, text: str, errors: str | None = None) -> int:
    """``Path(path).write_text(text)`` in UTF-8 with ``\\n`` line ends
    (``Path.write_text`` has no ``newline`` before Python 3.10)."""
    with open(path, "w", encoding="utf-8", errors=errors, newline="\n") as f:
        return f.write(text)
