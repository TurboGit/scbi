"""The binary store: keys (normalization) and relocation."""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from scbi.binstore import key, relocate


def _readlink(path) -> str:
    """The target of a link with / separators (Windows: \\)."""
    target = os.readlink(path)
    if sys.platform != "win32":
        return target
    #  an absolute target is read back as \\?\D:\x
    return target.removeprefix("\\\\?\\").replace("\\", "/")


class FakeDriver:
    envfile = None

    def __init__(self, **values):
        self.values = values

    def get(self, name):
        return self.values.get(name, "")


def _env(bdir):
    return {"PATH": "/usr/bin", "C_INCLUDE_PATH": f"{bdir}/lib1/x86_64-linux-gnu-default/install/include",
            "SCBI_BDIR": bdir, "SCBI_JOBS": "8", "SCBI_RUN_ID": "r1", "CFLAGS": "-O2"}


def test_normalize_sandbox_and_home():
    roots = [("/home/a/sbx", "<bdir>"), ("/home/a", "<home>")]
    assert key.normalize("/home/a/sbx/lib1/include:/home/a/.local/bin", roots) == \
        "<bdir>/lib1/include:<home>/.local/bin"
    #  /home/a/sbx2 is not in the sandbox /home/a/sbx
    assert key.normalize("/home/a/sbx2/x", roots) == "<home>/sbx2/x"


def test_same_key_in_two_sandboxes(tmp_path):
    keys = []
    for name in ("a", "b"):
        bdir = str(tmp_path / name)
        d = FakeDriver(SCBI_BDIR=bdir, HOME="/home/u", SCBI_JOBS="8" if name == "a" else "2")
        comps = key.components(d, "bid", {"lib1": "k1"}, _env(bdir))
        keys.append(key.keys(d, comps))
    #  the relocatable keys are the same, the bound ones differ
    assert keys[0][0] == keys[1][0]
    assert keys[0][1] != keys[1][1]


@pytest.mark.parametrize("change", [
    {"CFLAGS": "-O3"},                      # the environment
    {"depends": {"lib1": "k2"}},            # a dependency
])
def test_key_changes(tmp_path, change):
    d = FakeDriver(SCBI_BDIR=str(tmp_path), HOME="/home/u")
    env = _env(str(tmp_path))
    base = key.keys(d, key.components(d, "bid", {"lib1": "k1"}, env))[0]
    deps = change.pop("depends", {"lib1": "k1"})
    env.update(change)
    assert key.keys(d, key.components(d, "bid", deps, env))[0] != base


def test_ignored_variables(tmp_path):
    env = _env(str(tmp_path))
    d = FakeDriver(SCBI_BDIR=str(tmp_path), SCBI_BINARY_KEY_IGNORE="CFLAGS")
    base = key.keys(d, key.components(d, "bid", {}, env))[0]
    env["CFLAGS"] = "-O3"
    assert key.keys(d, key.components(d, "bid", {}, env))[0] == base


def _tree(tmp_path, origin):
    tree = tmp_path / "install"
    (tree / "lib" / "pkgconfig").mkdir(parents=True)
    (tree / "lib" / "pkgconfig" / "x.pc").write_text(f"prefix={origin}/x/install\nother={origin}2/y\n")
    (tree / "lib" / "libx.so.1").write_bytes(b"\x7fELF\0" + f"{origin}/x/install/lib".encode() + b"\0end\0")
    os.symlink(f"{origin}/x/install/lib/libx.so.1", tree / "lib" / "libx.so")
    (tree / "lib" / "__pycache__").mkdir()
    (tree / "lib" / "__pycache__" / "m.pyc").write_bytes(b"\0" + origin.encode())
    return str(tree)


