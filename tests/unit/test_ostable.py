"""The OS packages table (scbi/ostable.py)."""

import re
from pathlib import Path

import pytest

from scbi import ostable

TEXT = """\
distributions:
  deb:
    family: dpkg
    id: [debian]
  ubt:
    family: dpkg
    id: [ubuntu]
  rhl:
    family: rpm
    id: [rhel]
  fed:
    family: rpm
    id: [fedora]
  mgw:
    family: pacman

packages:
  os@-boost-dev:
    dpkg: libboost-all-dev
    rpm: boost-devel
    rhl: boost
    deb~12: libboost1.81-all-dev
    deb~12.4: libboost1.81-all-dev libextra
  os@-gmic-dev:
    dpkg: libgmic-dev
    fed: gmic-devel
  os@-two:
    dpkg: [pa, pb]
    rpm: ''
"""


def table_of(text=TEXT):
    table = ostable.OsTable()
    data = ostable.load_data(text)
    assert ostable.check_data(data, text) == []
    table.merge(data)
    return table


def test_lookup_keys():
    assert ostable.lookup_keys("deb", "12.4.1", "dpkg") == ["deb~12.4", "deb~12", "deb", "dpkg"]
    assert ostable.lookup_keys("deb", "12", "dpkg") == ["deb~12", "deb", "dpkg"]
    assert ostable.lookup_keys("deb", "", "dpkg") == ["deb", "dpkg"]
    assert ostable.lookup_keys("test", "", "test") == ["test"]


def test_resolution():
    t = table_of()
    assert t.value("os@-boost-dev", "deb") == "libboost-all-dev"
    assert t.value("os@-boost-dev", "deb", "11") == "libboost-all-dev"
    assert t.value("os@-boost-dev", "deb", "12") == "libboost1.81-all-dev"
    assert t.value("os@-boost-dev", "deb", "12.4") == "libboost1.81-all-dev libextra"
    assert t.value("os@-boost-dev", "rhl") == "boost"
    assert t.value("os@-boost-dev", "fed") == "boost-devel"
    #  no value for the distribution nor its family: known, no package
    assert t.value("os@-boost-dev", "mgw") == ""
    assert t.value("os@-gmic-dev", "rhl") == ""
    assert t.value("os@-gmic-dev", "fed") == "gmic-devel"
    #  a list, an explicit empty value
    assert t.value("os@-two", "ubt") == "pa pb"
    assert t.value("os@-two", "fed") == ""
    #  not in the table
    assert t.value("os@-unknown", "deb") is None
    assert t.aliases("rhl") == {"os@-boost-dev": "boost", "os@-gmic-dev": "", "os@-two": ""}


def test_detect():
    t = table_of()
    assert t.detect("debian", []) == "deb"
    assert t.detect("rhel", []) == "rhl"
    assert t.detect("almalinux", ["rhel", "centos", "fedora"]) == "rhl"
    assert t.detect("linuxmint", ["ubuntu", "debian"]) == "ubt"
    assert t.detect("arch", []) == "none"
    assert t.detect("", []) == "none"
    assert t.families() == ["dpkg", "rpm", "pacman"]
    assert t.members("rpm") == ["rhl", "fed"]


def test_layers_merge():
    t = table_of()
    t.merge(ostable.load_data(
        "distributions:\n  alm:\n    family: rpm\n    id: [almalinux]\n"
        "packages:\n  os@-boost-dev:\n    rhl: boost-devel\n  os@-new:\n    alm: x\n"))
    assert t.detect("almalinux", ["rhel"]) == "alm"
    assert t.value("os@-boost-dev", "rhl") == "boost-devel"
    assert t.value("os@-boost-dev", "deb", "12") == "libboost1.81-all-dev"
    assert t.value("os@-boost-dev", "alm") == "boost-devel"
    assert t.value("os@-new", "alm") == "x"
    assert t.value("os@-new", "deb") == ""


