"""The sysroot of the target distribution of a cross build (scbi sysroot).

The packages of the target distribution (scbi.ostable, ``targets``) are
installed in ``$SCBI_SYSROOT`` from the repository of the distribution
(``repository``), with its package manager working on this directory:
for the ``pacman`` family, pacman with its own configuration
(``etc/pacman.conf``), database (``var/lib/pacman``) and keyring
(``etc/pacman.d/gnupg``) in the sysroot, the downloaded packages kept in
a cache directory (``$SCBI_SYSROOT_CACHE``, default
``$SCBI_ARCHIVES/sysroot-<distribution>``).

- pacman refuses to run as a user: it runs under fakeroot (the files are
  owned by the user); the install scripts and hooks of the packages are
  programs of the target, they are not run (``--noscriptlet``, the hooks
  not extracted);
- the keyring: pacman-key needs the makepkg libraries, not always
  installed with pacman (Debian): what ``pacman-key --init`` and
  ``--populate`` do is done with gpg. The keyring package (``keyring``:
  its URL without version, e.g. ``.../msys2-keyring``) gives
  ``<name>.gpg``, ``<name>-trusted`` and ``<name>-revoked``: a local master
  key signs the trusted keys, the revoked keys are deleted;
- the lock list ``packages.lock`` of the sysroot (``pacman -Q``: a package
  and its version per line) is written after each change: installing
  from a lock list gives the same packages again (``pacman -U`` of the
  package files of these versions).

Testsuite only (``SCBI_TESTSUITE=yes``): ``SCBI_TEST_SYSROOT_PKGS``
("name=version ...") is a fake repository; installing a package writes
its entry in the pacman database of the sysroot, without pacman.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

from scbi import archives, setup

TIMEOUT = 60

#  The Windows headers included with capitals inside their name by the
#  Windows sources (the initial capital alone is derived from the headers)
HEADER_CASE_ALIASES = (
    "AclAPI.h", "CommCtrl.h", "CommDlg.h", "DbgHelp.h", "IPHlpApi.h", "IPTypes.h",
    "LMCons.h", "LMErr.h", "MMSystem.h", "MSWSock.h", "NTSecAPI.h", "ObjBase.h",
    "OleAuto.h", "PowrProf.h", "SetupAPI.h", "ShellAPI.h", "ShlObj.h", "ShlwAPI.h",
    "TlHelp32.h", "UserEnv.h", "VersionHelpers.h", "WS2tcpip.h", "WinBase.h",
    "WinCrypt.h", "WinDef.h", "WinError.h", "WinIoCtl.h", "WinInet.h", "WinNT.h",
    "WinReg.h", "WinSock.h", "WinSock2.h", "WinSvc.h", "WinUser.h", "WinVer.h",
    "WtsApi32.h",
)


class SysrootError(Exception):
    pass


class Sysroot:
    def __init__(self, driver, out=None):
        """The sysroot of the target distribution of the driver (a cross
        build with a target distribution)."""
        self.d = driver
        #  flushed: the output of pacman follows
        self.out = out or (lambda text: print(text, flush=True))
        self.name = driver.get("SCBI_TARGET_OS_NAME")
        if not self.name:
            raise SysrootError("no target distribution: a cross build (--target) with a target distribution "
                               "(OS packages table: targets, or SCBI_TARGET_OS_NAME) is needed")
        self.dist = driver.ostable.distributions[self.name]
        self.family = self.dist.family
        self.root = Path(driver.get("SCBI_SYSROOT"))
        self.cache = Path(driver.get("SCBI_SYSROOT_CACHE")
                          or f"{driver.get('SCBI_ARCHIVES')}/sysroot-{self.name}")
        self.conf = self.root / "etc" / "pacman.conf"
        self.gpgdir = self.root / "etc" / "pacman.d" / "gnupg"
        self.lock = self.root / "packages.lock"
        test = driver.get("SCBI_TESTSUITE") == "yes"
        self.fake = dict(item.partition("=")[::2] for item in driver.get("SCBI_TEST_SYSROOT_PKGS").split()) \
            if test and driver.get("SCBI_TEST_SYSROOT_PKGS") else None

    # ------------------------------------------------------------ queries

    def installed(self) -> dict[str, str]:
        """The installed packages and their version (as in the lock list:
        the full version of the package)."""
        return _raw_packages(self.root) if self.family == "pacman" else \
            setup.sysroot_packages(self.family, str(self.root))

    def write_lock(self) -> None:
        pkgs = self.installed()
        self.lock.write_text("".join(f"{n} {v}\n" for n, v in sorted(pkgs.items())))

    # ------------------------------------------------------------ setup

    def check(self) -> None:
        """The family is supported, the tools are installed."""
        if self.family != "pacman":
            raise SysrootError(f"{self.name}: the {self.family} family is not supported by scbi sysroot "
                               "(pacman only)")
        if self.fake is not None:
            return
        if not self.dist.repository:
            raise SysrootError(f"{self.name}: no repository in the OS packages table")
        tools = ["pacman", "gpg"] + (["fakeroot"] if os.geteuid() != 0 else [])
        missing = [t for t in tools if shutil.which(t) is None]
        if missing:
            raise SysrootError(f"required tools {' '.join(missing)} missing, please install")

    def setup(self) -> None:
        """The directories, the pacman configuration and the keyring."""
        for sub in ("etc/pacman.d/hooks", "var/lib/pacman", "var/log"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        if self.fake is not None:
            (self.root / "var" / "lib" / "pacman" / "local").mkdir(parents=True, exist_ok=True)
            return
        self.cache.mkdir(parents=True, exist_ok=True)
        repo = self.dist.repository.rstrip("/")
        prefix = self.dist.prefix
        noextract = " ".join(f"{p}share/libalpm/hooks/*" for p in ["usr/"] + ([f"{prefix}/"] if prefix else []))
        self.conf.write_text(f"""\
