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
    def __init__(self, rc, stderr=""):
        self.returncode, self.stderr = rc, stderr


def test_check_rpm_without_dnf_cache(monkeypatch):
    #  dnf -C with no cache of the metadata: dnf without -C, then for the
    #  next packages too
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        if "-C" in argv:
            return _Proc(1, "Error: Cache-only enabled but no cache for 'epel'\n")
        return _Proc(0 if argv[-1] == "meson" else 1, "Error: No matching Packages to list\n")

    monkeypatch.setattr(ospkg.subprocess, "run", run)
    monkeypatch.setattr(ospkg, "_DNF_CACHE_ONLY", [True])
    assert ospkg.check_rpm({}, "meson", "") == ospkg.PKG_NOT_INSTALLED
    assert ospkg.check_rpm({}, "nothing", "") == ospkg.PKG_NOT_FOUND
    assert calls == [["dnf", "-C", "list", "meson"], ["dnf", "list", "meson"], ["dnf", "list", "nothing"]]


def test_check_rpm_with_dnf_cache(monkeypatch):
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return _Proc(0 if argv[-1] == "meson" else 1, "Error: No matching Packages to list\n")

    monkeypatch.setattr(ospkg.subprocess, "run", run)
    monkeypatch.setattr(ospkg, "_DNF_CACHE_ONLY", [True])
    assert ospkg.check_rpm({}, "meson", "") == ospkg.PKG_NOT_INSTALLED
    assert ospkg.check_rpm({}, "nothing", "") == ospkg.PKG_NOT_FOUND
    assert ospkg.check_rpm({"meson": "0.63.3"}, "meson", "0.60") == ospkg.VERSION_OK
    assert calls == [["dnf", "-C", "list", "meson"], ["dnf", "-C", "list", "nothing"]]
