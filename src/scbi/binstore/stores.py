"""The binary stores: an ordered list of stores, each a URL with a mode
(rw, the default, or ro).

The list, the first set of:

- SCBI_BINARY_STORE: the URLs separated by blanks, ``ro:<url>`` read-only;
  ``no``: no store;
- the ``binary-stores`` key of the environment file;
- SCBI_CACHE_DIR (the former build cache);
- ``file://$HOME/.cache/scbi/binaries``.

For a run: --binary-store=<url> adds a store first, --binary-store:pull
reads only, --binary-store:no uses none.

A store gives the files of its entries by path (``<target>/<module>/
<key>.json``...): ``get`` (copy to a local file), ``put``, ``list`` and
``delete``. The transport of a URL:

- file:// or a path: a directory (a local disk or a NFS mount), atomic
  writes;
- http://, https://: GET and PUT with curl (credentials of ~/.netrc,
  options SCBI_BINARY_STORE_CURL_OPTIONS), list from the directory index
  of the server;
- ssh://[user@]host[:port]/path: POSIX commands run on the host by ssh
  (atomic writes); sftp://...: an sftp batch, for the accounts without a
  shell (options of both SCBI_BINARY_STORE_SSH_OPTIONS);
- the ``binary-store-transports`` of the environment file, by scheme: the
  functions get, put, list, delete of the scheme. For a built-in scheme
  they replace the built-in operations, one by one, and ``options`` adds
  arguments to its command (curl, ssh, sftp);
- another scheme: the functions binary-store-get URL PATH DEST,
  binary-store-put URL FILE PATH, binary-store-list URL DIR and
  binary-store-delete URL PATH of the environment file.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import tempfile

from scbi.bashcompat import words

#  the schemes with a built-in transport (a path is file)
BUILTIN_SCHEMES = ("file", "http", "https", "ssh", "sftp")


class StoreError(Exception):
    pass


def scheme_of(url: str) -> str:
    """The scheme of a URL, ``file`` for a path."""
    m = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*)://", url)
    return m.group(1).lower() if m else "file"


class Store:
    """A store. ``get``, ``put``, ``list`` and ``delete`` run the functions
    of the environment file given in ``overrides`` (the operations of
    ``binary-store-transports``), the built-in ones (``_get``...)
    otherwise."""

    scheme = ""

    def __init__(self, url: str, mode: str = "rw"):
        self.url = url
        self.mode = mode
        #  written in the background (scbi.binstore.uploader)
        self.async_ = False
        #  operation -> callable (the interface of the binary-store-* hooks)
        self.overrides: dict[str, object] = {}
        #  the name of an operation in the messages
        self.label = "{op}"

    @property
    def writable(self) -> bool:
        return self.mode == "rw"

    def _op(self, op: str):
        return self.overrides.get(op)

    def get(self, rel: str, dest: str) -> bool:
        """Copies the file ``rel`` of the store to ``dest``; False when the
        store does not have it."""
        f = self._op("get")
        if f is None:
            return self._get(rel, dest)
        status = f(self.url, rel, dest)
        if status == 0 and os.path.isfile(dest):
            return True
        if status in (0, 1):
            return False
        raise StoreError(f"{self.url}: {self.label.format(op='get')} {rel} failed with status {status}")

    def put(self, src: str, rel: str) -> None:
        f = self._op("put")
        if f is None:
            return self._put(src, rel)
        status = f(self.url, src, rel)
        if status != 0:
            raise StoreError(f"{self.url}: {self.label.format(op='put')} {rel} failed with status {status}")
        return None

    def list(self, rel: str) -> list[str]:
        """The names of the files in the directory ``rel``."""
        f = self._op("list")
        if f is None:
            return self._list(rel)
        status, out = f(self.url, rel)
        return sorted(n for n in out.split() if n) if status == 0 else []

    def delete(self, rel: str) -> None:
        """Removes the file ``rel`` (nothing when it is not there)."""
        f = self._op("delete")
        if f is None:
            return self._delete(rel)
        status = f(self.url, rel)
        if status not in (0, 1):
            raise StoreError(f"{self.url}: {self.label.format(op='delete')} {rel} failed with status {status}")
        return None

    def _get(self, rel: str, dest: str) -> bool:
        raise NotImplementedError

    def _put(self, src: str, rel: str) -> None:
        raise NotImplementedError

    def _list(self, rel: str) -> list[str]:
        return []

    def _delete(self, rel: str) -> None:
        raise StoreError(f"{self.url}: cannot remove files")

    def last_used(self, rel: str) -> float | None:
        """The time the file was last used (written or read), None when the
        store does not know it."""
        return None

    def touch(self, rel: str) -> None:
        """Records that the file is used (the least recently used entries
        are removed first by --gc)."""


class FileStore(Store):
    """A directory: a local disk or a NFS mount. The directories and the
    files are created group-writable (a store shared by a team)."""

    scheme = "file"

    def __init__(self, url: str, mode: str = "rw"):
        super().__init__(url, mode)
        self.root = url[len("file://"):] if url.startswith("file://") else url

    def _get(self, rel: str, dest: str) -> bool:
        path = os.path.join(self.root, rel)
        if not os.path.isfile(path):
            return False
        shutil.copyfile(path, dest)
        return True

    def _put(self, src: str, rel: str) -> None:
        path = os.path.join(self.root, rel)
        tmp = ""
        old = os.umask(0o002)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".put-", dir=os.path.dirname(path))
            os.close(fd)
            shutil.copyfile(src, tmp)
            os.chmod(tmp, 0o664)
            os.replace(tmp, path)
        except OSError as e:
            if tmp:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            raise StoreError(f"{self.url}: {e.strerror or e}") from None
        finally:
            os.umask(old)

    def _list(self, rel: str) -> list[str]:
        try:
            return sorted(os.listdir(os.path.join(self.root, rel)))
        except OSError:
            return []

    def _delete(self, rel: str) -> None:
        try:
            os.unlink(os.path.join(self.root, rel))
        except FileNotFoundError:
            pass
        except OSError as e:
            raise StoreError(f"{self.url}: {e.strerror or e}") from None

    def last_used(self, rel: str) -> float | None:
        try:
            return os.stat(os.path.join(self.root, rel)).st_mtime
        except OSError:
            return None

    def touch(self, rel: str) -> None:
        with contextlib.suppress(OSError):
            os.utime(os.path.join(self.root, rel))


class HttpStore(Store):
    """A Web server: GET, and PUT to write (WebDAV, nginx dav, Artifactory:
    the server creates the directories)."""

    scheme = "http"

    def __init__(self, url: str, mode: str, driver, options: list[str] | None = None):
        super().__init__(url.rstrip("/"), mode)
        self.d = driver
        self.curl = driver.which("curl")
        self.options = options or []

    def _curl(self, *args: str) -> subprocess.CompletedProcess:
        if self.curl is None:
            raise StoreError(f"{self.url}: curl not found")
        return subprocess.run([self.curl, "-f", "-s", "-S", "-L", "--netrc-optional",
                               *words(self.d.get("SCBI_BINARY_STORE_CURL_OPTIONS")), *self.options, *args],
                              capture_output=True, env=self.d.base_env(), stdin=subprocess.DEVNULL)

    def _get(self, rel: str, dest: str) -> bool:
        proc = self._curl("-o", dest, f"{self.url}/{rel}")
        if proc.returncode == 0:
            return True
        with contextlib.suppress(OSError):
            os.unlink(dest)
        #  22: an HTTP error (404: not there)
        if proc.returncode == 22:
            return False
        raise StoreError(f"{self.url}: {proc.stderr.decode(errors='replace').strip()}")

    def _put(self, src: str, rel: str) -> None:
        proc = self._curl("-T", src, f"{self.url}/{rel}")
        if proc.returncode != 0:
            raise StoreError(f"{self.url}: {proc.stderr.decode(errors='replace').strip()}")

    def _list(self, rel: str) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            page = os.path.join(tmp, "index.html")
            try:
                if not self.get(rel.rstrip("/") + "/", page):
                    return []
            except StoreError:
                return []
            with open(page, errors="replace") as f:
                text = f.read()
        names = {os.path.basename(h.rstrip("/")) for h in re.findall(r'href="([^"?#]+)"', text)}
        return sorted(n for n in names if n and not n.startswith("."))

    def _delete(self, rel: str) -> None:
        proc = self._curl("-X", "DELETE", "-o", os.devnull, f"{self.url}/{rel}")
        if proc.returncode not in (0, 22):
            raise StoreError(f"{self.url}: {proc.stderr.decode(errors='replace').strip()}")


def parse_ssh_url(url: str) -> tuple[str, str, str, str]:
    """(user, host, port, path) of ``ssh://[user@]host[:port]/path``
    (sftp:// alike); a path ``/~/x`` is ``~/x``, relative to the home
    directory."""
    m = re.match(r"^[a-z]+://(?:([^@/]+)@)?(\[[^\]/]+\]|[^:/]+)(?::(\d+))?(/.*)?$", url)
    if not m or m.group(2).startswith("-") or (m.group(1) or "").startswith("-"):
        raise StoreError(f"{url}: a URL <scheme>://[user@]host[:port]/path is expected")
    user, host, port, path = m.group(1) or "", m.group(2).strip("[]"), m.group(3) or "", m.group(4) or "/"
    path = path.rstrip("/") or "/"
    if path == "/~" or path.startswith("/~/"):
        path = path[1:]
    return user, host, port, path


def _control_dir() -> str | None:
    """The directory of the sockets of the ssh connections shared by the
    commands of a run (and the processes of a parallel build): private to
    the user, None when it cannot be made safely."""
    if not hasattr(os, "getuid"):
        return None
    path = os.path.join("/tmp" if os.path.isdir("/tmp") else tempfile.gettempdir(), f"scbi-ssh-{os.getuid()}")
    with contextlib.suppress(FileExistsError, OSError):
        os.mkdir(path, 0o700)
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        return None
    return path


class _SshBase(Store):
    """The common part of ssh:// and sftp://: the destination and the
    options of ssh. The user's options come first (the first value of an
    ssh option is used): the ones of the transport, of
    SCBI_BINARY_STORE_SSH_OPTIONS, then BatchMode (never ask a password)
    and a connection shared by the commands (ControlMaster)."""

    program = "ssh"
    port_flag = "-p"

    def __init__(self, url: str, mode: str, driver, options: list[str] | None = None):
        super().__init__(url.rstrip("/"), mode)
        self.d = driver
        self.user, self.host, self.port, self.root = parse_ssh_url(url)
        self.exe = driver.which(self.program)
        self.options = options or []

    @property
    def destination(self) -> str:
        host = f"[{self.host}]" if ":" in self.host and self.program == "sftp" else self.host
        return f"{self.user}@{host}" if self.user else host

    def _ssh_options(self) -> list[str]:
        opts = [self.port_flag, self.port] if self.port else []
        opts += [*self.options, *words(self.d.get("SCBI_BINARY_STORE_SSH_OPTIONS")), "-o", "BatchMode=yes"]
        control = _control_dir()
        if control is not None:
            opts += ["-o", "ControlMaster=auto", "-o", f"ControlPath={control}/%C", "-o", "ControlPersist=60"]
        return opts

    def _run(self, args: list[str], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) -> subprocess.CompletedProcess:
        if self.exe is None:
            raise StoreError(f"{self.url}: {self.program} not found")
        return subprocess.run([self.exe, *args], stdin=stdin, stdout=stdout, stderr=subprocess.PIPE,
                              env=self.d.base_env())

    def _error(self, proc: subprocess.CompletedProcess) -> StoreError:
        text = proc.stderr.decode(errors="replace").strip()
        return StoreError(f"{self.url}: {text or f'{self.program} failed with status {proc.returncode}'}")


class SshStore(_SshBase):
    """A directory of a host reached by ssh: POSIX commands run by sh on
    the host (whatever the login shell), writes atomic (a temporary file
    renamed), the directories and files group-writable as file://."""

    scheme = "ssh"
    #  the status of the commands for a file which is not there
    MISSING = 3

    def _path(self, rel: str = "") -> str:
        """A remote path as a word of sh."""
        root = self.root
        if root == "~" or root.startswith("~/"):
            base = '"$HOME"' + (("/" + shlex.quote(root[2:])) if root[2:] else "")
        else:
            base = shlex.quote(root)
        return f"{base}/{shlex.quote(rel)}" if rel else base

    def _sh(self, script: str, **kw) -> subprocess.CompletedProcess:
        return self._run([*self._ssh_options(), "--", self.destination, "sh -c " + shlex.quote(script)], **kw)

    def _get(self, rel: str, dest: str) -> bool:
        p = self._path(rel)
        with open(dest, "wb") as out:
            proc = self._sh(f"test -f {p} || exit {self.MISSING}; exec cat -- {p}", stdout=out)
        if proc.returncode == 0:
            return True
        with contextlib.suppress(OSError):
            os.unlink(dest)
        if proc.returncode == self.MISSING:
            return False
        raise self._error(proc)

    def _put(self, src: str, rel: str) -> None:
        p = self._path(rel)
        d = self._path(os.path.dirname(rel)) if os.path.dirname(rel) else self._path()
        script = (f'umask 002; mkdir -p -- {d} && t=$(mktemp {d}/.put-XXXXXX) || exit 1; '
                  f'if cat > "$t" && chmod 664 "$t" && mv -f -- "$t" {p}; then exit 0; fi; '
                  f'rm -f -- "$t"; exit 1')
        with open(src, "rb") as f:
            proc = self._sh(script, stdin=f)
        if proc.returncode != 0:
            raise self._error(proc)

    def _list(self, rel: str) -> list[str]:
        proc = self._sh(f"cd -- {self._path(rel)} 2>/dev/null || exit 0; ls -1A")
        if proc.returncode != 0:
            return []
        return sorted(n for n in proc.stdout.decode(errors="replace").split("\n") if n and not n.startswith("."))

    def _delete(self, rel: str) -> None:
        proc = self._sh(f"rm -f -- {self._path(rel)}")
        if proc.returncode != 0:
            raise self._error(proc)

    def last_used(self, rel: str) -> float | None:
        p = self._path(rel)
        try:
            proc = self._sh(f"stat -c %Y -- {p} 2>/dev/null || stat -f %m -- {p}")
            return float(proc.stdout.decode().split()[0]) if proc.returncode == 0 else None
        except (StoreError, ValueError, IndexError):
            return None

    def touch(self, rel: str) -> None:
        with contextlib.suppress(StoreError):
            self._sh(f"touch -c -- {self._path(rel)}")


