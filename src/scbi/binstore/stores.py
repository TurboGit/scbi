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
- the ``binary-store-transports`` of the environment file, by scheme: the
  functions get, put, list, delete of the scheme. For a built-in scheme
  they replace the built-in operations, one by one, and ``options`` adds
  arguments to its command (curl);
- another scheme: the functions binary-store-get URL PATH DEST,
  binary-store-put URL FILE PATH, binary-store-list URL DIR and
  binary-store-delete URL PATH of the environment file.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import tempfile

from scbi.bashcompat import words

#  the schemes with a built-in transport (a path is file)
BUILTIN_SCHEMES = ("file", "http", "https")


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


def configured(driver) -> list[tuple[str, str]]:
    """The (url, mode) of the stores of the run."""
    value = driver.get("SCBI_BINARY_STORE")
    run = driver.get("DO_BINARY_STORE")
    if run == "no" or value == "no":
        return []
    items: list[tuple[str, str]] = []
    if value:
        for item in words(value):
            items.append((item[len("ro:"):], "ro") if item.startswith("ro:") else (item, "rw"))
    elif getattr(driver.envfile, "binary_stores", None) is not None:
        items = list(driver.envfile.binary_stores)
    else:
        old = driver.get("SCBI_CACHE_DIR")
        if old == "no":
            items = []
        else:
            items = [(f"file://{old}" if old else default_url(driver), "rw")]
    extra = driver.get("BINARY_STORE_URL")
    if extra:
        items.insert(0, (extra, "rw"))
    return [(url, "ro" if run == "pull" else mode) for url, mode in items]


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
    for url, mode in configured(driver):
        store = make(url, mode, driver)
        if store is None:
            driver.log.ilog("build", f"warning: binary store {url}: unsupported transport, not used")
            continue
        out.append(store)
    driver._binary_stores = out
    return out
