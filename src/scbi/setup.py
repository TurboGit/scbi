"""Start-up settings of the driver: port of the top-level code of the
runtime files (scripts.d/1_setup, 2_log, 5_tools, 6_distpkg, 8_mail,
_os_windows), which the Python driver does not read.

- the default directories (1_setup), overridden by the environment or
  the environment file settings (``${VAR:-default}``);
- ``TODAY``, the log directory of the day and the removal of old logs
  (2_log);
- the distribution (``SCBI_OS_NAME``, ``SCBI_OS_FAMILY``,
  ``SCBI_OS_VERSION``...), the installed packages (``SCBI_PKGS``) and the
  ``os@-`` aliases (``SCBI_ALIAS``, from the OS packages table
  scbi.ostable) of 6_distpkg;
- the status constants of 5_tools, the mail default of 8_mail.

Testsuite only (``SCBI_TESTSUITE=yes``): ``SCBI_OS_NAME=test`` is a fake
distribution whose installed packages are given by ``SCBI_TEST_PKGS``
("name=version ..."), checked as Debian packages, its ``os@-`` aliases by
the ``test`` keys of the OS packages table (family ``test`` too).
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from collections.abc import Callable

from scbi.ospkg import clean_version_string

#  The 1_setup defaults, in order (a default may use a previous value)
DEFAULTS = (
    ("SCBI_ROOT", "{HOME}/dev"),
    ("SCBI_BDIR", "{SCBI_ROOT}/builds"),
    ("SCBI_PREFIX", "{SCBI_BDIR}/install"),
    ("SCBI_ARCHIVES", "{SCBI_BDIR}/.archives"),
    ("SCBI_PATCH", "{SCBI_BDIR}/.patches"),
    ("SCBI_LOGS", "{SCBI_BDIR}/.logs"),
    ("SCBI_GIT_REPO", "{SCBI_ROOT}/repositories/git"),
    ("SCBI_SVN_REPO", "{SCBI_ROOT}/repositories/svn"),
    ("SCBI_HG_REPO", "{SCBI_ROOT}/repositories/hg"),
)

#  Constants of 5_tools
CONSTANTS = {
    "SCBI_STATUS_VERSION_OK": "0", "SCBI_STATUS_VERSION_NOK": "1",
    "SCBI_STATUS_PKG_NOT_INSTALLED": "2", "SCBI_STATUS_PKG_NOT_FOUND": "3",
    "SCBI_ERROR_HOOK_NOT_FOUND": "4", "SCBI_ERROR_PLUGIN_NOT_FOUND": "5",
    "VERSION_OK": "99999999", "VERSION_ERROR": "-1",
}

#  The fake distribution of the testsuite
TEST_OS = "test"
#  Defaults not set by the test runtime file tests/scripts.d/1_setup
TEST_UNSET = ("SCBI_SVN_REPO", "SCBI_HG_REPO")


def defaults(get: Callable[[str], str]) -> dict[str, str]:
    """The 1_setup values (``get``: the current driver variables)."""
    values: dict[str, str] = {}

    def cur(name: str) -> str:
        return values[name] if name in values else get(name)

    for name, default in DEFAULTS:
        values[name] = cur(name) or default.format_map(_Lookup(cur))
    return values


class _Lookup(dict):
    def __init__(self, get: Callable[[str], str]):
        super().__init__()
        self.get_var = get

    def __missing__(self, key: str) -> str:
        return self.get_var(key)


def today() -> str:
    return time.strftime("%Y_%m_%d")


def clean_logs(logs: str, home: str, days: str) -> None:
    """Port of ``clean-scbi-logs`` (only logs under $HOME)."""
    if not logs or not home or not logs.startswith(home):
        return
    from scbi.coreutils import find_delete_old

    #  find -name "*.log" -ctime +DAYS -delete, then the empty directories
    find_delete_old(logs, days)


def line_sep_file() -> str:
    """SCBI_LINE_SEP of 2_log: a file holding 1 (a new line is needed)."""
    fd, path = tempfile.mkstemp(dir="/dev/shm" if os.path.isdir("/dev/shm") else None)
    os.write(fd, b"1")
    os.close(fd)
    return path


def _output(argv: list[str]) -> str:
    try:
        return subprocess.run(argv, capture_output=True, text=True, errors="replace").stdout
    except OSError:
        return ""


def _dnf_packages() -> dict[str, str]:
    pkgs: dict[str, str] = {}
    for line in _output(["dnf", "repoquery", "--installed"]).splitlines():
        #  "Not root..." and "...is not registered..." (RHEL subscription)
        #  are messages, not packages
        if line.startswith("Not root") or "is not registered" in line or not line.strip():
            continue
        #  <name>-<indice>:<version>-<level>.<rel>.<arch>
        n = line.strip()
        pkg = n.split(":", 1)[0].rsplit("-", 1)[0]
        pkgs[pkg] = clean_version_string(n.split(":", 1)[1] if ":" in n else n)
    return pkgs


def installed_packages(family: str, getvar: Callable[[str], str]) -> dict[str, str]:
    """``init-<os>-pkg``: the installed packages and their version, per
    family of distributions (SCBI_OS_FAMILY)."""
    pkgs: dict[str, str] = {}
    if family == "dpkg":
        for line in _output(["dpkg-query", "-l"]).splitlines()[5:]:
            f = line.split()
            if len(f) < 3:
                continue
            pkgs[f[1].rsplit(":", 1)[0] if ":" in f[1] else f[1]] = clean_version_string(f[2])
    elif family == "rpm":
        pkgs = _dnf_packages()
    elif family == "pacman":
        for line in _output(["pacman", "-Q"]).splitlines():
            f = line.split()
            if f:
                pkgs[f[0]] = clean_version_string(f[1] if len(f) > 1 else "")
    elif family == TEST_OS and getvar("SCBI_TESTSUITE") == "yes":
        for item in getvar("SCBI_TEST_PKGS").split():
            name, _, version = item.partition("=")
            pkgs[name] = version
    return pkgs


def sysroot_packages(family: str, sysroot: str) -> dict[str, str]:
    """The packages installed in the sysroot of the target distribution
    of a cross build, read from its package database (pacman:
    ``var/lib/pacman/local/*/desc``, dpkg: ``var/lib/dpkg/status``); none
    for another family or a missing sysroot."""
    pkgs: dict[str, str] = {}
    if family == "pacman":
        local = os.path.join(sysroot, "var", "lib", "pacman", "local")
        try:
            entries = sorted(os.listdir(local))
        except OSError:
            return pkgs
        for entry in entries:
            try:
                with open(os.path.join(local, entry, "desc"), encoding="utf-8", errors="replace") as f:
                    lines = f.read().splitlines()
            except OSError:
                continue
            #  %NAME% / %VERSION% then the value on the next line
            fields = {lines[i]: lines[i + 1].strip() for i in range(len(lines) - 1)
                      if lines[i].startswith("%") and lines[i].endswith("%")}
            if fields.get("%NAME%"):
                pkgs[fields["%NAME%"]] = clean_version_string(fields.get("%VERSION%", ""))
    elif family == "dpkg":
        try:
            with open(os.path.join(sysroot, "var", "lib", "dpkg", "status"), encoding="utf-8",
                      errors="replace") as f:
                stanzas = f.read().split("\n\n")
        except OSError:
            return pkgs
        for stanza in stanzas:
            fields = dict(line.split(":", 1) for line in stanza.splitlines() if ":" in line and line[:1] != " ")
            if fields.get("Status", "").split()[-1:] == ["installed"] and fields.get("Package"):
                pkgs[fields["Package"].strip()] = clean_version_string(fields.get("Version", "").strip())
    return pkgs


def load_os_table(plugins: str, bdir: str, cwd: str, testsuite: bool = False):
    """The OS packages table (scbi.ostable) and its issues (in the
    testsuite the aliases may be given for its fake distribution)."""
    from scbi import ostable

    return ostable.load(ostable.layer_files(plugins, bdir, cwd), (TEST_OS,) if testsuite else ())


def os_family(table, os_name: str, getvar: Callable[[str], str]) -> str:
    """SCBI_OS_FAMILY: the family of the distribution in the table, the
    fake one of the testsuite for its fake distribution, "" if none."""
    if os_name == TEST_OS and getvar("SCBI_TESTSUITE") == "yes":
        return TEST_OS
    return table.family(os_name)


def os_packages(table, os_name: str, getvar: Callable[[str], str]) -> tuple[dict[str, str], dict[str, str]]:
    """SCBI_PKGS and SCBI_ALIAS (``init-${SCBI_OS_NAME}-pkg``): the
    installed packages and the ``os@-`` aliases of the distribution (none
    for a distribution without family)."""
    family = getvar("SCBI_OS_FAMILY")
    pkgs = installed_packages(family, getvar)
    alias = table.aliases(os_name, getvar("SCBI_OS_VERSION"), family) if family else {}
    return pkgs, alias