def _sftp_quote(path: str) -> str:
    """A path as an argument of an sftp batch command."""
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


class SftpStore(_SshBase):
    """A directory of a host reached by sftp (the accounts without a shell,
    chrooted): batches of sftp commands. Writes to a temporary file
    renamed (atomic with the posix-rename extension of OpenSSH)."""

    scheme = "sftp"
    program = "sftp"
    port_flag = "-P"
    NOT_FOUND = re.compile(r"no such file|not found|does not exist", re.IGNORECASE)

    def _path(self, rel: str = "") -> str:
        """A remote path: relative to the start directory of sftp (the
        home directory) for ``~/``."""
        root = self.root
        if root == "~":
            root = "."
        elif root.startswith("~/"):
            root = root[2:]
        return f"{root.rstrip('/')}/{rel}" if rel else root

    def _run_batch(self, text: str) -> subprocess.CompletedProcess:
        if self.exe is None:
            raise StoreError(f"{self.url}: sftp not found")
        return subprocess.run([self.exe, "-q", "-b", "-", *self._ssh_options(), "--", self.destination],
                              input=text.encode(), capture_output=True, env=self.d.base_env())

    def _missing(self, proc: subprocess.CompletedProcess) -> bool:
        return bool(self.NOT_FOUND.search(proc.stderr.decode(errors="replace")))

    def _get(self, rel: str, dest: str) -> bool:
        proc = self._run_batch(f"get {_sftp_quote(self._path(rel))} {_sftp_quote(dest)}")
        if proc.returncode == 0 and os.path.isfile(dest):
            return True
        with contextlib.suppress(OSError):
            os.unlink(dest)
        if self._missing(proc):
            return False
        raise self._error(proc)

    def _put(self, src: str, rel: str) -> None:
        path = self._path(rel)
        parent = os.path.dirname(path)
        #  the directories, from the top (the existing ones are errors)
        dirs, d = [], parent
        while d and d not in ("/", "."):
            dirs.insert(0, d)
            d = os.path.dirname(d)
        tmp = f"{parent}/.put-{os.getpid()}-{secrets.token_hex(4)}" if parent else \
            f".put-{os.getpid()}-{secrets.token_hex(4)}"
        lines = [f"-mkdir {_sftp_quote(x)}" for x in dirs]
        lines += [f"put {_sftp_quote(src)} {_sftp_quote(tmp)}", f"chmod 664 {_sftp_quote(tmp)}",
                  f"rename {_sftp_quote(tmp)} {_sftp_quote(path)}"]
        proc = self._run_batch("\n".join(lines) + "\n")
        if proc.returncode == 0:
            return
        #  a server without posix-rename: rename does not replace a file
        retry = self._run_batch(f"-rm {_sftp_quote(path)}\nrename {_sftp_quote(tmp)} {_sftp_quote(path)}\n")
        if retry.returncode == 0:
            return
        self._run_batch(f"-rm {_sftp_quote(tmp)}\n")
        raise self._error(proc)

    def _list(self, rel: str) -> list[str]:
        proc = self._run_batch(f"ls -1 {_sftp_quote(self._path(rel))}")
        if proc.returncode != 0:
            return []
        names = (os.path.basename(line.strip().rstrip("/")) for line in proc.stdout.decode(errors="replace").split("\n")
                 if line.strip() and not line.startswith("sftp>"))
        return sorted({n for n in names if n and not n.startswith(".")})

    def _delete(self, rel: str) -> None:
        proc = self._run_batch(f"rm {_sftp_quote(self._path(rel))}")
        if proc.returncode != 0 and not self._missing(proc):
            raise self._error(proc)


