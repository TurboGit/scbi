"""scbi binary-store: the binary stores (scbi.binstore).

scbi binary-store --show-key [modules]   the binary keys of the modules
of the build and the stores
having them
scbi binary-store --list [--older-than=D] [modules]
the entries of the stores
scbi binary-store --explain <module>     why the entries of the stores
do not match the last build
scbi binary-store --gc [--max-size=S] [--older-than=D] [--dry-run]
remove the entries of the
writable stores not used for 30
days, the least recently used
beyond a size, the orphan files
scbi binary-store --rm <key>...          remove entries (a key prefix of
at least 8 characters)
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import time

from scbi.getopt import error_text, getopt

USAGE = """
SCBI-BINARY-STORE {version}

{argv0} binary-store [options] [plug-in...]

Inspects and maintains the binary stores. A binary store keeps the
installations of the modules built with --binary-store, for another build
of the same module to install them instead of building again. An entry is
found by its binary key, computed from what the build depends on (sources,
plug-in, dependencies, environment, OS...).

This command displays the keys of the modules and the entries of the
stores, explains why a module is built instead of installed from a store,
removes the old entries and handles the writes still queued. The stores
are the binary-stores of the environment file, or the built-in local one.

Options:

   -h | --help             this help message
      | --binary-store:pull|:no  the stores read only, or none (the stores
                           are used by this sub-command without --binary-store)
      | --show-key         binary keys of the modules and the stores having them
      | --list             entries of the stores (of the modules given), with
                           the days since their last use
      | --explain          what differs between the last build and the entries
      | --gc               remove from the writable stores the entries not used
                           for 30 days, the least recently used beyond
                           SCBI_BINARY_STORE_MAX_SIZE, the orphan files
      | --max-size=<S>     with --gc: the size of a store (500M, 20G...)
      | --older-than=<D>   with --gc: entries not used for D days (or 12h, 4w,
                           never); with --list: only these entries
      | --rm               remove the entries of the keys given
      | --dry-run          with --gc and --rm: display, do not remove
      | --pending          the writes queued for the asynchronous stores
      | --push             do the queued writes now (waits for the uploader)
      | --retry-failed     with --push: the failed writes queued again

