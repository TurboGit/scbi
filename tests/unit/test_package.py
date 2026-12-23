"""scbi package (scbi/tools/package.py): the entry of the OS packages
table drafted from Repology (recorded answers, no network)."""

import io
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from scbi import ostable
from scbi.tools import package

ROOT = Path(__file__).resolve().parents[2]
RECORDED = ROOT / "tests" / "fixtures" / "repology"
TABLE, _ = ostable.load([ROOT / "scripts.d" / ostable.FILE])


def test_role_and_normalized():
    assert package.role("libboost-all-dev") == "dev"
    assert package.role("zlib-devel") == "dev"
    assert package.role("python3-numpy") == "python"
    assert package.role("bison") == "other"
    assert package.normalized("zlib1g-dev") == "zlib"
    assert package.normalized("libboost1.83-all-dev") == "boost-all"
    assert package.normalized("libarchive13t64") == "archive"
    assert package.normalized("mingw-w64-ucrt-x86_64-zlib") == "zlib"
    assert package.normalized("libuuid-devel") == "uuid"


def test_choose():
    entries = [
        {"repo": "fedora_45", "binnames": ["boost", "boost-devel", "boost-static", "boost-doc"]},
        {"repo": "epel_9", "binnames": ["boost1.78", "boost1.78-devel"]},
        {"repo": "ubuntu_24_04", "binnames": ["libboost1.74-all-dev", "libboost1.83-all-dev"]},
        {"repo": "msys2_ucrt64", "binname": "mingw-w64-ucrt-x86_64-boost"},
        {"repo": "msys2_ucrt64", "binname": "mingw-w64-ucrt-x86_64-boost-libs"},
    ]
    name = "libboost-all-dev"
    assert package.choose(name, ["fedora_45"], entries, "rpm") == package.Choice("boost-devel")
    #  the first repository first, the unversioned package first
    assert package.choose(name, ["rocky_9", "epel_9"], entries, "rpm") == package.Choice("boost1.78-devel")
    #  the highest version first, the others given
    assert package.choose(name, ["ubuntu_24_04"], entries, "dpkg") == package.Choice(
        "libboost1.83-all-dev", ["libboost1.74-all-dev"])
    assert package.choose(name, ["msys2_ucrt64"], entries, "pacman") == package.Choice(
        "mingw-w64-ucrt-x86_64-boost")
    assert package.choose(name, ["debian_13"], entries, "dpkg") == package.Choice()


def test_repositories():
    deb = TABLE.distributions["deb"]
    assert package.repositories(deb, "12.4") == ["debian_12"]
    #  Debian sid (no version): repology-version
    assert package.repositories(deb, "") == ["debian_13"]
    assert package.repositories(TABLE.distributions["ubt"], "") == ["ubuntu_24_04"]
    assert package.repositories(TABLE.distributions["rky"], "9.4") == ["rocky_9", "epel_9"]


def draft(name, project="", alias=""):
    return package.draft(TABLE, name, "deb", "13", package.Repology("", str(RECORDED)), project, alias)


def test_draft_matches_the_table():
    text = draft("libgmic-dev", alias="os@-gmic-dev")
    assert text == """\
# Repology project gmic (check the packages before use)

packages:
  os@-gmic-dev:
    dpkg: libgmic-dev
    fed: gmic-devel
    mgw: mingw-w64-ucrt-x86_64-gmic

# not found: rhl cos rky
# os@-gmic-dev is in the table:
#   dpkg: libgmic-dev
#   fed: gmic-devel
#   mgw: mingw-w64-ucrt-x86_64-gmic
"""
    #  the entry is valid
    data = ostable.load_data(text)
    assert [i for i in ostable.check_data(data, text, "", TABLE) if i.error] == []


def test_draft_not_found_is_no_package():
    data = ostable.load_data(draft("zlib1g-dev"))
    #  not in CentOS Stream 10 nor Fedora (zlib-ng): no rpm value for them
    assert data["packages"]["os@-zlib1g-dev"] == {
        "dpkg": "zlib1g-dev", "rpm": "zlib-devel", "cos": "", "fed": "",
        "mgw": "mingw-w64-ucrt-x86_64-zlib"}


