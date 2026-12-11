"""scbi.patch: patch -p1 in Python, checked against GNU patch."""

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from scbi import patch

HAS_PATCH = shutil.which("patch") is not None
LINES = "".join(f"line {i}\n" for i in range(1, 21))

#  name -> (files before {path: content | (content, mode)}, patch)
CASES = {
    "plain": ({"f.txt": LINES}, """\
--- a/f.txt
+++ b/f.txt
@@ -4,7 +4,7 @@
 line 4
 line 5
 line 6
-line 7
+LINE 7
 line 8
 line 9
 line 10
"""),
    "files-hunks": ({"f.txt": LINES, "d/g.txt": LINES}, """\
diff --git a/f.txt b/f.txt
index 1111111..2222222 100644
--- a/f.txt
+++ b/f.txt
@@ -1,4 +1,4 @@
-line 1
+LINE 1
 line 2
 line 3
 line 4
@@ -15,6 +15,7 @@
 line 15
 line 16
 line 17
+inserted
 line 18
 line 19
 line 20
diff --git a/d/g.txt b/d/g.txt
--- a/d/g.txt
+++ b/d/g.txt
@@ -10,3 +10,2 @@
 line 10
-line 11
 line 12
"""),
    "offset": ({"f.txt": "x\ny\nz\n" + LINES}, """\
--- a/f.txt
+++ b/f.txt
@@ -4,3 +4,3 @@
 line 4
-line 5
+LINE 5
 line 6
@@ -10,3 +10,3 @@
 line 10
-line 11
+LINE 11
 line 12
"""),
    "offset-back": ({"f.txt": LINES.replace("line 1\nline 2\nline 3\n", "")}, """\
--- a/f.txt
+++ b/f.txt
@@ -10,3 +10,3 @@
 line 10
-line 11
+LINE 11
 line 12
"""),
    "fuzz1": ({"f.txt": LINES.replace("line 4\n", "line four\n")}, """\
--- a/f.txt
+++ b/f.txt
@@ -4,7 +4,7 @@
 line 4
 line 5
 line 6
-line 7
+LINE 7
 line 8
 line 9
 line 10
"""),
    "fuzz2": ({"f.txt": LINES.replace("line 4\n", "four\n").replace("line 5\n", "five\n")
               .replace("line 10\n", "ten\n")}, """\
--- a/f.txt
+++ b/f.txt
@@ -4,7 +4,7 @@
 line 4
 line 5
 line 6
-line 7
+LINE 7
 line 8
 line 9
 line 10
"""),
    "failed": ({"f.txt": LINES}, """\
--- a/f.txt	2024-01-01 10:00:00.000000000 +0100
+++ b/f.txt	2024-01-01 10:00:01.000000000 +0100
@@ -2,3 +2,3 @@
 line 2
-line 3
+LINE 3
 line 4
@@ -12,3 +12,3 @@
 line 12
-not there
+X
 line 14
"""),
    "new-files": ({}, """\
--- /dev/null
+++ b/new.txt
@@ -0,0 +1,2 @@
+one
+two
diff --git a/sub/dir/run.sh b/sub/dir/run.sh
new file mode 100755
index 0000000..1111111
--- /dev/null
+++ b/sub/dir/run.sh
@@ -0,0 +1 @@
+#!/bin/sh
"""),
    "deleted-files": ({"gone.txt": "a\nb\n", "d/also.txt": "x\n"}, """\
diff --git a/gone.txt b/gone.txt
deleted file mode 100644
index 1111111..0000000
--- a/gone.txt
+++ /dev/null
@@ -1,2 +0,0 @@
-a
-b
--- a/d/also.txt
+++ /dev/null
@@ -1 +0,0 @@
-x
"""),
    "rename": ({"old.txt": LINES, "keep.txt": "k\n"}, """\
diff --git a/old.txt b/dir/new.txt
similarity index 90%
rename from old.txt
rename to dir/new.txt
index 1111111..2222222 100644
--- a/old.txt
+++ b/dir/new.txt
@@ -1,3 +1,3 @@
-line 1
+LINE 1
 line 2
 line 3
diff --git a/keep.txt b/kept.txt
similarity index 100%
rename from keep.txt
rename to kept.txt
"""),
    "mode": ({"s.sh": ("echo\n", 0o644)}, """\
diff --git a/s.sh b/s.sh
old mode 100644
new mode 100755
"""),
    "no-newline": ({"a.txt": "a\nb", "b.txt": "a\nb\n"}, """\
--- a/a.txt
+++ b/a.txt
@@ -1,2 +1,2 @@
 a
-b
\\ No newline at end of file
+b
--- a/b.txt
+++ b/b.txt
@@ -1,2 +1,2 @@
 a
-b
+B
\\ No newline at end of file
"""),
    "crlf": ({"w.txt": "one\r\ntwo\r\nthree\r\n"}, """\
--- a/w.txt
+++ b/w.txt
@@ -1,3 +1,3 @@
 one\r
-two\r
+TWO\r
 three\r
"""),
    "context-diff": ({"wisi.adb": LINES}, """\
*** a/wisi.adb.orig	2024-11-21 08:13:10.426816629 +0100
--- b/wisi.adb	2024-11-21 08:13:28.474917361 +0100
***************
*** 5,11 ****
  line 5
  line 6
  line 7
! line 8
  line 9
  line 10
  line 11
--- 5,12 ----
  line 5
  line 6
  line 7
! LINE 8
! more
  line 9
  line 10
  line 11
***************
*** 15,17 ****
  line 15
- line 16
  line 17
--- 16,17 ----
***************
*** 19,20 ****
--- 19,21 ----
  line 19
+ added
  line 20
"""),
    "mail": ({"f.txt": LINES}, """\
From 8ea05a3d3dbaa3c12dd761ef6c40882e5bbf7c80 Mon Sep 17 00:00:00 2001
From: Some One <some@example.org>
Date: Fri, 1 Nov 2019 17:26:15 +0100
Subject: [PATCH] Fix things.

---
 f.txt | 2 +-
 1 file changed, 1 insertion(+), 1 deletion(-)

diff --git a/f.txt b/f.txt
index 1111111..2222222 100644
--- a/f.txt
+++ b/f.txt
@@ -1,3 +1,3 @@
 line 1
-line 2
+LINE 2
 line 3
--
2.24.0
"""),
    "start-of-file": ({"f.txt": "extra\n" + LINES}, """\
--- a/f.txt
+++ b/f.txt
@@ -1,4 +1,4 @@
-line 1
+LINE 1
 line 2
 line 3
 line 4
"""),
    "end-of-file": ({"f.txt": LINES + "extra\n"}, """\
--- a/f.txt
+++ b/f.txt
@@ -17,4 +17,4 @@
 line 17
 line 18
 line 19
-line 20
+LINE 20
"""),
    "unified-0": ({"f.txt": LINES}, """\
--- a/f.txt
+++ b/f.txt
@@ -3 +3 @@
-line 3
+LINE 3
@@ -10,0 +11,2 @@
+after 10
+again
@@ -15,2 +16,0 @@
-line 15
-line 16
"""),
    #  a git diff of a file missing (in a missing directory): skipped, as
    #  GNU patch, no reject file
    "git-missing-file": ({"f.txt": LINES}, """\
diff --git a/gone/g.txt b/gone/g.txt
index 1111111..2222222 100644
--- a/gone/g.txt
+++ b/gone/g.txt
@@ -4,3 +4,3 @@
 line 4
-line 5
+LINE 5
 line 6
"""),
    "missing-file": ({}, """\
--- a/nothere.txt
+++ b/nothere.txt
@@ -1,3 +1,3 @@
 a
-b
+B
 c
"""),
    "truncated": ({"f.txt": LINES}, """\
--- a/f.txt
+++ b/f.txt
@@ -1,3 +1,3 @@
 line 1
-line 2
+LINE 2
"""),
    "malformed": ({"f.txt": LINES}, """\
--- a/f.txt
+++ b/f.txt
@@ -1,3 +1,3 @@
 line 1
*bad
+LINE 2
 line 3
"""),
    "malformed-short": ({"f.txt": LINES}, """\
--- a/f.txt
+++ b/f.txt
@@ -1,3 +1,3 @@
 line 1
-line 2
"""),
    "garbage": ({"f.txt": LINES}, "just some text\nno diff here\n"),
    "already-applied": ({"f.txt": LINES.replace("line 7\n", "LINE 7\n")}, """\
--- a/f.txt
+++ b/f.txt
@@ -6,3 +6,3 @@
 line 6
-line 7
+LINE 7
 line 8
"""),
    "index-line": ({"src/f.c": LINES}, """\
Index: src/f.c
===================================================================
--- src/f.c.orig
+++ src/f.c
@@ -2,3 +2,3 @@
 line 2
-line 3
+LINE 3
 line 4
"""),
    "garbage-between": ({"f.txt": LINES, "g.txt": LINES}, """\
some words
--- a/f.txt
+++ b/f.txt
@@ -2,3 +2,3 @@
 line 2
-line 3
+LINE 3
 line 4
more words here
--- a/g.txt
+++ b/g.txt
@@ -2,3 +2,3 @@
 line 2
-line 3
+LINE 3
 line 4
"""),
    "best-name": ({"a/f.txt": LINES, "f.txt": LINES}, """\
--- x/a/f.txt
+++ y/f.txt
@@ -2,3 +2,3 @@
 line 2
-line 3
+LINE 3
 line 4
"""),
}