Examples:

   {argv0} binary-store --list c-gmp         the entries of c-gmp
   {argv0} binary-store --explain c-gmp      why c-gmp is built again
   {argv0} binary-store --gc --dry-run       what a clean-up would remove"""


def main(driver, args: list[str]) -> int:
    parsed, errors = getopt(args, "", "show-key,list,explain,gc,rm,max-size:,older-than:,dry-run,"
                            "pending,push,daemon,retry-failed,binary-store,binary-store:pull,binary-store:no",
                            unquoted=False)
    if errors:
        sys.stdout.write(error_text(errors))
        print('try "scbi binary-store --help" for more information.')
        return 1
    action = ""
    opts: dict[str, str] = {}
    #  the stores are used by the sub-command (as with --binary-store),
    #  unless --binary-store:pull or :no
    if driver.get("DO_BINARY_STORE") not in ("pull", "no"):
        driver.set("DO_BINARY_STORE", "yes")
    i = 0
    while i < len(parsed):
        a = parsed[i]
        if a in ("--show-key", "--list", "--explain", "--gc", "--rm", "--pending", "--push"):
            action = a[2:]
        elif a in ("--daemon", "--retry-failed"):
            opts[a[2:]] = "yes"
        elif a == "--binary-store":
            driver.set("DO_BINARY_STORE", "yes")
        elif a in ("--binary-store:pull", "--binary-store:no"):
            driver.set("DO_BINARY_STORE", a.split(":", 1)[1])
        elif a in ("--max-size", "--older-than"):
            opts[a[2:]] = parsed[i + 1] if i + 1 < len(parsed) else ""
            i += 1
        elif a == "--dry-run":
            opts["dry-run"] = "yes"
        elif a == "--":
            #  the modules (the keys of --rm), after the options
            driver.modules = parsed[i + 1:]
            break
        i += 1
    if driver.get("DO_HELP") == "yes" or not action:
        print(USAGE.format(version=driver.get("SCBI_VERSION"), argv0=driver.prog))
        return 0
    if action in ("list", "gc", "rm", "explain"):
        from scbi.binstore import stores

        if not stores.stores(driver):
            print("no binary store (binary-stores in the environment file, or the local one)")
            return 0
    if action == "list":
        return list_entries(driver, opts)
    if action == "gc":
        return garbage_collect(driver, opts)
    if action == "rm":
        return remove_keys(driver, opts)
    if action == "explain":
        return explain(driver)
    if action == "pending":
        return list_pending(driver)
    if action == "push":
        return push(driver, opts)
    return show_keys(driver)


def _entries(driver, store, module: str) -> list[dict]:
    """The metadata of the entries of a module in a store."""
    from scbi.binstore import flow

    target = driver.get("SCBI_TARGET")
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for name in store.list(f"{target}/{module}"):
            if not name.endswith(".json"):
                continue
            path = os.path.join(tmp, name)
            try:
                if store.get(flow.entry_path(target, module, name), path):
                    with open(path, encoding="utf-8") as f:
                        out.append(json.load(f))
            except Exception:  # noqa: BLE001 - an entry not readable: skipped
                continue
    return out


def list_entries(driver, opts: dict[str, str]) -> int:
    """The entries of the stores, for the modules given or all, with the
    days since their last use (``-``: not recorded by the store);
    --older-than: only the entries not used for this time."""
    from scbi.bashcompat import words
    from scbi.binstore import flow, gc, stores

    try:
        older = gc.parse_age(opts["older-than"]) if opts.get("older-than") else None
    except ValueError as e:
        print(f"scbi binary-store: {e}")
        return 1
    now = time.time()
    target = driver.get("SCBI_TARGET")
    modules = words(" ".join(driver.modules))
    for store in stores.stores(driver):
        print(driver.home_text(f"{store.url} ({store.mode}):"))
        names = [m.split("/", 1)[0].split(":", 1)[0] for m in modules] or store.list(target)
        for module in names:
            for meta in sorted(_entries(driver, store, module),
                               key=lambda m: (m.get("variant", ""), m.get("date", ""))):
                #  the days since the last use, as --gc --older-than
                used = store.last_used(flow.entry_path(target, module, f"{meta.get('key', '')}.json"))
                #  --older-than: as --gc, the build date when the use is not known
                if older is not None and now - (gc.entry_date(meta) if used is None else used) <= older:
                    continue
                size = meta.get("tarball", {}).get("size", 0)
                variant = meta.get("variant", "default")
                name = module if variant == "default" else f"{module}/{variant}"
                ref = meta.get("ref") or "NONE"
                last = "-" if used is None else gc.days(now - used)
                print(f"  {name:<30} {ref:<12} {meta.get('kind', ''):<11} {size / 1048576:8.1f} MB  "
                      f"{meta.get('date', '')} {last:>5}  {driver.home_text(meta.get('origin', {}).get('bdir', ''))}  "
                      f"{meta.get('key', '')[:16]}")
    return 0


def _differences(local: dict, other: dict) -> list[str]:
    """What differs between two key components, for a reader."""
    out = []
    for name in sorted(set(local) | set(other)):
        a, b = local.get(name), other.get(name)
        if a == b:
            continue
        if isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(set(a) | set(b)):
                if a.get(k) != b.get(k):
                    out.append(f"{name}: {k}: {a.get(k, '(none)')!r} here, {b.get(k, '(none)')!r} in the entry")
        else:
            out.append(f"{name}: {a!r} here, {b!r} in the entry")
    return out


def explain(driver) -> int:
    """Compares the components of the last build of the module with the
    entries of the stores of the same module and variant."""
    from scbi.bashcompat import words
    from scbi.binstore import stores
    from scbi.build import Builder

    modules = words(" ".join(driver.modules))
    if len(modules) != 1:
        print("scbi binary-store --explain: one module expected")
        return 1
    driver.set("DO_QUIET", "yes")
    builder = Builder(driver)
    module, variant = (driver.plan.module_ref(modules[0]) + ["", ""])[:2]
    variant = variant or "default"
    local = builder.states.build(module, variant).binary_components
    if local is None:
        print(f"{module}: no binary key recorded (not built with a binary store)")
        return 1
    found = False
    for store in stores.stores(driver):
        for meta in _entries(driver, store, module):
            if meta.get("variant", "default") != variant:
                continue
            found = True
            comps = dict(meta.get("components", {}))
            bound = comps.pop("location", None)
            diffs = _differences(local, comps)
            head = f"{driver.home_text(store.url)}: {meta.get('key', '')[:16]} ({meta.get('kind', '')}, " \
                   f"{meta.get('date', '')}, {driver.home_text(meta.get('origin', {}).get('bdir', ''))})"
            if not diffs:
                print(f"{head}: same components" + (", bound to its sandbox" if bound else ""))
            else:
                print(f"{head}:")
                for line in diffs:
                    print(f"  {line}")
    if not found:
        print(f"{module}: no entry in the stores")
    return 0


def _describe(e) -> str:
    variant = e.meta.get("variant", "default")
    name = e.module if variant == "default" else f"{e.module}/{variant}"
    return f"{name} {e.key[:16]} ({e.size / 1048576:.1f} MB)"


def garbage_collect(driver, opts: dict[str, str]) -> int:
    """--gc: the writable stores reduced, the least recently used entries
    first: the entries not used for --older-than (SCBI_BINARY_STORE_MAX_AGE,
    30 days by default), beyond --max-size (SCBI_BINARY_STORE_MAX_SIZE, no
    limit by default), and the files of the entries without their JSON."""
    from scbi.binstore import gc, stores

    #  an option, else its variable, else the default
    age_text = opts.get("older-than") or driver.get("SCBI_BINARY_STORE_MAX_AGE")
    explicit_age = bool(age_text)
    size_text = opts.get("max-size") or driver.get("SCBI_BINARY_STORE_MAX_SIZE")
    try:
        older = gc.parse_age(age_text or gc.DEFAULT_MAX_AGE)
        max_size = gc.parse_size(size_text) if size_text else None
    except ValueError as e:
        print(f"scbi binary-store: {e}")
        return 1
    dry = opts.get("dry-run") == "yes"
    status = 0
    for store in stores.stores(driver):
        if not store.writable:
            continue
        everything = gc.entries(store)
        #  a store not recording the use of its entries: by age only when
        #  asked for (else the entries in use would go with their build date)
        removed, kept = gc.collect(store, max_size=max_size, older_than=older,
                                   age_unknown_use=explicit_age, all_entries=everything)
        removed += gc.orphans(store)
        print(f"{driver.home_text(store.url)}: {len(removed)} entr{'y' if len(removed) == 1 else 'ies'} "
              f"{'to remove' if dry else 'removed'} ({sum(e.size for e in removed) / 1048576:.1f} MB), "
              f"{len(kept)} kept ({sum(e.size for e in kept) / 1048576:.1f} MB)")
        if not explicit_age and older != math.inf and any(not e.use_known for e in everything):
            print("  (the store does not record the use of its entries: no removal by age"
                  " without --older-than or SCBI_BINARY_STORE_MAX_AGE)")
        for e in removed:
            print(f"  {_describe(e)}  [{e.reason}]")
            if not dry:
                try:
                    gc.remove(store, e)
                except stores.StoreError as err:
                    print(f"  warning: {err}")
                    status = 1
    return status


def remove_keys(driver, opts: dict[str, str]) -> int:
    """--rm: the entries of the keys (prefixes of 8 characters at least) in
    the writable stores."""
    from scbi.bashcompat import words
    from scbi.binstore import gc, stores

    keys = words(" ".join(driver.modules))
    if not keys or any(len(k) < 8 for k in keys):
        print("scbi binary-store --rm: keys (8 characters at least) expected")
        return 1
    dry = opts.get("dry-run") == "yes"
    found = 0
    for store in stores.stores(driver):
        if not store.writable:
            continue
        for e in gc.entries(store):
            if any(e.key.startswith(k) for k in keys):
                found += 1
                print(f"{driver.home_text(store.url)}: {'to remove' if dry else 'removed'} {_describe(e)}")
                if not dry:
                    gc.remove(store, e)
    if not found:
        print("scbi binary-store --rm: no entry found")
        return 1
    return 0


def _has(store, path: str) -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        try:
            return store.get(path, os.path.join(tmp, "entry.json"))
        except Exception:  # noqa: BLE001 - not reachable: not found
            return False


def show_keys(driver) -> int:
    """The keys recorded by the last build of each module (relocatable,
    bound) and the stores having them."""
    from scbi.binstore import flow, key, stores
    from scbi.build import Builder
    from scbi.tools.planwalk import root_modules, walk

    driver.set("DO_QUIET", "yes")
    builder = Builder(driver)
    nodes, status = walk(driver, builder, root_modules(driver))
    if status != 0:
        return 1
    target = driver.get("SCBI_TARGET")
    all_stores = stores.stores(driver)
    seen = set()
    for node in nodes:
        if node.external or node.module in seen:
            continue
        seen.add(node.module)
        name = node.module if node.variant == "default" else f"{node.module}/{node.variant}"
        built = builder.states.build(node.module, node.variant)
        kr, comps = built.binary_key, built.binary_components
        if not kr:
            print(f"{name}: no binary key")
            continue
        keys = [("relocatable", kr)]
        if comps is not None:
            keys.append(("bound", key.keys(driver, comps)[1]))
        print(f"{name}:")
        for kind, k in keys:
            where = [s.url for s in all_stores
                     if _has(s, flow.entry_path(target, node.module, f"{k}.json"))]
            print(f"  {kind:<11} {k}  {driver.home_text(', '.join(where)) if where else 'not in a store'}")
    return 0


def list_pending(driver) -> int:
    """The writes queued for the asynchronous stores."""
    import time

    from scbi.binstore import uploader

    entries = uploader.pending(driver)
    now = time.time()
    for state, label in (("inflight", "being written"), ("new", "queued"), ("failed", "failed")):
        for entry, job in entries[state]:
            age = int(now - job.get("created", now))
            line = (f"{job.get('module', '?')} {job.get('key', '?')[:16]} {label}: {' '.join(job.get('urls', []))}"
                    f" ({job.get('size', 0) // 1024} KiB, {age // 60} min ago")
            if job.get("attempts"):
                line += f", {job['attempts']} attempt(s): {job.get('error', '')}"
            print(driver.home_text(line + ")"))
    if not any(entries.values()):
        print("no write queued")
    elif uploader.is_running(driver):
        print("the uploader is running")
    return 0


def push(driver, opts: dict[str, str]) -> int:
    """The queued writes done: in the foreground (after the uploader
    running), or as the uploader (--daemon)."""
    from scbi.binstore import uploader

    if opts.get("retry-failed") == "yes":
        n = uploader.retry_failed(driver)
        if n:
            print(f"{n} failed write(s) queued again")
    daemon = opts.get("daemon") == "yes"
    if not daemon and uploader.is_running(driver):
        print("waiting for the uploader running...", flush=True)
    status = uploader.drain(driver, daemon=daemon)
    if not daemon:
        entries = uploader.pending(driver)
        left = len(entries["new"]) + len(entries["failed"])
        print(f"{left} write(s) left (scbi binary-store --pending)" if left else "no write left")
    return status
