import sys

import pytest

from scbi.bashcompat import ShellSyntaxError, shell_words, sort_lines

WORDS = [
    'a b  c',
    '-DLIB="-L/usr/lib -lmpi_cxx -lmpi"',
    "'single quoted' x",
    'a\\ b "c\\"d" e',
    '"" x',
    'pre"mid dle"post',
    '--prefix=/opt/x --enable-y',
]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("$(get-build-type MAKE true) x", ["$(get-build-type MAKE true)", "x"]),
        ("$(last-modified-directory $PREFIX/lib/python*)/site-packages",
         ["$(last-modified-directory $PREFIX/lib/python*)/site-packages"]),
        ('"$PREFIX/a b" ${X}', ["$PREFIX/a b", "${X}"]),
    ],
)
def test_shell_words_keep_expansions(text, expected):
    assert shell_words(text) == expected


@pytest.mark.parametrize("text", ["'$X'", '"abc', "$(abc"])
def test_shell_words_errors(text):
    with pytest.raises(ShellSyntaxError):
        shell_words(text)


# ---------------------------------------------------------------- sort_lines

def test_sort_lines_c_locale():
    """Byte order: upper case first, then _ and lower case."""
    assert sort_lines(["b", "_x", "B", "a", "A"], {"LANG": "C"}) == ["A", "B", "_x", "a", "b"]
    assert sort_lines(["é", "f", "e"], {}) == ["e", "f", "é"]


def test_sort_lines_unique():
    assert sort_lines(["b", "a", "b", "a", "c"], {"LANG": "C"}, unique=True) == ["a", "b", "c"]
    assert sort_lines(["b", "a", "b"], {"LANG": "C"}) == ["a", "b", "b"]


@pytest.mark.skipif(sys.platform == "win32", reason="glibc locale names (Windows accepts others)")
def test_sort_lines_unknown_locale():
    assert sort_lines(["b", "B", "a"], {"LANG": "xx_NOPE.UTF-8"}) == ["B", "a", "b"]


def test_sort_lines_lc_all_first():
    """LC_ALL=C wins over LANG."""
    assert sort_lines(["b", "B"], {"LC_ALL": "C", "LANG": "en_US.UTF-8"}) == ["B", "b"]


def test_sort_lines_surrogates():
    """An undecodable byte (surrogateescape) sorts by bytes."""
    bad = b"a\xff".decode("utf-8", "surrogateescape")
    assert sort_lines([bad, "a"], {"LANG": "en_US.UTF-8"}) == ["a", bad]


SORT_LINES = ["b", "B", "a-b", "ab", "_x", "A", "é", "e", "f", "c-foo:1.2 (build)", "c-foo (test)",
              "cfoo", "C-Foo", "a b", "a", "10", "9", "a", "Z"]


@pytest.mark.skipif(sys.platform == "win32", reason="glibc collation (Windows: other collation)")
@pytest.mark.parametrize("unique", [False, True])
def test_sort_lines_as_sort(unique):
    """The order of sort (| uniq) in a UTF-8 locale."""
    import locale
    import shutil
    import subprocess

    name = "en_US.UTF-8"
    try:
        saved = locale.setlocale(locale.LC_COLLATE)
        locale.setlocale(locale.LC_COLLATE, name)
        locale.setlocale(locale.LC_COLLATE, saved)
    except locale.Error:
        raise pytest.skip.Exception(f"no locale {name}")
    if shutil.which("sort") is None or shutil.which("uniq") is None:
        raise pytest.skip.Exception("no sort or uniq")
    env = {"LANG": name, "PATH": "/usr/bin:/bin"}
    out = subprocess.run(["sort"], input="".join(f"{s}\n" for s in SORT_LINES), capture_output=True,
                         text=True, env=env).stdout
    if unique:
        out = subprocess.run(["uniq"], input=out, capture_output=True, text=True, env=env).stdout
    assert sort_lines(SORT_LINES, env, unique=unique) == out.splitlines()



def test_glob_in_slashes_on_windows(monkeypatch):
    """Windows: the matches with / separators, as bash of MSYS2 gives them
    (glob of a Windows Python joins with \\)."""
    from scbi import bashcompat

    monkeypatch.setattr(bashcompat._glob, "glob", lambda pattern: ["D:\\x\\d\\e"])
    monkeypatch.setattr(sys, "platform", "win32")
    assert bashcompat.glob_in("D:/x/d/*") == ["D:/x/d/e"]
    monkeypatch.setattr(sys, "platform", "linux")
    assert bashcompat.glob_in("D:/x/d/*") == ["D:\\x\\d\\e"]