def test_scan_and_relocate_shorter(tmp_path):
    tree = _tree(tmp_path, "/home/alice/sbx")
    files = relocate.scan(tree, ["/home/alice/sbx"])
    assert {f["path"]: f["kind"] for f in files} == {
        "lib/libx.so": "link", "lib/libx.so.1": "binary", "lib/pkgconfig/x.pc": "text"}
    assert relocate.relocatable(files)
    mapping = [("/home/alice/sbx", "/b/s")]
    relocate.relocate(tree, files, mapping)
    assert relocate.remaining(tree, files, mapping) == []
    assert Path(tree, "lib/pkgconfig/x.pc").read_text(encoding="utf-8") == \
        "prefix=/b/s/x/install\nother=/home/alice/sbx2/y\n"
    data = Path(tree, "lib/libx.so.1").read_bytes()
    #  same size, the C string padded, the next string unchanged
    assert len(data) == len(b"\x7fELF\0/home/alice/sbx/x/install/lib\0end\0")
    assert data.startswith(b"\x7fELF\0/b/s/x/install/lib\0") and data.endswith(b"\0end\0")
    assert _readlink(os.path.join(tree, "lib/libx.so")) == "/b/s/x/install/lib/libx.so.1"


def test_relocate_longer_binary(tmp_path):
    tree = _tree(tmp_path, "/s")
    files = relocate.scan(tree, ["/s"])
    with pytest.raises(relocate.RelocationError):
        relocate.relocate(tree, files, [("/s", "/a/much/longer/sandbox")])


def test_not_relocatable(tmp_path):
    tree = tmp_path / "install"
    tree.mkdir()
    #  the path is not in a C string (no NUL after it)
    (tree / "data.bin").write_bytes(b"\0\0/home/a/sbx/x")
    files = relocate.scan(str(tree), ["/home/a/sbx"])
    assert files == [{"path": "data.bin", "kind": "other"}]
    assert not relocate.relocatable(files)


def test_env_file_binary_stores(tmp_path):
    from pathlib import Path

    from scbi import envyaml

    path = Path(tmp_path / ".env.yaml")
    assert envyaml._binary_stores(path, ["file://$H/a", {"url": "https://x/s", "mode": "ro"},
                                         {"url": "ssh://h/s", "async": False}, {"url": "f", "async": "yes"}],
                                  {"H": "/h"}) == [
        ("file:///h/a", "rw", ""), ("https://x/s", "ro", ""), ("ssh://h/s", "rw", "no"), ("f", "rw", "yes")]
    for bad in ("file:///a", [{"url": "x", "mode": "rx"}], [{"mode": "ro"}], [{"url": "x", "async": "maybe"}]):
        with pytest.raises(envyaml.EnvFileError):
            envyaml._binary_stores(path, bad, {})


@pytest.mark.skipif(not (shutil.which("gcc") and shutil.which("patchelf")), reason="needs gcc and patchelf")
def test_relocate_longer_rpath_patchelf(tmp_path):
    import subprocess

    origin = "/s/b"
    tree = tmp_path / "install"
    (tree / "bin").mkdir(parents=True)
    src = tmp_path / "m.c"
    src.write_text("int main(void){return 0;}\n")
    exe = tree / "bin" / "m"
    subprocess.run(["gcc", "-o", str(exe), str(src), f"-Wl,-rpath,{origin}/lib1/install/lib"], check=True)
    files = relocate.scan(str(tree), [origin])
    assert files == [{"path": "bin/m", "kind": "binary"}]
    longer = "/a/much/longer/sandbox"
    #  without patchelf: refused; with it: the RPATH set
    with pytest.raises(relocate.RelocationError):
        relocate.relocate(str(tree), files, [(origin, longer)])
    relocate.relocate(str(tree), files, [(origin, longer)], patchelf=shutil.which("patchelf"))
    rpath = subprocess.run(["patchelf", "--print-rpath", str(exe)], capture_output=True, text=True).stdout.strip()
    assert rpath == f"{longer}/lib1/install/lib"
    assert relocate.remaining(str(tree), files, [(origin, longer)]) == []
    assert subprocess.run([str(exe)]).returncode == 0


# ------------------------------------------------------------- transports


class TransportDriver:
    """A driver for the stores: which() finds the programs of ``bindir``
    first."""

    def __init__(self, bindir, envfile=None, **values):
        self.bindir = bindir
        self.values = values
        self.envfile = envfile

    def get(self, name):
        return self.values.get(name, "")

    def which(self, prog):
        path = os.path.join(self.bindir, prog)
        return path if os.path.exists(path) else shutil.which(prog)

    def base_env(self):
        return dict(os.environ)


def _script(path, text):
    path.write_text(text)
    path.chmod(0o755)