class FunctionStore(Store):
    """A store whose transport is given by the functions of the
    environment file: the operations of its scheme in
    binary-store-transports, or the binary-store-get/put/list/delete
    functions."""

    def __init__(self, url: str, mode: str, driver, ops: dict[str, object] | None = None,
                 label: str = "binary-store-{op}"):
        super().__init__(url, mode)
        self.d = driver
        if ops is None:
            ops = {op: driver.envfile.hook(f"binary_store_{op}") for op in ("get", "put", "list", "delete")}
        self.overrides = {op: f for op, f in ops.items() if f is not None and op != "options"}
        self.label = label

    def _missing(self, op: str) -> StoreError:
        return StoreError(f"{self.url}: no function {self.label.format(op=op)} in the environment file")

    def _get(self, rel: str, dest: str) -> bool:
        raise self._missing("get")

    def _put(self, src: str, rel: str) -> None:
        raise self._missing("put")

    def _delete(self, rel: str) -> None:
        raise self._missing("delete")


def default_url(driver) -> str:
    return f"file://{driver.get('HOME')}/.cache/scbi/binaries"


def is_async(driver, url: str, setting: str = "") -> bool:
    """Whether the writes to a store are done in the background: the
    ``async`` of its entry in binary-stores, by default all the schemes
    but file; never with SCBI_BINARY_STORE_ASYNC=no."""
    if driver.get("SCBI_BINARY_STORE_ASYNC") == "no":
        return False
    if setting:
        return setting == "yes"
    return scheme_of(url) != "file"


