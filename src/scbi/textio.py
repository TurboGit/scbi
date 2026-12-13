"""Text files written by the driver: UTF-8 and ``\\n`` line ends on every
OS (no ``\\r\\n`` on Windows: the files are read by the MSYS2 tools and
compared with the ones written on Linux)."""

from __future__ import annotations

import os


def write_text(path: str | os.PathLike, text: str, errors: str | None = None) -> int:
    """``Path(path).write_text(text)`` in UTF-8 with ``\\n`` line ends
    (``Path.write_text`` has no ``newline`` before Python 3.10)."""
    with open(path, "w", encoding="utf-8", errors=errors, newline="\n") as f:
        return f.write(text)
