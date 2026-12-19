"""The status bar of a parallel build: every module running is shown."""

import io

from scbi.parallel import STEP_CODES, STEP_LETTERS, fit_status, step_codes

ITEMS = [("c-gnatcoll-bindings", "build (waiting)"), ("c-langkit-support", "config"),
         ("c-libadalang-tools", "build")]


def test_no_limit():
    #  a symbol per step, … waiting for a build slot, the common prefix
    #  c- dropped
    assert fit_status("[1/9] ", ITEMS[:2], 0) == \
        "[1/9] gnatcoll-bindings:⧗…  langkit-support:☰"


def test_spinner():
    #  a running step followed by the frame of the spinner, a waiting one
    #  by … whatever the frame; the width does not change
    one = fit_status("[1/9] ", ITEMS, 0, 1, "abcd")
    assert one == "[1/9] gnatcoll-bindings:⧗…  langkit-support:☰b  libadalang-tools:⧗b"
    two = fit_status("[1/9] ", ITEMS, 0, 6, "abcd")
    assert two == "[1/9] gnatcoll-bindings:⧗…  langkit-support:☰c  libadalang-tools:⧗c"
    assert len(one) == len(two)


def test_all_steps():
    steps = ("starting", "setup", "config", "build", "install", "tests", "wrapup")
    items = [(f"c-m{i}", s) for i, s in enumerate(steps)]
    assert fit_status("", items, 0, 0, "a") == "m0:▶a  m1:⤓a  m2:☰a  m3:⧗a  m4:⇩a  m5:※a  m6:■a"
    #  one column each
    assert all(len(c) == 1 for c in STEP_CODES.values())


def test_letters():
    #  the letters, . when … cannot be written
    text = fit_status("[1/9] ", ITEMS, 0, 1, "|/-\\", STEP_LETTERS, ".")
    assert text == "[1/9] gnatcoll-bindings:B.  langkit-support:C/  libadalang-tools:B/"
    assert fit_status("", [("c-foo", "starting"), ("c-bar", "wrapup")], 0, codes=STEP_LETTERS) == \
        "foo:s   bar:W"


def test_step_codes():
    def stream(encoding):
        return io.TextIOWrapper(io.BytesIO(), encoding=encoding)

    assert step_codes(stream("utf-8")) == (STEP_CODES, "…")
    #  a Windows console: … but not the symbols
    assert step_codes(stream("cp1252")) == (STEP_LETTERS, "…")
    assert step_codes(stream("ascii")) == (STEP_LETTERS, ".")
    assert step_codes(None) == (STEP_LETTERS, ".")


def test_unknown_step():
    assert fit_status("[1/9] ", [("c-foo", "vcs"), ("c-bar", "tests")], 0, 0, "ab") == \
        "[1/9] foo:vcsa  bar:※a"


def test_names_shortened_all_shown():
    text = fit_status("[1/9] ", ITEMS, 40, 0)
    assert len(text) <= 40, text
    #  each module and its step shown
    assert text.count("  ") == 2
    for name, step in (("gnatco", "⧗…"), ("langki", "☰⣾"), ("libada", "⧗⣾")):
        assert name in text and f":{step}" in text, text


def test_names_shortened_ascii():
    text = fit_status("[1/9] ", ITEMS, 40, 0, "|/-\\", STEP_LETTERS, ".")
    assert "…" not in text and len(text) <= 40, text
