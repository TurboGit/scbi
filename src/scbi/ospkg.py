"""OS packages: port of the package queries of scripts.d/6_distpkg
(``check-<os>-pkg``, ``check-pkg``, ``check-pkg-status``,
``clean-version-string``) and of the auto variants of scripts.d/9_versions
(``check-auto-variant``, ``handle-plan-auto-variant``).

The installed packages (SCBI_PKGS) and the aliases (SCBI_ALIAS) are the
arrays of the driver variables. A distribution is supported when its
family (SCBI_OS_FAMILY, scbi.ostable) has an entry in CHECKERS.
"""

from __future__ import annotations

import os
import re
import subprocess

from scbi.bashcompat import words
from scbi.vercmp import check_versions, get_version_number
from scbi.walker import array, get_pkg_name, unknown_alias

VERSION_OK = 0
VERSION_NOK = 1
PKG_NOT_INSTALLED = 2
PKG_NOT_FOUND = 3
ERROR_HOOK_NOT_FOUND = 4
ERROR_PLUGIN_NOT_FOUND = 5
#  auto variant: the OS packages of the native variant all resolve to no
#  package on this distribution (nothing to use, the standard variant is
#  built)
NO_OS_PACKAGE = 6


def clean_version_string(version: str) -> str:
    """Port of ``clean-version-string``."""
    r = version.split(":", 1)[1] if ":" in version else version
    for pat in ("-", "+repack", "+dfsg", "~"):
        i = r.rfind(pat)
        if i >= 0:
            r = r[:i]
    return r


def _output(argv: list[str]) -> str:
    """Standard output of a command (LANG=C), errors ignored."""
    try:
        return subprocess.run(argv, capture_output=True, text=True, errors="replace",
                              env={**os.environ, "LANG": "C"}).stdout
    except OSError:
        return ""


def _installed(pkgs: dict[str, str], pck: str, version: str) -> int:
    """The installed version against the required one."""
    req = get_version_number((words(version) or [""])[0])
    return VERSION_OK if check_versions(pkgs[pck], ">=", req) else VERSION_NOK


def check_deb(pkgs: dict[str, str], pck: str, version: str) -> int:
    """Port of ``check-deb-pkg`` (and ``check-ubt-pkg``)."""
    if pkgs.get(pck):
        return _installed(pkgs, pck, version)
    cand = []
    for line in _output(["apt-cache", "policy", pck]).splitlines():
        if "Candidate" in line:
            cand += words(line)
    if len(cand) > 1 and cand[1]:
        pkgs[pck] = clean_version_string(cand[1])
        return PKG_NOT_INSTALLED
    return PKG_NOT_FOUND


def check_mingw(pkgs: dict[str, str], pck: str, version: str) -> int:
    """Port of ``check-mingw-pkg``."""
    if pkgs.get(pck):
        return _installed(pkgs, pck, version)
    cand = words(_output(["pacman", "--sync", "--search", pck]))
    if len(cand) > 1 and cand[1]:
        pkgs[pck] = clean_version_string(cand[1])
        return PKG_NOT_INSTALLED
    return PKG_NOT_FOUND


#  dnf -C (from the cache of the metadata, fast) is used until dnf reports
#  that there is no cache (a fresh system, after dnf clean all): then dnf
#  reads the metadata of the repositories (downloaded if needed)
_DNF_CACHE_ONLY = [True]
#  the names of the packages of the repositories, listed once (a run of
#  dnf costs about a second); [None] when the listing failed
_DNF_AVAILABLE: list = []
#  the answers of dnf list when the listing failed: package -> status
_DNF_LIST: dict[str, int] = {}


def _dnf(args: list[str]) -> tuple[int, str]:
    """``dnf [-C] ARGS``: its status and its standard output (run again
    without -C when dnf has no cache of the metadata)."""
    for cache_only in ([True, False] if _DNF_CACHE_ONLY[0] else [False]):
        try:
            proc = subprocess.run(["dnf", *(["-C"] if cache_only else []), *args],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  errors="replace", env={**os.environ, "LANG": "C", "LC_ALL": "C"})
        except OSError:
            return 127, ""
        if cache_only and proc.returncode != 0 and "no cache for" in proc.stderr:
            _DNF_CACHE_ONLY[0] = False
            continue
        return proc.returncode, proc.stdout
    return 1, ""