def _fake_ssh(bindir, log):
    """ssh running the command locally (the arguments logged)."""
    _script(bindir / "ssh", f"""#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
with open({str(log)!r}, "a") as f:
    f.write(" ".join(args) + "\\n")
i = args.index("--")
os.execvp("sh", ["sh", "-c", " ".join(args[i + 2:])])
""")


SFTP_SERVER = next((p for p in ("/usr/lib/openssh/sftp-server", "/usr/libexec/openssh/sftp-server",
                                "/usr/libexec/sftp-server", "/usr/lib/ssh/sftp-server") if os.path.exists(p)), None)


def _fake_sftp(bindir, log):
    """sftp talking to a local sftp-server (sftp -D)."""
    _script(bindir / "sftp", f"""#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
with open({str(log)!r}, "a") as f:
    f.write(" ".join(args) + "\\n")
sftp = "/usr/bin/sftp" if os.path.exists("/usr/bin/sftp") else "sftp"
os.execvp(sftp, [sftp, "-q", "-b", "-", "-D", {SFTP_SERVER!r}])
""")


def test_parse_ssh_url():
    from scbi.binstore.stores import StoreError, parse_ssh_url

    assert parse_ssh_url("ssh://host/srv/scbi/") == ("", "host", "", "/srv/scbi")
    assert parse_ssh_url("ssh://me@host:2222/srv") == ("me", "host", "2222", "/srv")
    assert parse_ssh_url("sftp://host/~/scbi") == ("", "host", "", "~/scbi")
    assert parse_ssh_url("ssh://[::1]:22/x") == ("", "::1", "22", "/x")
    for bad in ("ssh://-oProxyCommand=x/a", "ssh:///a", "ssh://-u@h/a"):
        with pytest.raises(StoreError):
            parse_ssh_url(bad)


def _exercise(store, tmp_path):
    src = tmp_path / "src.json"
    src.write_text("{}\n")
    dest = str(tmp_path / "dest")
    assert not store.get("t/m/k.json", dest)
    assert not os.path.exists(dest)
    store.put(str(src), "t/m/k.json")
    store.put(str(src), "t/m/k.json")  # replaced
    assert store.get("t/m/k.json", dest)
    assert Path(dest).read_text(encoding="utf-8") == "{}\n"
    assert store.list("t/m") == ["k.json"]
    assert store.list("") == ["t"]
    assert store.list("nope") == []
    store.delete("t/m/k.json")
    store.delete("t/m/k.json")  # not there: nothing
    assert store.list("t/m") == []


@pytest.mark.skipif(sys.platform == "win32", reason="a local path as the path of an ssh:// URL")
def test_ssh_store(tmp_path):
    from scbi.binstore import stores

    bindir, log, root = tmp_path / "bin", tmp_path / "ssh.log", tmp_path / "remote dir"
    bindir.mkdir()
    _fake_ssh(bindir, log)
    d = TransportDriver(str(bindir), SCBI_BINARY_STORE_SSH_OPTIONS="-o ConnectTimeout=5")
    store = stores.make(f"ssh://me@host:2222{root}", "rw", d)
    assert isinstance(store, stores.SshStore)
    _exercise(store, tmp_path)
    store.put(str(tmp_path / "src.json"), "t/m/k.json")
    #  no permission bits on Windows
    assert sys.platform == "win32" or oct(os.stat(root / "t/m/k.json").st_mode & 0o777) == "0o664"
    assert store.last_used("t/m/k.json") == int(os.stat(root / "t/m/k.json").st_mtime)
    assert store.last_used("t/m/none") is None
    #  the URL's port, then the user's options, then BatchMode
    first = log.read_text().split("\n")[0].split()
    assert first[:2] == ["-p", "2222"]
    assert first.index("ConnectTimeout=5") < first.index("BatchMode=yes")
    assert first[first.index("--") + 1] == "me@host"


@pytest.mark.skipif(SFTP_SERVER is None or not shutil.which("sftp"), reason="needs sftp and sftp-server")
def test_sftp_store(tmp_path):
    from scbi.binstore import stores

    bindir, log, root = tmp_path / "bin", tmp_path / "sftp.log", tmp_path / "remote"
    bindir.mkdir()
    _fake_sftp(bindir, log)
    store = stores.make(f"sftp://host{root}", "rw", TransportDriver(str(bindir)))
    assert isinstance(store, stores.SftpStore)
    _exercise(store, tmp_path)
    store.put(str(tmp_path / "src.json"), "t/m/k.json")
    assert sorted(os.listdir(root / "t/m")) == ["k.json"]  # no temporary file left
    assert store.last_used("t/m/k.json") is None


