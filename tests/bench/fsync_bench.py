"""Benchmark of scbi.fsync against rsync (not part of the testsuite).

    python3 tests/bench/fsync_bench.py [WORKDIR] [--files N] [--source DIR]

A synthetic tree (N small files in directories of 100, plus a few large
ones) or a real one (--source, e.g. an installed prefix), synchronized by
both: first copy, nothing changed, 1% changed, --link-dest, --delete. The
times are the best of 3 runs (warm caches).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))

from scbi import fsync


def make_tree(root: str, files: int) -> None:
    for i in range(files):
        d = os.path.join(root, f"d{i // 100:04d}")
        if i % 100 == 0:
            os.makedirs(d)
        with open(os.path.join(d, f"f{i:06d}.txt"), "w", encoding="utf-8") as f:
            f.write(f"file {i}\n" * 20)
    big = os.path.join(root, "big")
    os.makedirs(big)
    chunk = os.urandom(1 << 20)
    for i in range(8):
        with open(os.path.join(big, f"b{i}.bin"), "wb") as f:
            f.writelines(chunk for _ in range(32))


def touch_some(root: str, every: int) -> None:
    n = 0
    for dirpath, _, filenames in os.walk(root):
        for name in filenames:
            n += 1
            if n % every == 0:
                with open(os.path.join(dirpath, name), "a", encoding="utf-8") as f:
                    f.write("changed\n")


def best(fn, prepare=None, runs: int = 3) -> float:
    times = []
    for _ in range(runs):
        if prepare:
            prepare()
        t = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t)
    return min(times)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("workdir", nargs="?")
    ap.add_argument("--files", type=int, default=50000)
    ap.add_argument("--source")
    a = ap.parse_args()
    work = a.workdir or tempfile.mkdtemp(prefix="fsync-bench-")
    src = a.source or os.path.join(work, "src")
    if not a.source and not os.path.isdir(src):
        make_tree(src, a.files)
    nfiles = sum(len(f) for _, _, f in os.walk(src))
    print(f"tree: {src} ({nfiles} files)")

    def rsync(dst, *opts):
        subprocess.run(["rsync", "-a", *opts, f"{src}/.", f"{dst}/"], check=True)

    def py(dst, **kw):
        assert fsync.sync(f"{src}/.", f"{dst}/", out=sys.stderr.write, **kw) == 0

    rows = []
    for label, tool in (("rsync", rsync), ("fsync", None)):
        dst = os.path.join(work, f"dst-{label}")

        def clean(dst=dst):
            shutil.rmtree(dst, ignore_errors=True)

        def run(*opts, dst=dst, label=label, **kw):
            if label == "rsync":
                rsync(dst, *opts)
            else:
                py(dst, **kw)

        r = {}
        r["first copy"] = best(lambda: run(), clean)
        run()
        r["nothing changed"] = best(lambda: run())
        r["1% changed"] = best(lambda: run(), lambda: touch_some(src, 100) if a.source is None else None)
        rel = os.path.relpath(src, dst)
        r["link-dest (first)"] = best(lambda: run(f"--link-dest={rel}", link_dest=rel), clean)  # noqa: B023
        os.makedirs(os.path.join(dst, "extra", "x"), exist_ok=True)
        r["delete"] = best(lambda: run("--delete", delete=True),
                           lambda: os.makedirs(os.path.join(dst, "extra", "x"), exist_ok=True))  # noqa: B023
        rows.append((label, r))
        clean()

    names = list(rows[0][1])
    print(f"{'case':20} {'rsync':>9} {'fsync':>9} {'ratio':>7}")
    for n in names:
        rs, fs = rows[0][1][n], rows[1][1][n]
        print(f"{n:20} {rs:8.3f}s {fs:8.3f}s {fs / rs:6.2f}x")
    if not a.workdir:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