def _setup(root: Path, files: dict) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        mode = 0o644
        if isinstance(content, tuple):
            content, mode = content
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content.encode())
        os.chmod(p, mode)


def _tree(root: Path) -> list:
    out = []
    for p in sorted(root.rglob("*")):
        if p.name.startswith(".") or p.name == "the.patch":
            continue
        rel = p.relative_to(root).as_posix()
        if p.is_dir():
            out.append((rel, "d"))
        else:
            out.append((rel, stat.S_IMODE(p.stat().st_mode), p.read_bytes()))
    return out


def _gnu(root: Path, data: bytes) -> int:
    (root / "the.patch").write_bytes(data)
    with open(root / "the.patch", "rb") as f:
        #  no terminal: no question asked (batch)
        return subprocess.run(["patch", "-p1"], stdin=f, cwd=root, capture_output=True,
                              start_new_session=True).returncode


@pytest.mark.parametrize("name", sorted(CASES))
def test_as_gnu_patch(tmp_path, name):
    if name == "crlf" and sys.platform == "win32":
        pytest.skip("patch of MSYS2 removes the CR of the files")
    files, text = CASES[name]
    data = text.encode()
    py = tmp_path / "py"
    _setup(py, files)
    status, _, err = patch.apply(data, str(py))
    if name in ("malformed", "malformed-short", "garbage"):
        assert status == 2 and err.startswith("patch: **** ")
    if not HAS_PATCH:
        raise pytest.skip.Exception("no patch")
    gnu = tmp_path / "gnu"
    _setup(gnu, files)
    gstatus = _gnu(gnu, data)
    assert (status, _tree(py)) == (gstatus, _tree(gnu))