def _envfile(tmp_path, text, name=".env.yaml"):
    from scbi import envyaml

    path = tmp_path / name
    path.write_text(text)
    env = envyaml.read(path, {"D": str(tmp_path)})
    envyaml._make_hooks(env)
    return env


def test_transports(tmp_path):
    from types import SimpleNamespace

    from scbi.bashenv import ShellVars
    from scbi.binstore import stores
    from scbi.plan import PlanState

    env = _envfile(tmp_path, r"""
binary-store-transports:
  cp:
    get:
      params: [URL, PATH, DEST]
      run: |-
        SRC = ${URL#cp://}/$PATH
        if is-file($SRC):
            cp $SRC $DEST
        else:
            return 1
    put:
      params: [URL, FILE, PATH]
      run: |-
        DST = ${URL#cp://}/$PATH
        mkdir -p $(dirname $DST)
        cp $FILE $DST
    list: {params: [URL, DIR], run: "ls ${URL#cp://}/$DIR"}
    delete: {params: [URL, PATH], run: "rm -f ${URL#cp://}/$PATH"}
  file:
    get:
      params: [URL, PATH, DEST]
      run: return 1
  https:
    options: --cacert $D/ca.pem
""")
    d = TransportDriver(str(tmp_path), envfile=env)
    env.bind(SimpleNamespace(sv=ShellVars({"PATH": os.environ["PATH"]}, {"PATH"}), plan=PlanState({}),
                             get=lambda n: ""))
    store = stores.make(f"cp://{tmp_path}/cp", "rw", d)
    assert isinstance(store, stores.FunctionStore)
    _exercise(store, tmp_path)
    #  file: get replaced (never found), put built in
    fstore = stores.make(f"file://{tmp_path}/f", "rw", d)
    assert isinstance(fstore, stores.FileStore)
    fstore.put(str(tmp_path / "src.json"), "a/b.json")
    assert os.path.isfile(tmp_path / "f/a/b.json")
    assert not fstore.get("a/b.json", str(tmp_path / "x"))
    assert fstore.list("a") == ["b.json"]
    hstore = stores.make("https://h/s", "ro", d)
    assert isinstance(hstore, stores.HttpStore) and hstore.options == ["--cacert", f"{tmp_path}/ca.pem"]
    #  an unknown scheme without the unscoped functions
    assert stores.make("gs://b/s", "rw", d) is None


@pytest.mark.parametrize("text, message", [
    ("s3: {get: {run: x}}", "s3: put expected"),
    ("file: {options: -k}", "file: unknown options"),
    ("ssh: {copy: {run: x}}", "ssh: unknown copy"),
    ("S3: {get: x, put: x}", "'S3' is not a URL scheme"),
    ("s3: {get: x, put: x, options: y}", "s3: unknown options"),
    ("- s3", "must be a mapping"),
])
def test_transports_errors(tmp_path, text, message):
    from scbi import envyaml

    with pytest.raises(envyaml.EnvFileError, match=message):
        _envfile(tmp_path, "binary-store-transports:\n" + "\n".join("  " + x for x in text.split("\n")) + "\n")


def test_transports_inherit(tmp_path):
    _envfile(tmp_path, "binary-store-transports:\n  s3: {get: a, put: b}\n  gs: {get: a, put: b}\n",
             ".env-shared.yaml")
    env = _envfile(tmp_path, "inherit: [shared]\nbinary-store-transports:\n  s3: {get: c, put: d, list: e}\n")
    assert sorted(env.transports) == ["gs", "s3"]
    assert sorted(env.transports["s3"]) == ["get", "list", "put"]
    assert env.transports["s3"]["get"].script == "c"


# ------------------------------------------------------------- uploader


def test_is_async():
    from scbi.binstore import stores

    d = FakeDriver()
    assert not stores.is_async(d, "file:///a") and not stores.is_async(d, "/a")
    assert stores.is_async(d, "ssh://h/a") and stores.is_async(d, "s3://b/a")
    assert stores.is_async(d, "file:///a", "yes") and not stores.is_async(d, "ssh://h/a", "no")
    assert not stores.is_async(FakeDriver(SCBI_BINARY_STORE_ASYNC="no"), "ssh://h/a", "yes")


