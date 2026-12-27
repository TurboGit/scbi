"""The home directory in the texts displayed (scbi.textio)."""

import pytest

from scbi.textio import home_text


@pytest.mark.parametrize("text, expected", [
    ("/home/me/.local/bin/scbi show", "~/.local/bin/scbi show"),
    ("see /home/me.", "see ~."),
    ("file:///home/me/store (/home/me/x)", "file://~/store (~/x)"),
    ("/home/me2/x /home/me-too/x /home/me.old/x", "/home/me2/x /home/me-too/x /home/me.old/x"),
    ("/mnt/home/me/x", "/mnt/home/me/x"),
])
def test_home_text(text, expected):
    assert home_text(text, "/home/me") == expected
    assert home_text(text, "/home/me/") == expected


@pytest.mark.parametrize("home", ["", None, "/"])
def test_no_home(home):
    assert home_text("/usr/bin/scbi", home) == "/usr/bin/scbi"


@pytest.mark.parametrize("home", ["D:\\a\\me", "D:/a/me", "d:\\a\\me\\"])
@pytest.mark.parametrize("text, expected", [
    ("D:/a/me/scbi show", "~/scbi show"),
    ("D:\\a\\me\\scbi show", "~\\scbi show"),
    ("D:/a/me2/x D:/a D:/b/me", "D:/a/me2/x D:/a D:/b/me"),
])
def test_windows_home(home, text, expected):
    #  $HOME with \\ and the paths with / (MSYS2)
    assert home_text(text, home) == expected


def test_windows_root():
    assert home_text("C:/x", "C:\\") == "C:/x"