def test_messages(tmp_path):
    _setup(tmp_path, {"f.txt": LINES})
    status, out, err = patch.apply(CASES["failed"][1].encode(), str(tmp_path))
    assert status == 1 and err == ""
    assert out == ("patching file f.txt\nHunk #2 FAILED at 12.\n"
                   "1 out of 2 hunks FAILED -- saving rejects to file f.txt.rej\n")
    assert (tmp_path / "f.txt.rej").read_text().startswith(
        "--- f.txt\t2024-01-01 10:00:00.000000000 +0100\n+++ f.txt\t2024-01-01 10:00:01.000000000 +0100\n@@ -12,3")


def test_hard_link_kept(tmp_path):
    _setup(tmp_path, {"f.txt": LINES})
    os.link(tmp_path / "f.txt", tmp_path / "other")
    assert patch.apply(CASES["plain"][1].encode(), str(tmp_path))[0] == 0
    assert "LINE 7" in (tmp_path / "f.txt").read_text() and "LINE 7" not in (tmp_path / "other").read_text()


def _old_side(fp) -> bytes:
    """A file the hunks of ``fp`` apply to: their old lines at their place,
    filler lines between."""
    lines = []
    for h in fp.hunks:
        start = max(h.old_start - 1, 0)
        while len(lines) < start:
            lines.append(f"filler {len(lines)}\n".encode())
        lines[start:start + len(h.old)] = h.old
    return b"".join(lines)


PATCHES = sorted(Path(__file__).resolve().parents[2].joinpath("scripts.d", "patches").glob("*"))


@pytest.mark.parametrize("path", PATCHES, ids=[p.name for p in PATCHES])
def test_plugin_patches(tmp_path, path):
    """The patches of the plug-ins on their old side: as GNU patch."""
    data = path.read_bytes()
    files = patch.parse(data)
    assert files
    roots = [tmp_path / "py", tmp_path / "gnu"]
    for root in roots:
        for fp in files:
            name = patch._strip(fp.git_old if fp.git and not fp.header else fp.old_name, 1)
            if name is None:
                continue
            p = root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(_old_side(fp))
    status, out, err = patch.apply(data, str(roots[0]))
    assert status == 0, out + err
    if HAS_PATCH:
        assert _gnu(roots[1], data) == 0
        assert _tree(roots[0]) == _tree(roots[1])
