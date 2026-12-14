"""OS discriminants (port of ``get-distrib`` and ``setup-discriminants``).

Discriminants are words describing the running machine (distribution,
version, codename, architecture, host and domain names, cross target...)
used by plan barriers and ``@on``. The probing of the machine is separated
from the computation so that the latter can be tested.
"""

from __future__ import annotations

import os
import platform
import re
import shlex
import socket
import sys
from dataclasses import dataclass, field


def windows_kind(uname: str = "", plat: str = "") -> str:
    """The kind of Windows the driver runs on: ``cygwin`` or ``msys`` (a
    Python of these environments, ``uname`` says so), ``native`` (a
    Windows Python, ``sys.platform`` win32), empty when not on Windows.
    Defaults: ``platform.uname()`` and ``sys.platform``."""
    if not uname:
        uname = " ".join(platform.uname())
    plat = plat or sys.platform
    #  the system of uname: CYGWIN_NT-10.0, MSYS_NT-10.0, MINGW64_NT-10.0
    #  (os.uname of the MSYS2 Python, sys.platform cygwin or msys: the
    #  "Msys" of ``uname -o`` is not given)
    if re.search("Cygwin", uname) or (uname.startswith("CYGWIN") and plat in ("cygwin", "msys")):
        return "cygwin"
    if re.search("Msys", uname) or re.match(r"(MSYS|MINGW|UCRT|CLANG)", uname):
        return "msys"
    if plat == "win32":
        return "native"
    return ""


@dataclass
class LsbInfo:
    """Lines as printed by ``lsb_release -d / -r / -i / -c``.

    Built from os-release (see `lsb_from_os_release`).
    """

    description: str = ""  # "Description:\tDebian GNU/Linux 12 (bookworm)"
    release: str = ""  # "Release:\t12"
    distributor: str = ""  # "Distributor ID:\tDebian"
    codename: str = ""  # "Codename:\tbookworm"


@dataclass
class HostInfo:
    lsb: LsbInfo
    machine: str  # uname -m
    hostname_short: str  # hostname --short
    domain: str  # hostname --domain
    is_windows: bool = False
    mingw_prefix: str = ""
    os_id: str = ""  # os-release ID
    id_like: list[str] = field(default_factory=list)  # os-release ID_LIKE


def get_distrib(info: HostInfo, table=None) -> str:
    """The acronym of the distribution: on Linux the os-release ID (else
    ID_LIKE) detected by the OS packages table (scbi.ostable.OsTable),
    "none" if unknown."""
    if info.is_windows:
        return "mgw" if info.mingw_prefix else "win"
    if table is None:
        return "none"
    return table.detect(info.os_id, info.id_like)


def _lsb_value(line: str) -> str:
    #  ${VAR#*:+([[:blank:]])}: shortest prefix, so up to the first ':'
    #  followed by a single blank
    m = re.match(r"^[^:]*?:[ \t]", line)
    return line[m.end() :] if m else line


@dataclass
class OsInfo:
    name: str
    version: str
    codename: str
    major_version: str
    os_id: str
    discriminants: list[str]  # in insertion order

    def as_set(self) -> set[str]:
        return set(self.discriminants)


def setup_discriminants(info: HostInfo, host: str, target: str, table=None) -> OsInfo:
    """Port of the discriminants initialization of scripts.d/6_distpkg
    (``table``: the OS packages table detecting the distribution)."""
    name = get_distrib(info, table)
    discs: list[str] = [name]
    version = codename = major = os_id = "unknown"

    def add(d: str) -> None:
        #  n/a: a field missing from os-release (no codename...)
        if d and d != "n/a" and d not in discs:
            discs.append(d)

    if info.is_windows:
        add("windows")
    else:
        ver = _lsb_value(info.lsb.release)
        oid = _lsb_value(info.lsb.distributor)
        cnm = _lsb_value(info.lsb.codename)
        des = _lsb_value(info.lsb.description)
        ver = ver.removeprefix("n/a")
        des = "" if des == "n/a" else des
        des = des.replace("/", " ").replace("(", " ").replace(")", " ")

        version, codename, os_id = ver, cnm, oid
        major = version.split(".", 1)[0]

        for d in des.lower().split():
            add(d)
        add(info.machine)
        add(info.hostname_short)
        if info.domain:
            add(info.domain)
        add(os_id.lower())
        if version:
            add(version)
        if major:
            add(major)
        add(codename.lower())

    if host == target:
        add("native")
    else:
        add("cross")
        for part in target.replace("-", " ").split():
            add(f"target-{part}".lower())

    return OsInfo(name, version, codename, major, os_id, discs)


def forced_discriminants(os_name: str, os_version: str, os_major: str) -> list[str]:
    """Discriminants when SCBI_OS_NAME is forced (testsuite)."""
    return [os_major or "default", os_version or "default", os_name or "default"]


OS_RELEASE_FILES = ("/etc/os-release", "/usr/lib/os-release")


def _parse_os_release(text: str) -> dict[str, str]:
    """Parse an os-release file (``KEY=value``, shell quoting)."""
    info: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        try:
            words = shlex.split(value)
        except ValueError:
            continue
        info[key] = " ".join(words)
    return info


def read_os_release() -> dict[str, str]:
    """The os-release information of the machine, {} if not found."""
    stdlib = getattr(platform, "freedesktop_os_release", None)
    if stdlib is not None:
        try:
            return dict(stdlib())
        except OSError:
            return {}
    # Python 3.9 (no platform.freedesktop_os_release): remove when the
    # support of 3.9 is dropped.
    for path in OS_RELEASE_FILES:
        try:
            with open(path, encoding="utf-8") as f:
                return _parse_os_release(f.read())
        except OSError:
            continue
    return {}


def lsb_from_os_release(osr: dict[str, str]) -> LsbInfo:
    """The ``lsb_release`` output computed as by lsb-release-minimal."""
    oid = osr.get("ID", "")
    oid = oid[:1].upper() + oid[1:]
    name = osr.get("NAME")
    if name is not None and name.lower() == oid.lower():
        oid = name
    return LsbInfo(
        description=f"Description:\t{osr.get('PRETTY_NAME') or 'n/a'}",
        release=f"Release:\t{osr.get('VERSION_ID') or 'n/a'}",
        distributor=f"Distributor ID:\t{oid or 'n/a'}",
        codename=f"Codename:\t{osr.get('VERSION_CODENAME') or 'n/a'}",
    )


def _hostnames() -> tuple[str, str]:
    """Short host name and domain (``hostname --short`` / ``--domain``)."""
    host = socket.gethostname()
    short = host.split(".", 1)[0]
    try:
        fqdn = socket.getaddrinfo(host, None, flags=socket.AI_CANONNAME)[0][3]
    except (OSError, IndexError):
        fqdn = host
    domain = fqdn.split(".", 1)[1] if "." in fqdn else ""
    return short, domain


def probe_host() -> HostInfo:
    """Gather the information about the running machine."""
    is_windows = bool(windows_kind())
    lsb = LsbInfo()
    osr: dict[str, str] = {}
    if not is_windows:
        osr = read_os_release()
        lsb = lsb_from_os_release(osr)
    short, domain = _hostnames()
    return HostInfo(
        lsb=lsb,
        machine=platform.machine(),
        hostname_short=short,
        domain=domain,
        is_windows=is_windows,
        mingw_prefix=os.environ.get("MINGW_PREFIX", ""),
        os_id=osr.get("ID", ""),
        id_like=osr.get("ID_LIKE", "").split(),
    )