def configured(driver) -> list[tuple[str, str, str]]:
    """The (url, mode, async) of the stores of the run (async: yes, no or
    "" for the default of the scheme)."""
    value = driver.get("SCBI_BINARY_STORE")
    run = driver.get("DO_BINARY_STORE")
    if run == "no" or value == "no":
        return []
    items: list[tuple[str, str, str]] = []
    if value:
        for item in words(value):
            items.append((item[len("ro:"):], "ro", "") if item.startswith("ro:") else (item, "rw", ""))
    elif getattr(driver.envfile, "binary_stores", None) is not None:
        items = [(*x, "")[:3] for x in driver.envfile.binary_stores]
    else:
        old = driver.get("SCBI_CACHE_DIR")
        if old == "no":
            items = []
        else:
            items = [(f"file://{old}" if old else default_url(driver), "rw", "")]
    extra = driver.get("BINARY_STORE_URL")
    if extra:
        items.insert(0, (extra, "rw", ""))
    return [(url, "ro" if run == "pull" else mode, a) for url, mode, a in items]


def make(url: str, mode: str, driver=None) -> Store | None:
    """The store of a URL, None when its transport is not supported."""
    scheme = scheme_of(url)
    envfile = getattr(driver, "envfile", None) if driver is not None else None
    entry = envfile.transport(scheme) if envfile is not None and hasattr(envfile, "transport") else None
    options = words(str(entry.get("options", ""))) if entry else []
    store: Store | None = None
    if scheme == "file":
        store = FileStore(url, mode)
    elif driver is None:
        return None
    elif scheme in ("http", "https"):
        store = HttpStore(url, mode, driver, options)
    elif scheme == "ssh":
        store = SshStore(url, mode, driver, options)
    elif scheme == "sftp":
        store = SftpStore(url, mode, driver, options)
    elif entry is not None:
        return FunctionStore(url, mode, driver, entry, label=f"transport {scheme}: {{op}}")
    elif driver.envfile.hook("binary_store_get") is not None:
        return FunctionStore(url, mode, driver)
    else:
        return None
    if entry:
        store.overrides = {op: f for op, f in entry.items() if op != "options"}
        store.label = f"transport {scheme}: {{op}}"
    return store


def stores(driver) -> list[Store]:
    """The stores of the run (the unsupported URLs reported once)."""
    cached = getattr(driver, "_binary_stores", None)
    if cached is not None:
        return cached
    out = []
    for url, mode, asynchronous in configured(driver):
        try:
            store = make(url, mode, driver)
        except StoreError as e:
            driver.log.ilog("build", f"warning: binary store {e}, not used")
            continue
        if store is None:
            driver.log.ilog("build", f"warning: binary store {url}: unsupported transport, not used")
            continue
        store.async_ = is_async(driver, url, asynchronous)
        out.append(store)
    driver._binary_stores = out
    return out