def _dnf_available() -> set[str] | None:
    """The names of the packages of the repositories, None if dnf cannot
    list them."""
    if not _DNF_AVAILABLE:
        #  %{name}: one name per line (dnf 4 ends each line, dnf 5 does not)
        rc, out = _dnf(["repoquery", "--qf", "%{name}\n"])
        names = {w for w in out.split() if re.match(r"^[A-Za-z0-9_.+-]+$", w)}
        _DNF_AVAILABLE.append(names if rc == 0 and names else None)
    return _DNF_AVAILABLE[0]


def check_rpm(pkgs: dict[str, str], pck: str, version: str) -> int:
    """Port of ``check-cos-pkg`` (the dnf distributions)."""
    if pkgs.get(pck):
        return _installed(pkgs, pck, version)
    available = _dnf_available()
    if available is not None:
        return PKG_NOT_INSTALLED if pck in available else PKG_NOT_FOUND
    if pck not in _DNF_LIST:
        rc, _ = _dnf(["list", pck])
        _DNF_LIST[pck] = PKG_NOT_INSTALLED if rc == 0 else PKG_NOT_FOUND
    return _DNF_LIST[pck]


def check_none(pkgs: dict[str, str], pck: str, version: str) -> int:
    return VERSION_OK


#  check-<os>-pkg per family of distributions (SCBI_OS_FAMILY); the fake
#  family of the testsuite (scbi.setup.TEST_OS) is checked as Debian
CHECKERS = {"dpkg": check_deb, "rpm": check_rpm, "pacman": check_mingw}
#  the tools needed to query the packages of a family
FAMILY_TOOLS = {"dpkg": ("dpkg-query",), "rpm": ("dnf", "rpm"), "pacman": ()}
#  the log of the package manager (the signature of the installed packages)
FAMILY_LOGS = {"dpkg": "/var/log/apt/history.log", "rpm": "/var/log/dnf.log",
               "pacman": "/var/log/pacman.log"}

def _version_text(version: str) -> str:
    """`` version <v>`` in a message, "" without version."""
    if version in ("", "NONE"):
        return ""
    num = get_version_number(version)
    return f" version {num if num not in ('', '0') else version}"


def plan_version(dep: str, ref: str) -> tuple[str, str]:
    """An OS dependency and the version to show in its messages:
    ``os@-<name>:[v]`` (the version of the module using it) is
    ``os@-<name>``, checked with no version as when building, shown with
    the reference ``ref`` of the module in the plan when it is a version
    (none: NONE)."""
    if not dep.endswith(":[v]"):
        return dep, ""
    shown = ref if ref and ref != "NONE" and get_version_number(ref) not in ("", "0") else ""
    return dep[:-len(":[v]")], shown


def check_sysroot(pkgs: dict[str, str], pck: str, version: str) -> int:
    """The packages of the target distribution: the ones installed in the
    sysroot (SCBI_TARGET_PKGS), not looked for in its repository."""
    if pkgs.get(pck):
        return _installed(pkgs, pck, version)
    return PKG_NOT_INSTALLED