def _queued(tmp_path, d, urls, key="k" * 64):
    from scbi.binstore import uploader

    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    tarball, jpath = work / f"{key}.tar.zst", work / f"put-{key}.json"
    tarball.write_bytes(b"tar")
    meta = {"key": key, "kind": "relocatable", "tarball": {"compression": "zst"}, "origin": {}}
    jpath.write_text(json.dumps(meta))
    return uploader.enqueue(d, "m", meta, str(tarball), str(jpath), "", urls)


def test_uploader_enqueue_and_drain(tmp_path):
    from scbi.binstore import uploader

    d = FakeDriver(SCBI_BDIR=str(tmp_path / "bdir"), SCBI_TARGET="t", SCBI_BINARY_STORE_PUSH_ATTEMPTS="2")
    entry = _queued(tmp_path, d, [f"file://{tmp_path}/s1", f"file://{tmp_path}/s2"])
    assert entry.parent.name == "new"
    assert sorted(os.listdir(entry)) == ["job.json", f"{'k' * 64}.json", f"{'k' * 64}.tar.zst"]
    job = json.loads((entry / "job.json").read_text())
    assert job["urls"] == [f"file://{tmp_path}/s1", f"file://{tmp_path}/s2"] and job["size"] == 3
    assert uploader.has_pending(d)
    assert uploader.drain(d, daemon=False) == 0
    for s in ("s1", "s2"):
        assert sorted(os.listdir(tmp_path / s / "t/m")) == [f"{'k' * 64}.json", f"{'k' * 64}.tar.zst"]
    assert not uploader.has_pending(d) and not any(uploader.pending(d).values())


def test_uploader_failure_and_recovery(tmp_path):
    from scbi.binstore import uploader

    d = FakeDriver(SCBI_BDIR=str(tmp_path / "bdir"), SCBI_TARGET="t", SCBI_BINARY_STORE_PUSH_ATTEMPTS="2")
    #  a store not writable (a file where its directory should be)
    (tmp_path / "bad").write_text("")
    _queued(tmp_path, d, [f"file://{tmp_path}/ok", f"file://{tmp_path}/bad"])
    assert uploader.drain(d, daemon=False) == 1
    [(entry, job)] = uploader.pending(d)["new"]
    assert job["urls"] == [f"file://{tmp_path}/bad"] and job["attempts"] == 1 and job["error"]
    assert os.path.isdir(tmp_path / "ok/t/m")
    #  the last attempt: failed/
    assert uploader.drain(d, daemon=False) == 1
    assert [j["attempts"] for _, j in uploader.pending(d)["failed"]] == [2]
    #  queued again, the store fixed
    (tmp_path / "bad").unlink()
    assert uploader.retry_failed(d) == 1
    assert uploader.drain(d, daemon=False) == 0
    assert os.path.isdir(tmp_path / "bad/t/m")
    #  an entry left in inflight/ by an uploader interrupted: done again
    entry = _queued(tmp_path, d, [f"file://{tmp_path}/s3"], key="j" * 64)
    (entry.parent.parent / "inflight").mkdir(exist_ok=True)
    os.replace(entry, entry.parent.parent / "inflight" / entry.name)
    assert uploader.drain(d, daemon=False) == 0
    assert os.path.isdir(tmp_path / "s3/t/m")


def test_uploader_lock(tmp_path):
    from scbi.binstore import uploader

    d = FakeDriver(SCBI_BDIR=str(tmp_path / "bdir"))
    assert not uploader.is_running(d)
    held = uploader._lock(uploader.spool_dir(d), wait=False)
    try:
        assert uploader.is_running(d)
        #  the daemon gives up at once when another one runs
        assert uploader.drain(d, daemon=True) == 0
    finally:
        uploader._unlock(held)
    assert not uploader.is_running(d)


