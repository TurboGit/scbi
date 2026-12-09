
import platform
from pathlib import Path

from scbi import discriminants, ostable
from scbi.discriminants import (
    HostInfo,
    LsbInfo,
    _parse_os_release,
    forced_discriminants,
    get_distrib,
    lsb_from_os_release,
    read_os_release,
    setup_discriminants,
)


def lsb(desc, release, distributor, codename):
    return LsbInfo(
        description=f"Description:\t{desc}",
        release=f"Release:\t{release}",
        distributor=f"Distributor ID:\t{distributor}",
        codename=f"Codename:\t{codename}",
    )


HOSTS = {
    "debian12": lsb("Debian GNU/Linux 12 (bookworm)", "12", "Debian", "bookworm"),
    "debian-sid": lsb("Debian GNU/Linux forky/sid", "n/a", "Debian", "sid"),
    "ubuntu": lsb("Ubuntu 22.04.3 LTS", "22.04", "Ubuntu", "jammy"),
    "fedora": lsb("Fedora release 39 (Thirty Nine)", "39", "Fedora", "ThirtyNine"),
    "centos": lsb("CentOS Linux release 7.9.2009 (Core)", "7.9.2009", "CentOS", "Core"),
    "redhat": lsb("Red Hat Enterprise Linux 9.2 (Plow)", "9.2", "RedHatEnterprise", "Plow"),
    "other": lsb("Arch Linux", "rolling", "Arch", "n/a"),
}


#  the os-release ID of the hosts
IDS = {"debian12": "debian", "debian-sid": "debian", "ubuntu": "ubuntu", "fedora": "fedora",
       "centos": "centos", "redhat": "rhel", "other": "arch"}

#  the OS packages table of the plug-ins (it detects the distributions)
TABLE, _ = ostable.load([Path(__file__).resolve().parents[2] / "scripts.d" / ostable.FILE])


def host(name, domain="example.org"):
    return HostInfo(HOSTS[name], "x86_64", "mybox", domain, os_id=IDS[name])


def test_get_distrib():
    assert get_distrib(host("debian12"), TABLE) == "deb"
    assert get_distrib(host("ubuntu"), TABLE) == "ubt"
    assert get_distrib(host("fedora"), TABLE) == "fed"
    assert get_distrib(host("centos"), TABLE) == "cos"
    assert get_distrib(host("redhat"), TABLE) == "rhl"
    assert get_distrib(host("other"), TABLE) == "none"
    #  no table: no distribution known
    assert get_distrib(host("debian12")) == "none"
    assert get_distrib(HostInfo(LsbInfo(), "", "", "", is_windows=True)) == "win"
    assert get_distrib(HostInfo(LsbInfo(), "", "", "", True, "/mingw64")) == "mgw"


def test_debian():
    info = setup_discriminants(host("debian12"), "x86_64-linux-gnu", "x86_64-linux-gnu", TABLE)
    assert info.name == "deb"
    assert info.version == "12" and info.major_version == "12"
    assert info.as_set() == {
        "deb", "debian", "gnu", "linux", "12", "bookworm", "x86_64",
        "mybox", "example.org", "native",
    }


def test_cross():
    info = setup_discriminants(host("debian12", ""), "x86_64-linux-gnu", "arm-linux-gnueabi")
    assert {"cross", "target-arm", "target-linux", "target-gnueabi"} <= info.as_set()
    assert "" not in info.as_set() and "native" not in info.as_set()


def test_forced():
    assert forced_discriminants("deb", "10.1", "10") == ["10", "10.1", "deb"]
    assert forced_discriminants("", "", "") == ["default"] * 3


OS_RELEASE = {
    "debian12": """PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"
NAME="Debian GNU/Linux"
VERSION_ID="12"
VERSION="12 (bookworm)"
VERSION_CODENAME=bookworm
ID=debian
""",
    "debian-sid": """PRETTY_NAME="Debian GNU/Linux forky/sid"
NAME="Debian GNU/Linux"
VERSION_CODENAME=forky
ID=debian
""",
    "ubuntu": """# Ubuntu
PRETTY_NAME="Ubuntu 22.04.3 LTS"
NAME="Ubuntu"
VERSION_ID="22.04"
VERSION_CODENAME=jammy
ID=ubuntu
ID_LIKE=debian
""",
    "redhat": """NAME="Red Hat Enterprise Linux"
VERSION="9.2 (Plow)"
ID="rhel"
VERSION_ID="9.2"
PRETTY_NAME='Red Hat Enterprise Linux 9.2 (Plow)'
""",
    "rocky": """NAME="Rocky Linux"
VERSION="9.4 (Blue Onyx)"
ID="rocky"
ID_LIKE="rhel centos fedora"
VERSION_ID="9.4"
PLATFORM_ID="platform:el9"
PRETTY_NAME="Rocky Linux 9.4 (Blue Onyx)"
""",
    "almalinux": """NAME="AlmaLinux"
VERSION="9.4 (Seafoam Ocelot)"
ID="almalinux"
ID_LIKE="rhel centos fedora"
VERSION_ID="9.4"
PRETTY_NAME="AlmaLinux 9.4 (Seafoam Ocelot)"
""",
}


def lsb_of(name):
    return lsb_from_os_release(_parse_os_release(OS_RELEASE[name]))


def test_parse_os_release():
    osr = _parse_os_release(
        '# comment\n\nA="x y"\nB=\'q "z"\'\nC=plain\nD="a\\"b"\nbroken\n'
    )
    assert osr == {"A": "x y", "B": 'q "z"', "C": "plain", "D": 'a"b'}