@pytest.mark.parametrize("text, message", [
    ("other: 1\n", "unknown key 'other'"),
    ("distributions:\n  xyz:\n    id: [x]\n", "xyz: no family"),
    ("distributions:\n  xyz:\n    family: apk\n", "unknown family 'apk'"),
    ("distributions:\n  xyz:\n    family: dpkg\n    colour: red\n", "unknown field 'colour'"),
    ("distributions:\n  rpm:\n    family: rpm\n", "a family has this name"),
    ("packages:\n  boost:\n    dpkg: x\n", "os@-<name> expected"),
    ("packages:\n  os@-a:\n    zzz: x\n", "unknown family or distribution 'zzz'"),
    ("packages:\n  os@-a:\n    dpkg~12: x\n", "unknown family or distribution 'dpkg~12'"),
    ("packages:\n  os@-a: x\n", "a mapping of families / distributions"),
    ("packages:\n  os@-a:\n    dpkg:\n      k: v\n", "package names are expected"),
])
def test_check_errors(text, message):
    issues = ostable.check_data(ostable.load_data(text), text, "f.yaml", table_of())
    assert any(message in i.message and i.error for i in issues), issues
    assert all(i.where.startswith("f.yaml:") for i in issues)


def test_check_warning_same_as_family():
    text = "packages:\n  os@-a:\n    dpkg: x\n    deb: x\n"
    issues = ostable.check_data(ostable.load_data(text), text, "f", table_of())
    assert [(i.error, i.where) for i in issues] == [(False, "f:4")]


def test_load_skips_invalid_layers(tmp_path):
    good = tmp_path / "good.yaml"
    good.write_text(TEXT)
    bad = tmp_path / "bad.yaml"
    bad.write_text("packages:\n  os@-boost-dev:\n    nowhere: x\n")
    broken = tmp_path / "broken.yaml"
    broken.write_text("packages: [\n")
    table, issues = ostable.load([good, bad, broken])
    #  "file:line" (a Windows path has a drive letter: D:\...)
    assert [Path(re.sub(r":\d+$", "", i.where)).name for i in issues] == ["bad.yaml", "broken.yaml"]
    assert table.value("os@-boost-dev", "deb") == "libboost-all-dev"


def test_factor():
    t = table_of()
    values = {"deb": "libx-dev", "ubt": "libx-dev", "rhl": "x", "fed": "x-devel", "mgw": "mingw-x"}
    #  a tie: the value of the first member
    assert ostable.factor(values, t) == {
        "dpkg": "libx-dev", "rpm": "x", "fed": "x-devel", "mgw": "mingw-x"}
    values = {"deb": "a", "ubt": "b", "rhl": "", "fed": "", "mgw": ""}
    assert ostable.factor(values, t) == {"dpkg": "a", "ubt": "b"}
    #  a version key is kept as is
    assert ostable.factor({"deb": "a", "ubt": "a", "deb~12": "c"}, t) == {"dpkg": "a", "deb~12": "c"}


def test_format_canonical():
    text = """\
# header

packages:
  os@-b:
    fed: y  # end of line
    deb~12: c
    rpm: x
    deb: a
    dpkg: z
  # before a
  os@-a:
    dpkg: q
distributions:
  deb:
    id: [debian]
    family: dpkg
  fed:
    family: rpm
"""
    expected = """\
# header

distributions:
  deb:
    family: dpkg
    id:
      - debian
  fed:
    family: rpm

packages:
  # before a
  os@-a:
    dpkg: q
  os@-b:
    dpkg: z
    rpm: x
    deb: a
    deb~12: c
    fed: y  # end of line
"""
    result = ostable.format_text(text, "f")
    assert result == expected
    assert ostable.format_text(result, "f") == result


def test_is_table_file():
    assert ostable.is_table_file(Path("/x/.os-packages.yaml"))
    assert ostable.is_table_file(Path(".os-packages-extra.yaml"))
    assert ostable.is_table_file(Path(".scbi-os-packages.yaml"))
    assert not ostable.is_table_file(Path("c-foo.yaml"))
