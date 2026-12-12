"""The removal of the entries of the binary stores: scbi binary-store
--rm and --gc, and the size limit SCBI_BINARY_STORE_MAX_SIZE applied to
the writable stores at the end of a build (unless
SCBI_BINARY_STORE_AUTO_GC=no).

An entry is the files ``<key>.json``, ``<key>.tar.*`` and
``<key>.json.sig`` of ``<target>/<module>/``. Its last use is the time of
its JSON in a store recording it (file, ssh, sftp: updated when it is
installed), else its date. The least recently used entries are removed
first; the JSON first, so that a removed entry is never found half there.

The age is the default of --gc: the entries of a module superseded by a
new build are not used any more, while the ones of other configurations
(an /auto variant native for some users, built for others) still are; the
metadata cannot tell them apart, the use can.
"""

from __future__ import annotations

import calendar
import json
import math
import os
import re
import tempfile
import time
from dataclasses import dataclass, field

from scbi.binstore import stores

_UNITS = {"": 1, "K": 1 << 10, "M": 1 << 20, "G": 1 << 30, "T": 1 << 40}
_AGES = {"": 86400, "d": 86400, "h": 3600, "w": 7 * 86400}

#  --gc without --older-than nor SCBI_BINARY_STORE_MAX_AGE
DEFAULT_MAX_AGE = "30d"
#  the files of an entry without its JSON (an interrupted write) removed
#  by --gc after this time (a write may still be going on before)
ORPHAN_AGE = 86400.0


def parse_size(text: str) -> int:
    """A size: a number, possibly followed by K, M, G or T."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([KMGT]?)i?B?\s*", text, re.IGNORECASE)
    if not m:
        raise ValueError(f"{text!r}: not a size (e.g. 500M, 20G)")
    return int(float(m.group(1)) * _UNITS[m.group(2).upper()])


def parse_age(text: str) -> float:
    """An age in seconds: a number of days, or with h, d or w; ``never``:
    infinite."""
    if text.strip() == "never":
        return math.inf
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([dhw]?)\s*", text)
    if not m:
        raise ValueError(f"{text!r}: not an age (e.g. 30 or 30d, 12h, 4w, never)")
    return float(m.group(1)) * _AGES[m.group(2)]


@dataclass
class Entry:
    target: str
    module: str
    key: str
    files: list[str] = field(default_factory=list)
    size: int = 0
    last_used: float = 0.0
    meta: dict = field(default_factory=dict)
    #  last_used is the time of the last use (not the build date)
    use_known: bool = False
    #  why --gc removes it: "unused <N>d", "size", "orphan"
    reason: str = ""

    @property
    def json(self) -> str:
        return f"{self.target}/{self.module}/{self.key}.json"


def entry_date(meta: dict) -> float:
    try:
        return float(calendar.timegm(time.strptime(meta.get("date", ""), "%Y-%m-%dT%H:%M:%SZ")))
    except (ValueError, TypeError):
        return 0.0


def days(seconds: float) -> str:
    """An age in whole days, as displayed (``12d``)."""
    return f"{int(max(seconds, 0) // 86400)}d"


def _directories(store: stores.Store):
    """(target, module, names) of the directories of the entries."""
    for target in store.list(""):
        for module in store.list(target):
            yield target, module, store.list(f"{target}/{module}")


def entries(store: stores.Store) -> list[Entry]:
    """The entries of a store (all the targets and modules)."""
    out: list[Entry] = []
    with tempfile.TemporaryDirectory() as tmp:
        for target, module, names in _directories(store):
            for name in names:
                if not name.endswith(".json"):
                    continue
                key = name[:-len(".json")]
                e = Entry(target, module, key,
                          files=[n for n in names if n.startswith(key + ".") and n != name] + [name])
                path = os.path.join(tmp, "entry.json")
                try:
                    if store.get(e.json, path):
                        with open(path, encoding="utf-8") as f:
                            e.meta = json.load(f)
                except (OSError, ValueError, stores.StoreError):
                    pass
                e.size = int(e.meta.get("tarball", {}).get("size", 0))
                used = store.last_used(e.json)
                e.use_known = used is not None
                e.last_used = used if used is not None else entry_date(e.meta)
                out.append(e)
    return out


def orphans(store: stores.Store, now: float | None = None, age: float = ORPHAN_AGE) -> list[Entry]:
    """The files of the entries without their JSON (an interrupted write),
    not written for ``age`` seconds: never in a store not recording the
    time of its files (a write may be going on)."""
    now = time.time() if now is None else now
    out: list[Entry] = []
    for target, module, names in _directories(store):
        keys = {n[:-len(".json")] for n in names if n.endswith(".json")}
        groups: dict[str, list[str]] = {}
        for name in names:
            if name.startswith("."):
                #  a write going on (.put-*)
                continue
            k = name.split(".", 1)[0]
            if k not in keys:
                groups.setdefault(k, []).append(name)
        for k, files in sorted(groups.items()):
            times = [store.last_used(f"{target}/{module}/{n}") for n in files]
            if any(t is None for t in times):
                continue
            last = max(t for t in times if t is not None)
            if now - last > age:
                out.append(Entry(target, module, k, files=files, last_used=last, use_known=True,
                                 reason="orphan"))
    return out


def remove(store: stores.Store, entry: Entry) -> None:
    """The JSON first, then the other files of the entry."""
    store.delete(entry.json)
    for name in entry.files:
        if name != f"{entry.key}.json":
            store.delete(f"{entry.target}/{entry.module}/{name}")


def collect(store: stores.Store, max_size: int | None = None, older_than: float | None = None,
            now: float | None = None, age_unknown_use: bool = True,
            all_entries: list[Entry] | None = None) -> tuple[list[Entry], list[Entry]]:
    """The entries to remove (least recently used first, with their reason)
    so that none is older than ``older_than`` seconds and the store is not
    larger than ``max_size`` bytes: (removed, kept). ``age_unknown_use``
    False: the age does not apply to the entries whose use is not known
    (their build date only)."""
    now = time.time() if now is None else now
    if all_entries is None:
        all_entries = entries(store)
    removed, kept = [], []
    for e in sorted(all_entries, key=lambda e: e.last_used):
        if (older_than is not None and now - e.last_used > older_than
                and (e.use_known or age_unknown_use)):
            e.reason = f"unused {days(now - e.last_used)}"
            removed.append(e)
        else:
            kept.append(e)
    if max_size is not None:
        total = sum(e.size for e in kept)
        while kept and total > max_size:
            e = kept.pop(0)
            total -= e.size
            e.reason = "size"
            removed.append(e)
    return removed, kept


def auto(driver) -> None:
    """SCBI_BINARY_STORE_MAX_SIZE: the writable stores reduced to this size
    at the end of a build (a warning on a failure), unless
    SCBI_BINARY_STORE_AUTO_GC=no."""
    value = driver.get("SCBI_BINARY_STORE_MAX_SIZE")
    if not value or driver.get("SCBI_BINARY_STORE_AUTO_GC") == "no":
        return
    try:
        max_size = parse_size(value)
    except ValueError as e:
        driver.log.ilog("build", f"warning: SCBI_BINARY_STORE_MAX_SIZE: {e}")
        return
    from scbi.binstore import uploader

    busy = uploader.has_pending(driver)
    for store in stores.stores(driver):
        if not store.writable:
            continue
        if busy and getattr(store, "async_", False):
            #  not while entries are being written to it
            continue
        try:
            removed, _ = collect(store, max_size=max_size)
            for e in removed:
                remove(store, e)
        except stores.StoreError as e:
            driver.log.ilog("build", f"warning: binary store: {e}")