def test_lsb_from_os_release():
    assert lsb_of("debian12") == HOSTS["debian12"]
    assert lsb_of("ubuntu") == HOSTS["ubuntu"]
    assert lsb_of("debian-sid") == lsb("Debian GNU/Linux forky/sid", "n/a", "Debian", "forky")
    assert lsb_of("redhat") == lsb("Red Hat Enterprise Linux 9.2 (Plow)", "9.2", "Rhel", "n/a")
    assert lsb_from_os_release({"ID": "arch", "NAME": "Arch"}) == lsb("n/a", "n/a", "Arch", "n/a")
    assert lsb_from_os_release({}) == lsb("n/a", "n/a", "n/a", "n/a")


def host_of(name):
    osr = _parse_os_release(OS_RELEASE[name])
    return HostInfo(lsb_from_os_release(osr), "x86_64", "mybox", "", os_id=osr.get("ID", ""),
                    id_like=osr.get("ID_LIKE", "").split())


def test_redhat_from_os_release():
    info = setup_discriminants(host_of("redhat"), "h", "h", TABLE)
    assert info.name == "rhl" and info.version == "9.2" and info.major_version == "9"
    assert {"red", "hat", "enterprise", "rhel", "9.2", "9", "plow"} <= info.as_set()


def test_rocky_from_os_release():
    info = setup_discriminants(host_of("rocky"), "h", "h", TABLE)
    assert info.name == "rky" and info.version == "9.4" and info.major_version == "9"
    assert {"rocky", "linux", "9.4", "9", "blue", "onyx"} <= info.as_set()
    assert TABLE.family("rky") == "rpm"
    #  the packages of the rpm family
    assert TABLE.value("os@-archive-dev", "rky", "9.4") == "libarchive-devel"
    #  no codename in os-release: no n/a discriminant
    assert info.codename == "n/a" and "n/a" not in info.as_set()


def test_no_na_discriminant():
    #  an os-release with no PRETTY_NAME, VERSION_ID nor VERSION_CODENAME
    info = setup_discriminants(HostInfo(lsb_from_os_release({"ID": "arch"}), "x86_64", "mybox", ""),
                               "h", "h", TABLE)
    assert info.as_set() == {"none", "arch", "x86_64", "mybox", "native"}


def test_id_like_from_os_release():
    #  a distribution not in the table: its first ID_LIKE known
    info = setup_discriminants(host_of("almalinux"), "h", "h", TABLE)
    assert info.name == "rhl" and info.version == "9.4" and info.major_version == "9"
    assert {"almalinux", "seafoam", "ocelot"} <= info.as_set()


def test_read_os_release_fallback(monkeypatch, tmp_path):
    expected = read_os_release()
    monkeypatch.delattr(platform, "freedesktop_os_release", raising=False)
    assert read_os_release() == expected
    f = tmp_path / "os-release"
    f.write_text(OS_RELEASE["ubuntu"])
    monkeypatch.setattr(discriminants, "OS_RELEASE_FILES", (str(tmp_path / "none"), str(f)))
    assert read_os_release()["VERSION_CODENAME"] == "jammy"
    monkeypatch.setattr(discriminants, "OS_RELEASE_FILES", (str(tmp_path / "none"),))
    assert read_os_release() == {}


FAKE_TOOLS = r"""
mkdir -p fakebin
cat > fakebin/lsb_release <<EOF
#!/bin/bash
case "\$1" in
  -d) printf 'Description:\t%s\n' "$1" ;;
  -r) printf 'Release:\t%s\n' "$2" ;;
  -i) printf 'Distributor ID:\t%s\n' "$3" ;;
  -c) printf 'Codename:\t%s\n' "$4" ;;
esac
EOF
cat > fakebin/hostname <<EOF
#!/bin/bash
[[ "\$1" == --short ]] && echo mybox
[[ "\$1" == --domain ]] && echo "$5"
true
EOF
cat > fakebin/uname <<EOF
#!/bin/bash
echo x86_64
EOF
chmod +x fakebin/*
PATH=$PWD/fakebin:$PATH
SCBI_TARGET=$6
SCBI_OS_NAME=$(get-distrib)
SCBI_OS_DISCRIMINANTS=([$SCBI_OS_NAME]="yes")
setup-discriminants
printf '%s\n' "$SCBI_OS_NAME" "$SCBI_OS_VERSION" "$SCBI_OS_CODENAME" "$SCBI_OS_MAJOR_VERSION" "$SCBI_OS_ID"
echo "${!SCBI_OS_DISCRIMINANTS[@]}"
"""


def test_windows_kind():
    from scbi.discriminants import windows_kind

    assert windows_kind("CYGWIN_NT-10.0 host 3.4 Cygwin x86_64", "cygwin") == "cygwin"
    assert windows_kind("MINGW64_NT-10.0 host 3.4 Msys x86_64", "msys") == "msys"
    assert windows_kind("Windows host 10 10.0.19045 AMD64 Intel64", "win32") == "native"
    #  the MSYS2 Python: no "Msys" in os.uname
    assert windows_kind("MINGW64_NT-10.0-26100 host 3.6.12 2026-10-30 x86_64", "cygwin") == "msys"
    assert windows_kind("MSYS_NT-10.0-26100 host 3.6.12 2026-10-30 x86_64", "msys") == "msys"
    assert windows_kind("CYGWIN_NT-10.0 host 3.5 2024-01-01 x86_64", "cygwin") == "cygwin"
    assert windows_kind("Linux host 6.1 #1 SMP x86_64", "linux") == ""