class OsPackages:
    def __init__(self, driver, target: bool = False):
        """``target``: the packages of the target distribution of a cross
        build (installed in the sysroot), else the ones of the host."""
        self.d = driver
        self.target = target
        self.family = driver.get("SCBI_TARGET_OS_FAMILY" if target else "SCBI_OS_FAMILY")
        #  a copy: in Bash the queries run in sub-shells (the parallel
        #  auto-variant jobs), a candidate version they record is not kept
        self.pkgs = dict(array(driver, "SCBI_TARGET_PKGS" if target else "SCBI_PKGS"))

    def check_os(self, pck: str, version: str) -> int:
        """``check-${SCBI_OS_NAME}-pkg PCK VERSION`` (the fake OS of the
        testsuite, scbi.setup.TEST_OS, is checked as Debian); the target
        packages are the ones of the sysroot."""
        if self.target:
            return check_sysroot(self.pkgs, pck, version)
        checker = CHECKERS.get(self.family)
        if checker is None:
            checker = check_deb if self.family == "test" else check_none
        return checker(self.pkgs, pck, version)

    @staticmethod
    def _name_ver(arg: str) -> tuple[str, str]:
        #  ( ${1/:/ } )
        nv = words(arg.replace(":", " ", 1))
        return (nv + ["", ""])[0], (nv + ["", ""])[1]

    def check_pkg(self, arg: str, out, shown: str = "") -> int:
        """Port of ``check-pkg PKG[:VERSION]``: messages to ``out``;
        0 installed, 1 not installed or wrong version, 2 not found."""
        pkg, version = self._name_ver(arg)
        msg = "warning" if self.d.get("DO_WARNING_EXTERNAL") == "yes" else "error"
        where = f" in the sysroot {self.d.get('SCBI_SYSROOT')}" if self.target else ""
        cpres = 0
        for distname in words(get_pkg_name(self.d, pkg, self.target)):
            res = self.check_os(distname, version)
            if res == PKG_NOT_FOUND:
                out(f"{msg}: {distname} not found")
                cpres = 2
            elif res in (PKG_NOT_INSTALLED, VERSION_NOK):
                out(f"{msg}: {distname}{_version_text(shown or version)} should be installed{where}")
                cpres = 1
        return cpres

    def check_pkg_status(self, arg: str) -> list[str]:
        """Port of ``check-pkg-status``: 4 fields per package (status,
        required version, OS version, package name)."""
        pkg, version = self._name_ver(arg)
        if unknown_alias(self.d, pkg, self.target):
            #  no alias for the distribution: an unknown dependency
            return [str(PKG_NOT_FOUND), *words(version or "0"), "0", pkg]
        result: list[str] = []
        for distname in words(get_pkg_name(self.d, pkg, self.target)):
            res = self.check_os(distname, version or "0")
            result += [str(res), *words(version or "0"), *words(self.pkgs.get(distname) or "0"),
                       *words(distname)]
        return result

    # ------------------------------------------------------------ auto

    def check_auto_variant(self, builder, module: str, formodule: str) -> list[str]:
        """Port of ``check-auto-variant``: 5 fields per OS dependency of the
        native variant (v|n, then the check-pkg-status fields)."""
        reg = self.d.registry
        if reg.plugin_file(module) is None:
            return ["n", str(ERROR_PLUGIN_NOT_FOUND), "0", "0", "NONE"]
        reg.load_module(module)
        if not builder.fn_exists(f"{module}-native-depends"):
            return ["n", str(ERROR_HOOK_NOT_FOUND), "0", "0", "NONE"]
        result: list[str] = []
        empty = False
        for dmodule in builder.get_all_depends(module, "native", "depends"):
            if reg.plugin_file(dmodule) is not None:
                continue
            if dmodule.split(":", 1)[1:] == ["[v]"]:
                mmod = "v"
                dmodule = dmodule[:dmodule.rfind(":")]
                info = self.d.plan.module_ref(*([module, formodule] if formodule else [module]))
                ref = (info + [""] * 4)[3]
                if ref != "NONE":
                    dmodule = f"{dmodule}:{ref}"
            else:
                mmod = "n"
            stats = self.check_pkg_status(dmodule)
            if not stats:
                empty = True
            #  4 fields per package: an alias of several packages gives
            #  one record (v|n + the 4 fields) per package
            for k in range(0, len(stats), 4):
                if stats[k]:
                    result += [mmod, *stats[k:k + 4]]
        if not result and empty:
            return ["n", str(NO_OS_PACKAGE), "0", "0", "NONE"]
        return result

    def _installable(self, entries: list[list[str]]) -> list[str]:
        """The packages to install for ``auto`` to select the native
        variant, from the records of check_auto_variant; none when
        installing them would not be enough (an unknown package, a version
        of the distribution older than the one requested or not known) and
        for the target of a cross build (its repository is not queried)."""
        result: list[str] = []
        if self.target:
            return result
        for _v, status, mver, osver, pkg in entries:
            if status == str(VERSION_OK):
                continue
            if status != str(PKG_NOT_INSTALLED):
                return []
            required = get_version_number(mver)
            if required not in ("", "0") and (osver == "0" or not check_versions(osver, ">=", required)):
                return []
            result.append(pkg)
        return result

    def plan_auto_variant(self, builder, m: str) -> list[str]:
        """Port of ``handle-plan-auto-variant M``: its output lines
        (``0 M VALUE`` new plan entry, ``1 M MSG`` message, ``2 M MSG``
        error)."""
        value = self.d.plan.modver.get(m, "")
        mod = re.sub(r".*=", "", m, count=1, flags=re.DOTALL)
        formodule = m[:len(m) - len(mod)] if mod and m.endswith(mod) else m
        formodule = formodule.removesuffix("=")

        info = self.d.plan.module_ref(*([value, formodule] if formodule else [value]))
        _module, variant, _kind, ref = (info + [""] * 4)[:4]
        if ref == "skip" or not re.match(r"auto(\.|$)", variant):
            return []

        pkver = self.check_auto_variant(builder, mod, formodule or "@root")
        entries = [pkver[k:k + 5] + [""] * (5 - len(pkver[k:k + 5])) for k in range(0, len(pkver), 5)]
        gstatus, gosverv, gosvern = str(VERSION_OK), "0", "0"
        for v, status, _mver, osver, _pkg in entries:
            gstatus = status
            if status != str(VERSION_OK):
                break
            if v == "v":
                gosverv = osver
            else:
                gosvern = osver
        gosver = gosverv if gosverv != "0" else gosvern

        ref = "" if ref == "NONE" else f" {ref}"
        lines: list[str] = []

        def echo(*args: str) -> None:
            lines.append(" ".join(args))

        if gstatus == str(VERSION_OK):
            value = re.sub(r"/auto[.a-zA-Z]*", "/native", value, count=1)
            head = value[:value.rfind(":")] if ":" in value else value
            echo("0", *words(m), f"{head}:{gosver}")
            echo("1", *words(m), f"%B%t{m}%c%g{ref}%c using %B%tnative%c variant")
        elif gstatus != str(ERROR_HOOK_NOT_FOUND):
            value = value.replace("/auto.", "/", 1)
            if not formodule:
                value = value.replace("/auto", "", 1)
            else:
                value = value.replace("/auto", "/" + re.sub(r"[-._]", "", formodule), 1)
            echo("0", *words(m), value)
            echo("1", *words(m), f"%B%t{m}%c%g{ref}%c using %B%tstandard%c variant")

        for _v, status, mver, osver, pkg in entries:
            if status == str(PKG_NOT_INSTALLED):
                if osver == "0":
                    echo("1", *words(m), f"\u00a0\u00a0↳ {pkg} not installed")
                else:
                    echo("1", *words(m), f"\u00a0\u00a0↳ {pkg} {osver} not installed")
            elif status == str(PKG_NOT_FOUND):
                echo("1", *words(m), f"\u00a0\u00a0↳ unknown dependency {pkg}")
            elif status == str(VERSION_NOK):
                if not ref:
                    echo("1", *words(m), f"\u00a0\u00a0↳ {pkg} {mver} installed {osver}")
                else:
                    echo("1", *words(m), f"\u00a0\u00a0↳ {pkg} {osver} installed")
            elif status == str(VERSION_OK):
                echo("1", *words(m), f"\u00a0\u00a0↳ {pkg} {osver} used")
            elif status == str(ERROR_HOOK_NOT_FOUND):
                echo("2", *words(m), f"{m} auto mode must define a native variant")
            elif status == str(NO_OS_PACKAGE):
                osname = self.d.get("SCBI_TARGET_OS_NAME" if self.target else "SCBI_OS_NAME")
                echo("1", *words(m), f"\u00a0\u00a0↳ no OS package on {osname}")
        missing = self._installable(entries)
        if missing:
            echo("1", *words(m), f"\u00a0\u00a0↳ hint: to use the native variant, install {' '.join(missing)}")
        return lines
