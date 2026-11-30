"""The url of a submodule set without git submodule set-url (git < 2.25)."""

import shutil
import subprocess

import pytest

from scbi.sources.vcs.git import set_gitmodules_url

GITMODULES = """\
[submodule "ext/lib"]
	path = ext/lib
	url = https://old.example.org/lib.git
[submodule "named"]
	path = third/party
	url = https://old.example.org/party.git
	branch = main
[submodule "other"]
	path = other
	url = https://old.example.org/other.git
"""

CONFIG = """\
[core]
	repositoryformatversion = 0
[remote "origin"]
	url = https://example.org/main.git
[submodule "ext/lib"]
	active = true
	url = https://old.example.org/lib.git
[submodule "named"]
	active = true
	url = https://old.example.org/party.git
[submodule "other"]
	url = https://old.example.org/other.git
"""


def _setup(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".gitmodules").write_text(GITMODULES)
    (tmp_path / ".git" / "config").write_text(CONFIG)


def test_by_path_and_name(tmp_path):
    _setup(tmp_path)
    set_gitmodules_url(str(tmp_path), "ext/lib", "https://new.example.org/lib.git")
    #  by path: its name (named) found in .gitmodules
    set_gitmodules_url(str(tmp_path), "third/party", "/local/party")
    expected_mods = GITMODULES.replace("https://old.example.org/lib.git", "https://new.example.org/lib.git") \
        .replace("https://old.example.org/party.git", "/local/party")
    expected_conf = CONFIG.replace("https://old.example.org/lib.git", "https://new.example.org/lib.git") \
        .replace("https://old.example.org/party.git", "/local/party")
    #  the other submodules, the remote and the rest of the files kept
    assert (tmp_path / ".gitmodules").read_text() == expected_mods
    assert (tmp_path / ".git" / "config").read_text() == expected_conf


def test_unknown_or_missing(tmp_path):
    _setup(tmp_path)
    set_gitmodules_url(str(tmp_path), "nothere", "x")
    assert (tmp_path / ".gitmodules").read_text() == GITMODULES
    assert (tmp_path / ".git" / "config").read_text() == CONFIG
    set_gitmodules_url(str(tmp_path / "none"), "ext/lib", "x")


@pytest.mark.skipif(shutil.which("git") is None, reason="no git")
def test_read_by_git(tmp_path):
    _setup(tmp_path)
    set_gitmodules_url(str(tmp_path), "third/party", "/local/party")

    def get(*args):
        return subprocess.run(["git", "config", *args], cwd=tmp_path, capture_output=True, text=True).stdout.strip()

    assert get("-f", ".gitmodules", "submodule.named.url") == "/local/party"
    assert get("-f", ".git/config", "submodule.named.url") == "/local/party"
    assert get("-f", ".git/config", "remote.origin.url") == "https://example.org/main.git"
