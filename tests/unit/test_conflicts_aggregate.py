"""Aggregate conflicts: only the files installed with different contents."""

import os

from scbi.conflicts import Aggregate, same_file


def _install(tvdir, files, links=None):
    for rel, text in files.items():
        p = tvdir / "install" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    for rel, target in (links or {}).items():
        p = tvdir / "install" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, p)
    return str(tvdir)


def test_identical_files_are_not_conflicts(tmp_path):
    a = _install(tmp_path / "a", {"COPYING": "gpl\n", "lib/py/__init__.py": "", "bin/tool": "a\n"},
                 {"lib/same.so": "x.so", "lib/diff.so": "x.so"})
    b = _install(tmp_path / "b", {"COPYING": "gpl\n", "lib/py/__init__.py": "", "bin/tool": "b\n"},
                 {"lib/same.so": "x.so", "lib/diff.so": "y.so"})
    agg = Aggregate()
    agg.add("a", a)
    agg.add("b", b)
    assert {k: sorted(v) for k, v in agg.conflicts.items()} == {("b", "a"): ["bin/tool", "lib/diff.so"]}


def test_same_file(tmp_path):
    (tmp_path / "f").write_text("x")
    (tmp_path / "g").write_text("x")
    os.symlink("f", tmp_path / "l")
    assert same_file(str(tmp_path / "f"), str(tmp_path / "g"))
    #  a link and a file: different, a missing file too
    assert not same_file(str(tmp_path / "l"), str(tmp_path / "f"))
    assert not same_file(str(tmp_path / "f"), str(tmp_path / "missing"))