#  written by scbi sysroot: the sysroot of the target distribution {self.name}
[options]
RootDir = {self.root}/
DBPath = {self.root}/var/lib/pacman/
CacheDir = {self.cache}/
LogFile = {self.root}/var/log/pacman.log
GPGDir = {self.gpgdir}/
HookDir = {self.root}/etc/pacman.d/hooks/
Architecture = any
SigLevel = Required DatabaseOptional
LocalFileSigLevel = Optional
#  the hooks of the packages run programs of the target in a chroot
NoExtract = {noextract}

[{repo.rsplit('/', 1)[-1]}]
Server = {repo}/
""")
        if not (self.gpgdir / "pubring.gpg").is_file() or not (self.gpgdir / "pubring.gpg").stat().st_size:
            if not self.dist.keyring:
                raise SysrootError(f"{self.name}: no keyring in the OS packages table")
            self.init_keyring()

    def init_keyring(self) -> None:
        """What pacman-key --init and --populate <name> do, with gpg."""
        url = self.dist.keyring.rstrip("/")
        directory, base = url.rsplit("/", 1)
        name = base.removesuffix("-keyring")
        listing = _fetch(f"{directory}/").decode(errors="replace")
        files = sorted(set(re.findall(rf'{re.escape(base)}-[^"<>/]*-any\.pkg\.tar\.zst(?=")', listing)),
                       key=_version_key)
        if not files:
            raise SysrootError(f"keyring {base}: no package found in {directory}/")
        self.out(f"keyring: {files[-1]}")
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp, files[-1])
            pkg.write_bytes(_fetch(f"{directory}/{files[-1]}"))
            _extract(pkg, tmp)
            keys = Path(tmp, "usr", "share", "pacman", "keyrings")
            shutil.rmtree(self.gpgdir, ignore_errors=True)
            self.gpgdir.mkdir(parents=True, mode=0o700)
            #  the file pacman looks for (a keybox is not)
            (self.gpgdir / "pubring.gpg").touch()
            gpg = ["gpg", "--batch", "--quiet", "--homedir", str(self.gpgdir)]
            _run(gpg + ["--passphrase", "", "--quick-generate-key",
                        "Pacman Keyring Master Key <pacman@localhost>", "ed25519", "sign", "never"])
            _run(gpg + ["--import", str(keys / f"{name}.gpg")])
            trusted = _lines(keys / f"{name}-trusted")
            for line in trusted:
                _run(gpg + ["--yes", "--quick-lsign-key", line.split(":", 1)[0]])
            _run(gpg + ["--import-ownertrust", str(keys / f"{name}-trusted")])
            for fpr in _lines(keys / f"{name}-revoked"):
                #  deleted: a signature by a revoked key is rejected
                subprocess.run(gpg + ["--yes", "--delete-keys", fpr], capture_output=True)
            _run(gpg + ["--check-trustdb"])
            self.out(f"keyring: {len(trusted)} trusted keys")

    # ------------------------------------------------------------ fix-ups

    def prefix_dir(self) -> Path:
        """The directory of the packages in the sysroot."""
        return self.root / self.dist.prefix if self.dist.prefix else self.root

    def fixup(self) -> None:
        """The packages made usable from the sysroot: in the pkg-config
        files the prefix of the packages (``/ucrt64``) becomes the absolute
        directory in the sysroot (PKG_CONFIG_SYSROOT_DIR would also change
        the absolute paths of the .pc files of the modules); the libtool
        archives (.la, absolute paths of the target system) are removed."""
        prefix = self.prefix_dir()
        if not self.dist.prefix:
            return
        pattern = re.compile(rf"(^|[=\s'\"]|-I|-L)/{re.escape(self.dist.prefix)}(?=/|\s|$|['\"])", re.M)
        for sub in ("lib/pkgconfig", "share/pkgconfig"):
            for pc in sorted((prefix / sub).glob("*.pc")):
                text = pc.read_text(errors="replace")
                new = pattern.sub(lambda m: m.group(1) + str(prefix), text)
                if new != text:
                    pc.write_text(new)
        for la in (prefix / "lib").glob("*.la"):
            la.unlink()

    def header_dirs(self) -> list[Path]:
        """The include directories of the target: the one of the cross
        compiler (<prefix>/<target>/include) and the one of the packages of
        the sysroot."""
        target = self.d.get("SCBI_TARGET")
        dirs = []
        gcc = shutil.which(f"{target}-gcc")
        if gcc:
            dirs.append(Path(os.path.dirname(os.path.dirname(gcc)), target, "include"))
        dirs.append(self.prefix_dir() / "include")
        return [d for d in dirs if d.is_dir()]

    def write_header_aliases(self) -> Path | None:
        """For a Windows target, ``$SCBI_SYSROOT/include-case``: the headers
        of the target under the names with capitals the Windows sources use
        (``Windows.h``, ``WinSock2.h``...: the file systems of Windows are
        case-insensitive, the headers of mingw-w64 are lowercase). A link
        for each header with its first letter in upper case, and for the
        names of HEADER_CASE_ALIASES; only for an existing header, none
        hiding a real one (a copy when links cannot be made). Empty on a
        case-insensitive file system, where the lowercase headers are found
        under any name. None for another target."""
        if not re.search(r"mingw|windows|cygwin", self.d.get("SCBI_TARGET")):
            return None
        headers: dict[str, Path] = {}
        for d in self.header_dirs():
            for h in sorted(d.glob("*.h")):
                headers.setdefault(h.name, h)
        out = self.root / "include-case"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        if not _case_sensitive(out):
            return out
        names = {n[:1].upper() + n[1:] for n in headers} | set(HEADER_CASE_ALIASES)
        for name in sorted(names):
            real = headers.get(name.lower())
            if real is not None and name not in headers:
                try:
                    (out / name).symlink_to(real)
                except OSError:
                    shutil.copyfile(real, out / name)
        return out

    def write_toolchain(self) -> Path:
        """``$SCBI_SYSROOT/toolchain.cmake``: the CMake toolchain file of the
        cross build with the compilers of the target (``<target>-gcc``...),
        the libraries and packages looked for in the sysroot and in the
        build directory (the modules built for the target), the programs on
        the host; for Windows, wine runs the programs of the target."""
        target = self.d.get("SCBI_TARGET")
        system = "Windows" if re.search(r"mingw|windows|cygwin", target) else \
            "Darwin" if "darwin" in target else "Linux"
        roots = [str(self.prefix_dir())]
        #  the directory of the target of the cross compiler, its headers and
        #  libraries (pthread...): <prefix>/<target> of <prefix>/bin/<target>-gcc
        #  (e.g. /usr/x86_64-w64-mingw32ucrt of the Debian compilers)
        gcc = shutil.which(f"{target}-gcc")
        if gcc:
            cdir = os.path.join(os.path.dirname(os.path.dirname(gcc)), target)
            if os.path.isdir(cdir):
                roots.append(cdir)
        for var in ("SCBI_BDIR", "SCBI_PREFIX"):
            path = self.d.get(var)
            if path and not any(path == r or path.startswith(r + "/") for r in roots[1:]):
                roots.append(path)
        lines = [
            f"#  written by scbi sysroot: the cross build to {target}, target",
            f"#  distribution {self.name} (sysroot {self.root})",
            f"set(CMAKE_SYSTEM_NAME {system})",
            f"set(CMAKE_SYSTEM_PROCESSOR {target.split('-', 1)[0]})",
            "",
            f"set(CMAKE_C_COMPILER {target}-gcc)",
            f"set(CMAKE_CXX_COMPILER {target}-g++)",
            f"set(CMAKE_Fortran_COMPILER {target}-gfortran)",
        ]
        if system == "Windows":
            lines.append(f"set(CMAKE_RC_COMPILER {target}-windres)")
        lines += [
            "",
            "#  the libraries, headers and packages of the target only: in the",
            "#  sysroot and in the build directory (absolute paths under a root",
            "#  are kept as they are); the programs are the ones of the host",
            f"set(CMAKE_FIND_ROOT_PATH {' '.join(roots)})",
            "set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)",
            "set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)",
            "set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)",
            "set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)",
        ]
        if system == "Windows" and shutil.which("wine"):
            lines += ["", "#  the programs of the target run with wine (try_run, tests...)",
                      "set(CMAKE_CROSSCOMPILING_EMULATOR wine)"]
        lines += [
            "",
            "#  the CMake files the environment of the modules gives (colon",
            "#  separated): e.g. the programs of the host for the tools of a",
            "#  package of the target (moc of Qt...)",
            "if(DEFINED ENV{SCBI_CMAKE_TOOLCHAIN_INCLUDES})",
            '  string(REPLACE ":" ";" _scbi_includes "$ENV{SCBI_CMAKE_TOOLCHAIN_INCLUDES}")',
            "  foreach(_scbi_include IN LISTS _scbi_includes)",
            '    if(_scbi_include AND EXISTS "${_scbi_include}")',
            '      include("${_scbi_include}")',
            "    endif()",
            "  endforeach()",
            "endif()",
        ]
        path = self.root / "toolchain.cmake"
        path.write_text("\n".join(lines) + "\n")
        return path

    # ------------------------------------------------------------ pacman

    def pacman(self, args: list[str]) -> int:
        """pacman on the sysroot (under fakeroot when not root)."""
        argv = (["fakeroot"] if os.geteuid() != 0 else []) + ["pacman", "--config", str(self.conf), *args]
        help_text = subprocess.run(["pacman", "--help"], capture_output=True, text=True).stdout
        if "--disable-sandbox" in help_text and any(a in ("-S", "-Sy", "-U", "-Syu") for a in args):
            #  pacman 7 downloads in a sandbox (Landlock), not usable here
            argv.insert(argv.index("--config"), "--disable-sandbox")
        if any(a in ("-S", "-U", "-Syu") for a in args):
            #  never installed: their dependents install without them
            for pkg in self.dist.assume_installed:
                argv += ["--assume-installed", pkg]
        return subprocess.run(argv).returncode

    def install(self, packages: list[str], refresh: bool = True) -> int:
        """Install the packages (and their dependencies) not installed."""
        if self.fake is not None:
            return self._fake_install(packages)
        if refresh and self.pacman(["--noconfirm", "-Sy"]) != 0:
            return 1
        if packages and self.pacman(["--noconfirm", "--needed", "--noscriptlet", "-S", *packages]) != 0:
            return 1
        return 0

    def upgrade(self) -> int:
        """Upgrade all the installed packages."""
        if self.fake is not None:
            return self._fake_install([n for n in self.installed() if n in self.fake], upgrade=True)
        return self.pacman(["--noconfirm", "--noscriptlet", "-Syu"])

    def install_lock(self, lock: Path) -> int:
        """Install the packages of a lock list, at their version."""
        if not lock.is_file():
            raise SysrootError(f"{lock}: no such lock list")
        wanted = {}
        for line in _lines(lock):
            f = line.split()
            if len(f) == 2:
                wanted[f[0]] = f[1]
        have = self.installed()
        todo = {n: v for n, v in wanted.items() if have.get(n) != v}
        if not todo:
            return 0
        if self.fake is not None:
            for n, v in todo.items():
                if self.fake.get(n) != v:
                    self.out(f"error: {n} {v}: not in the repository")
                    return 1
            return self._fake_install(list(todo))
        repo = self.dist.repository.rstrip("/")
        files = []
        for n, v in sorted(todo.items()):
            cached = self.cache / f"{n}-{v}-any.pkg.tar.zst"
            files.append(str(cached) if cached.is_file() else f"{repo}/{n}-{v}-any.pkg.tar.zst")
        return self.pacman(["--noconfirm", "--needed", "--noscriptlet", "-U", *files])

    def _fake_install(self, packages: list[str], upgrade: bool = False) -> int:
        assert self.fake is not None
        have = self.installed()
        missing = [p for p in packages if p not in self.fake]
        if missing:
            self.out(f"error: target not found: {' '.join(missing)}")
            return 1
        local = self.root / "var" / "lib" / "pacman" / "local"
        for p in packages:
            if p in have and not upgrade:
                continue
            for old in local.glob(f"{p}-*"):
                if (old / "desc").is_file() and _raw_desc(old / "desc").get("%NAME%") == p:
                    shutil.rmtree(old)
            v = self.fake[p]
            entry = local / f"{p}-{v}"
            entry.mkdir(parents=True, exist_ok=True)
            (entry / "desc").write_text(f"%NAME%\n{p}\n\n%VERSION%\n{v}\n")
            self.out(f"installing {p} {v}")
        return 0


# ---------------------------------------------------------------- helpers


def _case_sensitive(directory: Path) -> bool:
    """Whether the file system of an (empty) directory tells the names
    differing by case apart."""
    probe = directory / "scbi-case-probe"
    probe.touch()
    try:
        return not (directory / "SCBI-CASE-PROBE").exists()
    finally:
        probe.unlink()


def _raw_desc(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return {lines[i]: lines[i + 1].strip() for i in range(len(lines) - 1)
            if lines[i].startswith("%") and lines[i].endswith("%")}


def _raw_packages(root: Path) -> dict[str, str]:
    """The packages of a pacman database with their full version."""
    pkgs: dict[str, str] = {}
    local = root / "var" / "lib" / "pacman" / "local"
    if not local.is_dir():
        return pkgs
    for entry in sorted(local.iterdir()):
        desc = entry / "desc"
        if desc.is_file():
            fields = _raw_desc(desc)
            if fields.get("%NAME%"):
                pkgs[fields["%NAME%"]] = fields.get("%VERSION%", "")
    return pkgs


def _lines(path: Path) -> list[str]:
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return []
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def _version_key(name: str) -> list:
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", name)]


def _fetch(url: str) -> bytes:
    if urllib.parse.urlparse(url).scheme not in ("https", "http", "file"):
        raise SysrootError(f"{url}: unsupported URL")
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as resp:  # noqa: S310 (scheme checked)
            return resp.read()
    except OSError as e:
        raise SysrootError(f"{url}: {e}") from None


def _extract(pkg: Path, dest: str) -> None:
    """A .pkg.tar.zst (zstd: Python 3.14, else the zstd tool)."""
    res = archives.extract_tar(str(pkg), dest)
    if res is None:
        if shutil.which("zstd") is None:
            raise SysrootError("zstd missing, please install (or use Python 3.14)")
        proc = subprocess.Popen(["zstd", "-dc", str(pkg)], stdout=subprocess.PIPE)
        assert proc.stdout is not None
        res = archives.extract_tar(None, dest, fileobj=proc.stdout)
        proc.wait()
    if res is None or res[0] != 0:
        raise SysrootError(f"{pkg.name}: cannot extract{': ' + res[1].strip() if res else ''}")


def _run(argv: list[str]) -> None:
    proc = subprocess.run(argv, capture_output=True, text=True, errors="replace")
    if proc.returncode != 0:
        raise SysrootError(f"{' '.join(argv[:1] + argv[-3:])}: {proc.stderr.strip()}")