def test_draft_project_and_alternatives():
    text = draft("libboost-all-dev", project="boost", alias="os@-boost-dev")
    assert "    rpm: boost-devel  # or: boost1.78-devel\n" in text
    assert "    ubt: libboost1.83-all-dev  # or: libboost1.74-all-dev\n" in text
    #  a project of Debian only
    text = draft("libboost-all-dev")
    assert "  os@-boost-all-dev:\n    dpkg: libboost-all-dev\n" in text
    assert "# not found: rhl cos rky fed mgw" in text


def entry(text):
    (value,) = ostable.load_data(text)["packages"].values()
    return value


def test_draft_python_projects():
    #  Debian and Ubuntu in a project, the others in python:jinja2
    text = draft("python3-jinja2")
    assert "# Repology projects jinja2-misnamed, python:jinja2 (" in text
    assert entry(text) == {"dpkg": "python3-jinja2", "rpm": "python3-jinja2"}
    assert entry(draft("python3-jinja2", project="python:jinja2")) == entry(text)
    #  from a distribution of the other family
    text = package.draft(TABLE, "python3-jinja2", "rky", "9", package.Repology("", str(RECORDED)))
    assert entry(text) == {"dpkg": "python3-jinja2", "rpm": "python3-jinja2"}


def test_draft_python_other_names():
    assert entry(draft("python3-attr")) == {
        "dpkg": "python3-attr", "rpm": "python3-attrs", "mgw": "mingw-w64-ucrt-x86_64-python-attrs"}
    #  no package in RHEL 9 and Rocky Linux 9
    assert entry(draft("python3-sklearn")) == {
        "dpkg": "python3-sklearn", "cos": "python3-scikit-learn", "fed": "python3-scikit-learn",
        "mgw": "mingw-w64-ucrt-x86_64-python-scikit-learn"}
    text = package.draft(TABLE, "python3-scikit-learn", "fed", "45", package.Repology("", str(RECORDED)))
    assert entry(text)["dpkg"] == "python3-sklearn"


def test_draft_previous_version():
    text = draft("python3-future")
    assert "# python3-future: not in debian_13, found in debian_12\n" in text
    assert entry(text) == {"dpkg": "python3-future", "mgw": "mingw-w64-ucrt-x86_64-python-future"}


def test_draft_empty_values_are_said_not_found():
    assert "    cos: ''  # not found\n" in draft("zlib1g-dev")


def test_lookup_repositories():
    assert package.lookup_repositories(TABLE, "deb", "") == ["debian_13", "debian_12", "debian_11", "ubuntu_24_04"]
    assert package.lookup_repositories(TABLE, "mgw", "") == ["msys2_ucrt64"]


def test_too_many_requests(monkeypatch):
    answers, sleeps = [], []

    def urlopen(req, timeout):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        r = io.BytesIO(a)
        r.geturl = lambda: req.full_url
        return r

    def refused(after=""):
        headers = Message()
        if after:
            headers["Retry-After"] = after
        return urllib.error.HTTPError("u", 429, "Too Many Requests", headers, None)

    monkeypatch.setattr(package.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(package.time, "sleep", sleeps.append)
    monkeypatch.setattr(package.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(package, "_last_request", 0.0)

    #  the delay of the answer, else ours; a second between two requests
    answers[:] = [refused("7"), refused(), b"[]"]
    assert package.Repology("1").packages("x") == []
    assert sleeps == [7, 1.0, 15, 1.0]
    answers[:] = [refused()] * 4
    with pytest.raises(package.PackageError, match="too many requests"):
        package.Repology("1").packages("x")


def test_draft_errors():
    with pytest.raises(package.PackageError, match="not found in debian_13"):
        draft("no-such-package")
    with pytest.raises(package.PackageError, match="project nothing not found"):
        draft("zlib1g-dev", project="nothing")
    with pytest.raises(package.PackageError, match="distribution none not in"):
        package.draft(TABLE, "x", "none", "", package.Repology("", str(RECORDED)))
