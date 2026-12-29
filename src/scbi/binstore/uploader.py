"""The asynchronous writes to the binary stores.

The writes to the asynchronous stores (scbi.binstore.stores.is_async: by
default all the schemes but file) are queued in a spool, in the sandbox,
and sent by an uploader running in the background: the build does not
wait for the network.

The spool, ``$SCBI_BDIR/.binstore-spool``:

- ``new/<entry>/``: the writes to do; ``inflight/<entry>/``: the ones
  being done; ``failed/<entry>/``: the ones which failed
  SCBI_BINARY_STORE_PUSH_ATTEMPTS times (5);
- an entry holds the files of a binary store entry (the tarball, the
  metadata and its signature) and ``job.json``: the module, the target,
  the key, the URLs of the stores still to write, the number of attempts,
  the time of the next one and the last error.

The uploader is ``scbi binary-store --push --daemon``, started by the run
(with its environment file, build and plug-ins directories), detached: it
goes on after the end of the run. It holds the lock ``.lock`` of the
spool (one uploader per sandbox), writes the entries in order (a failed
one again after 30 s, 2 min, 10 min...) and ends when the spool is empty
(after SCBI_BINARY_STORE_PUSH_GRACE seconds, 10: the modules being built
may queue more). Its messages are in
``$SCBI_LOGS/<day>/binary-store-push.log``. ``scbi binary-store --push``
writes the entries in the foreground (each one once), ``--pending``
lists them.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows Python
    fcntl = None  # type: ignore[assignment]
    import msvcrt

SPOOL = ".binstore-spool"
JOB = "job.json"
#  the delays between the attempts of an entry (the last one repeated)
DELAYS = (30, 120, 600)


def spool_dir(driver) -> Path:
    return Path(driver.get("SCBI_BDIR")) / SPOOL


def _entries(base: Path, state: str) -> list[Path]:
    try:
        return sorted(p for p in (base / state).iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        return []


def _read_job(entry: Path) -> dict:
    with open(entry / JOB, encoding="utf-8") as f:
        return json.load(f)


def _write_job(entry: Path, job: dict) -> None:
    tmp = entry / f".{JOB}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(job, f, indent=1, sort_keys=True)
    os.replace(tmp, entry / JOB)


def _int(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- queue


def enqueue(driver, module: str, meta: dict, tarball: str, jpath: str, sig: str, urls: list[str]) -> Path:
    """Queues the writes of an entry (its files linked or copied into the
    spool); the entry is complete when it is in new/."""
    base = spool_dir(driver)
    key = meta["key"]
    name = f"{int(time.time() * 1000):013d}-{module}-{key[:16]}-{os.getpid()}"
    tmp = base / "tmp" / name
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        tname = f"{key}.tar.{meta['tarball']['compression']}"
        for src, dst in ((tarball, tname), (jpath, f"{key}.json"), (sig, f"{key}.json.sig")):
            if not src:
                continue
            try:
                os.link(src, tmp / dst)
            except OSError:
                shutil.copyfile(src, tmp / dst)
        _write_job(tmp, {
            "module": module, "target": driver.get("SCBI_TARGET"), "key": key, "tarball": tname,
            "signed": bool(sig), "urls": list(urls), "attempts": 0, "next": 0, "error": "",
            "created": int(time.time()), "size": os.path.getsize(tmp / tname),
        })
        (base / "new").mkdir(parents=True, exist_ok=True)
        os.replace(tmp, base / "new" / name)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return base / "new" / name


def pending(driver) -> dict[str, list[tuple[Path, dict]]]:
    """The entries of the spool by state (new, inflight, failed)."""
    base = spool_dir(driver)
    out: dict[str, list[tuple[Path, dict]]] = {}
    for state in ("new", "inflight", "failed"):
        out[state] = []
        for entry in _entries(base, state):
            try:
                out[state].append((entry, _read_job(entry)))
            except (OSError, ValueError):
                continue
    return out


def has_pending(driver) -> bool:
    base = spool_dir(driver)
    return bool(_entries(base, "new") or _entries(base, "inflight"))


# ----------------------------------------------------------------- lock


def _lock(base: Path, wait: bool):
    """The lock of the spool (an open file), None when it is held by
    another process (``wait``: blocks until it is free)."""
    base.mkdir(parents=True, exist_ok=True)
    f = open(base / ".lock", "a", encoding="utf-8", newline="\n")  # noqa: SIM115
    try:
        if fcntl is not None:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        else:
            #  the first byte of the file (msvcrt.LK_LOCK retries for 10 s
            #  only: loop for wait)
            f.seek(0)
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if not wait:
                        raise
                    time.sleep(0.1)
    except OSError:
        f.close()
        return None
    return f


def _unlock(f) -> None:
    with contextlib.suppress(OSError):
        if fcntl is not None:
            fcntl.flock(f, fcntl.LOCK_UN)
        else:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    f.close()


def is_running(driver) -> bool:
    f = _lock(spool_dir(driver), wait=False)
    if f is None:
        return True
    _unlock(f)
    return False


def ensure_running(driver) -> None:
    """Starts the uploader when entries are queued and none runs."""
    if not _entries(spool_dir(driver), "new") or is_running(driver):
        return
    import scbi
    from scbi import parallel

    env = dict(driver.environ)
    #  a run of its own, not a worker of a parallel build
    for k in ("SCBI_TEST_PROGRESS", "SCBI_NESTED", "SCBI_PURGE_MODULES", "SCBI_FORCE_MODULES",
              "SCBI_KEEP_MODULES", parallel.WORKER_ENV, parallel.STATE_ENV, parallel.SLOTS_ENV):
        env.pop(k, None)
    pkg = str(Path(scbi.__file__).resolve().parent.parent)
    env["PYTHONPATH"] = pkg + (f"{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else "")
    env["PYTHONUNBUFFERED"] = "1"
    args = [sys.executable, "-m", "scbi", "binary-store", "--push", "--daemon",
            f"--build-dir={driver.get('SCBI_BDIR')}", f"--plugins={driver.get('SCBI_PLUGINS')}"]
    if driver.get("ENV_NAME"):
        args.append(f"--env={driver.get('ENV_NAME')}")
    logdir = Path(driver.get("SCBI_LOGS") or spool_dir(driver)) / (driver.get("TODAY") or "")
    logdir.mkdir(parents=True, exist_ok=True)
    with open(logdir / "binary-store-push.log", "a", encoding="utf-8", newline="\n") as log:
        subprocess.Popen(args, cwd=getattr(driver, "start_cwd", None) or os.getcwd(), env=env,
                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                         start_new_session=True)


# ---------------------------------------------------------------- drain


def _say(text: str) -> None:
    print(f"{time.strftime('%Y/%m/%d %H:%M:%S')} : {text}", flush=True)


def _push(driver, entry: Path, job: dict) -> tuple[list[str], str]:
    """Writes an entry to its stores; the URLs not written and the last
    error."""
    from scbi.binstore import flow, stores

    with open(entry / f"{job['key']}.json", encoding="utf-8") as f:
        meta = json.load(f)
    files = {"tarball": str(entry / job["tarball"]), "json": str(entry / f"{job['key']}.json"),
             "sig": str(entry / f"{job['key']}.json.sig") if job.get("signed") else ""}
    left, error = [], ""
    for url in job["urls"]:
        start = time.monotonic()
        try:
            store = stores.make(url, "rw", driver)
            if store is None:
                raise stores.StoreError(f"{url}: unsupported transport")
            if flow.better(driver, store, job["target"], job["module"], meta, str(entry)):
                flow.put_entry(store, job["target"], job["module"], meta, files)
                _say(f"{job['module']}: {url}: {job['key'][:16]} written "
                     f"({job.get('size', 0) // 1024} KiB, {time.monotonic() - start:.1f}s)")
            else:
                _say(f"{job['module']}: {url}: {job['key'][:16]} already there")
        except stores.StoreError as e:
            left.append(url)
            error = str(e)
            _say(f"{job['module']}: warning: binary store: {e}")
    return left, error


def _process(driver, base: Path, entry: Path, attempts_max: int) -> bool:
    """One attempt on an entry (moved to inflight/ meanwhile); True when
    it is done."""
    inflight = base / "inflight" / entry.name
    inflight.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(entry, inflight)
        job = _read_job(inflight)
    except (OSError, ValueError):
        return False
    left, error = _push(driver, inflight, job)
    if not left:
        shutil.rmtree(inflight, ignore_errors=True)
        return True
    job["urls"] = left
    job["attempts"] = job.get("attempts", 0) + 1
    job["error"] = error
    job["next"] = int(time.time()) + DELAYS[min(job["attempts"], len(DELAYS)) - 1]
    _write_job(inflight, job)
    state = "failed" if job["attempts"] >= attempts_max else "new"
    (base / state).mkdir(parents=True, exist_ok=True)
    os.replace(inflight, base / state / entry.name)
    if state == "failed":
        _say(f"{job['module']}: warning: binary store: {job['key'][:16]} not written after "
             f"{job['attempts']} attempt(s), in {base / state / entry.name}")
    return False


def retry_failed(driver) -> int:
    """The failed entries queued again; their number."""
    base = spool_dir(driver)
    n = 0
    for entry in _entries(base, "failed"):
        with contextlib.suppress(OSError, ValueError):
            job = _read_job(entry)
            job.update(attempts=0, next=0)
            _write_job(entry, job)
            (base / "new").mkdir(parents=True, exist_ok=True)
            os.replace(entry, base / "new" / entry.name)
            n += 1
    return n


def drain(driver, daemon: bool) -> int:
    """Writes the queued entries. In the background (``daemon``): until
    the spool is empty, the failed writes retried later; in the foreground:
    each entry once, after the uploader running (waited for). 1 when
    entries are left."""
    base = spool_dir(driver)
    lock = _lock(base, wait=not daemon)
    if lock is None:
        return 0  # another uploader runs
    attempts_max = max(1, _int(driver.get("SCBI_BINARY_STORE_PUSH_ATTEMPTS"), 5))
    grace = max(0, _int(driver.get("SCBI_BINARY_STORE_PUSH_GRACE"), 10))
    try:
        #  an uploader interrupted: its entries done again
        for entry in _entries(base, "inflight"):
            with contextlib.suppress(OSError):
                os.replace(entry, base / "new" / entry.name)
        if not daemon:
            for entry in _entries(base, "new"):
                _process(driver, base, entry, attempts_max)
            return 1 if _entries(base, "new") or _entries(base, "failed") else 0
        while True:
            now = time.time()
            ready, waiting = [], []
            for entry in _entries(base, "new"):
                try:
                    (ready if _read_job(entry).get("next", 0) <= now else waiting).append(entry)
                except (OSError, ValueError):
                    continue
            if ready:
                _process(driver, base, ready[0], attempts_max)
                continue
            if waiting:
                time.sleep(1)
                continue
            #  empty: the modules being built may queue more
            end = time.monotonic() + grace
            while time.monotonic() < end and not _entries(base, "new"):
                time.sleep(0.5)
            if _entries(base, "new"):
                continue
            #  released, then checked again: an entry queued while the lock
            #  was held, by a run which saw it held, is not left behind
            _unlock(lock)
            lock = None
            if not _entries(base, "new"):
                return 0
            lock = _lock(base, wait=False)
            if lock is None:
                return 0
    finally:
        if lock is not None:
            _unlock(lock)
