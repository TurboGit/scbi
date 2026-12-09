"""OS packages helpers (scbi/ospkg.py)."""

from scbi import ospkg
from scbi.ospkg import clean_version_string


def test_clean_version_string():
    assert clean_version_string("1:2.3.4-5+deb12u1") == "2.3.4"
    assert clean_version_string("3.2.7-1+repack1-2") == "3.2.7-1"
    assert clean_version_string("6.3+dfsg-1") == "6.3"
    assert clean_version_string("1.2~rc1-3") == "1.2"
    assert clean_version_string("4") == "4"


class _Proc:
    def __init__(self, rc, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = rc, stdout, stderr


NO_CACHE = "Error: Cache-only enabled but no cache for 'epel'\n"


def _fresh(monkeypatch, run):
    monkeypatch.setattr(ospkg.subprocess, "run", run)
    monkeypatch.setattr(ospkg, "_DNF_CACHE_ONLY", [True])
    monkeypatch.setattr(ospkg, "_DNF_AVAILABLE", [])
    monkeypatch.setattr(ospkg, "_DNF_LIST", {})


def test_check_rpm_lists_once(monkeypatch):
    #  the packages of the repositories listed once from the cache
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return _Proc(0, "meson\n\ncmake\nlibavif-devel\n")

    _fresh(monkeypatch, run)
    assert ospkg.check_rpm({}, "meson", "") == ospkg.PKG_NOT_INSTALLED
    assert ospkg.check_rpm({}, "libavif-devel", "") == ospkg.PKG_NOT_INSTALLED
    assert ospkg.check_rpm({}, "nothing", "") == ospkg.PKG_NOT_FOUND
    assert ospkg.check_rpm({"meson": "0.63.3"}, "meson", "0.60") == ospkg.VERSION_OK
    assert calls == [["dnf", "-C", "repoquery", "--qf", "%{name}\n"]]


def test_check_rpm_without_dnf_cache(monkeypatch):
    #  no cache of the metadata: dnf without -C
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return _Proc(1, "", NO_CACHE) if "-C" in argv else _Proc(0, "meson\n")

    _fresh(monkeypatch, run)
    assert ospkg.check_rpm({}, "meson", "") == ospkg.PKG_NOT_INSTALLED
    assert ospkg.check_rpm({}, "nothing", "") == ospkg.PKG_NOT_FOUND
    assert calls == [["dnf", "-C", "repoquery", "--qf", "%{name}\n"],
                     ["dnf", "repoquery", "--qf", "%{name}\n"]]


def test_check_rpm_listing_fails(monkeypatch):
    #  no listing: dnf list per package, each answer kept
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        if "repoquery" in argv:
            return _Proc(1, "", "Error: no such command\n")
        return _Proc(0 if argv[-1] == "meson" else 1)

    _fresh(monkeypatch, run)
    assert ospkg.check_rpm({}, "meson", "") == ospkg.PKG_NOT_INSTALLED
    assert ospkg.check_rpm({}, "meson", "") == ospkg.PKG_NOT_INSTALLED
    assert ospkg.check_rpm({}, "nothing", "") == ospkg.PKG_NOT_FOUND
    assert calls == [["dnf", "-C", "repoquery", "--qf", "%{name}\n"],
                     ["dnf", "-C", "list", "meson"], ["dnf", "-C", "list", "nothing"]]