def test_configured_stores():
    from types import SimpleNamespace

    from scbi.binstore import stores

    def conf(defined=None, **values):
        d = FakeDriver(HOME="/h", **values)
        d.envfile = SimpleNamespace(binary_stores=defined)
        return stores.configured(d)

    local = ("file:///h/.cache/scbi/binaries", "rw", "")
    team = [("file:///t", "rw", ""), ("ssh://h/s", "ro", "yes")]
    #  none without --binary-store, binary-stores defined or not
    assert conf() == [] and conf(team) == []
    #  --binary-store: the binary-stores of the environment file, or the
    #  built-in local store
    assert conf(team, DO_BINARY_STORE="yes") == team
    assert conf(DO_BINARY_STORE="yes") == [local]
    assert conf([], DO_BINARY_STORE="yes") == []
    #  pull: used, read only; no: none
    assert conf(DO_BINARY_STORE="pull") == [(local[0], "ro", "")]
    assert conf(team, DO_BINARY_STORE="pull") == [("file:///t", "ro", ""), ("ssh://h/s", "ro", "yes")]
    assert conf(team, DO_BINARY_STORE="no") == []
    #  the former variables are not read
    assert conf(DO_BINARY_STORE="yes", SCBI_BINARY_STORE="file:///x", SCBI_CACHE_DIR="/c") == [local]


#  --gc: the age, the size, the orphans

DAY = 86400.0


def _gc_store(tmp_path, now):
    """A file store: entries (module, size, days since the last use) and
    files without their JSON."""
    from scbi.binstore import stores

    root = tmp_path / "store"
    for module, size, age in (("old", 100, 40), ("mid", 300, 10), ("new", 200, 1)):
        d = root / "t" / module
        d.mkdir(parents=True)
        (d / f"k{module}.json").write_text(json.dumps({"tarball": {"size": size}, "date": "2020-01-01T00:00:00Z"}))
        (d / f"k{module}.tar.xz").write_text("x")
        os.utime(d / f"k{module}.json", (now - age * DAY, now - age * DAY))
    d = root / "t" / "old"
    for name, age in (("korphan.tar.xz", 2), ("korphan.json.sig", 2), ("krecent.tar.xz", 0.5), (".put-x", 5)):
        (d / name).write_text("x")
        os.utime(d / name, (now - age * DAY, now - age * DAY))
    return stores.FileStore(f"file://{root}")


def test_gc_age_and_size(tmp_path):
    from scbi.binstore import gc

    now = 1.8e9
    store = _gc_store(tmp_path, now)
    removed, kept = gc.collect(store, older_than=gc.parse_age(gc.DEFAULT_MAX_AGE), now=now)
    assert [(e.module, e.reason) for e in removed] == [("old", "unused 40d")]
    assert [e.module for e in kept] == ["mid", "new"]
    #  then the least recently used beyond the size
    removed, kept = gc.collect(store, older_than=30 * DAY, max_size=250, now=now)
    assert [(e.module, e.reason) for e in removed] == [("old", "unused 40d"), ("mid", "size")]
    #  never: the size only
    removed, _ = gc.collect(store, older_than=gc.parse_age("never"), max_size=500, now=now)
    assert [(e.module, e.reason) for e in removed] == [("old", "size")]


def test_gc_unknown_use(tmp_path):
    """A store not recording the use: the build date, by age only when
    asked for."""
    from scbi.binstore import gc

    now = 1.8e9
    store = _gc_store(tmp_path, now)
    store.last_used = lambda rel: None
    removed, _ = gc.collect(store, older_than=30 * DAY, now=now, age_unknown_use=False)
    assert removed == []
    removed, _ = gc.collect(store, older_than=30 * DAY, now=now)
    assert len(removed) == 3
    assert gc.orphans(store, now=now) == []


def test_gc_orphans(tmp_path):
    from scbi.binstore import gc

    now = 1.8e9
    store = _gc_store(tmp_path, now)
    found = gc.orphans(store, now=now)
    assert [(e.module, e.key, sorted(e.files), e.reason) for e in found] == \
        [("old", "korphan", ["korphan.json.sig", "korphan.tar.xz"], "orphan")]
    gc.remove(store, found[0])
    assert sorted(os.listdir(tmp_path / "store/t/old")) == [".put-x", "kold.json", "kold.tar.xz", "krecent.tar.xz"]


def test_gc_parse_age():
    from scbi.binstore import gc

    assert gc.parse_age("30") == 30 * DAY
    assert gc.parse_age("12h") == 12 * 3600
    assert gc.parse_age("never") == float("inf")
    assert gc.days(45.5 * DAY) == "45d"
    with pytest.raises(ValueError):
        gc.parse_age("soon")
