import sys

"""scbi.getopt: the parsing and the messages of util-linux getopt."""

import shlex
import shutil
import subprocess

import pytest

from scbi.bashcompat import words
from scbi.driver import GETOPT_LONG, GETOPT_SHORT
from scbi.getopt import getopt

SHOW_LONGS = ["depends:direct,depends:full,depends,rdepends,build-plan::",
              "rdepends:direct,rdepends:full,rdepends:plugins",
              "build-plan:history::,externals,externals:only,no-version",
              "filter:all,filter:dev,filter:runtime,module-ref",
              "module-ref:version,module-ref:variant,module-ref:full,resolved",
              "freeze,json,sbom,archive-sha256"]
STORE_LONGS = "list-keys,list:full,list,delete,plugins:"
BIN_LONGS = "show-key,list,explain,gc,rm,max-size:,older-than:,dry-run,pending"

#  (short, longs, args)
CASES = [
    ("kld", SHOW_LONGS, ["--dep", "x"]),
    ("kld", SHOW_LONGS, ["--depends", "x"]),
    ("kld", SHOW_LONGS, ["--depends:f", "x"]),
    ("kld", SHOW_LONGS, ["--rdep", "x"]),
    ("kld", SHOW_LONGS, ["--rdepends:p", "--rdepends:full", "x"]),
    ("kld", SHOW_LONGS, ["--rdep", "x", "--no-such", "y"]),
    ("kld", SHOW_LONGS, ["--build-plan", "x", "--build-plan=foo", "y"]),
    ("kld", SHOW_LONGS, ["--build-plan:h=a,b", "--build-plan:history"]),
    ("kld", SHOW_LONGS, ["--json=1", "--dep=x", "--zz=1"]),
    ("kld", SHOW_LONGS, ["-kl", "-d", "-x", "m", "-", "--", "--json"]),
    ("kld", STORE_LONGS, ["--list-k", "--list:f", "--lis", "--list"]),
    ("kld", STORE_LONGS, ["--plugins"]),
    ("kld", STORE_LONGS, ["--plugins=a", "b", "--plugins", "c", "--", "--list", "z"]),
    ("kld", STORE_LONGS, ["--plugins", "x y", "a b", "", "it's"]),
    ("kld", STORE_LONGS, ["--plugins=", "--plugins", "", "x"]),
    ("kld", STORE_LONGS, ["--plugins", "--list"]),
    ("j:ab", "", ["-j4", "-abj", "5", "-j", "-c", "x"]),
    ("j:ab", "", ["-x", "-j"]),
    ("j::ab", "", ["-j", "-j3", "-ax", "y"]),
    ("", BIN_LONGS, ["--gc", "--max-size=3", "--max-size", "4", "--gc=1", "--ma"]),
    ("", BIN_LONGS, ["--li", "--o", "1d", "--pend", "--p"]),
    ("ab", "a", ["-a", "--a", "-b", "-", "x"]),
    ("ab", "", []),
    ("ab", "", ["--"]),
    (GETOPT_SHORT, GETOPT_LONG, ["-j4", "--deps", "--plan=x", "--purge", "mod", "--env", "e", "-P"]),
    (GETOPT_SHORT, GETOPT_LONG, ["--unknown-options"]),
    (GETOPT_SHORT, GETOPT_LONG, ["--ukw", "lib1"]),
    (GETOPT_SHORT, GETOPT_LONG, ["--log", "--log:no", "--update", "--up", "m1", "m2"]),
]


def _real(short, longs, args, unquoted):
    longs = [longs] if isinstance(longs, str) else list(longs)
    cmd = ["getopt", *(["-u"] if unquoted else []), "-o", short]
    for group in longs:
        if group:
            cmd += ["-l", group]
    proc = subprocess.run([*cmd, "--", *args], capture_output=True, text=True,
                          env={"LANG": "C", "PATH": "/usr/bin:/bin"})
    out = words(proc.stdout) if unquoted else shlex.split(proc.stdout)
    return out, proc.stderr.splitlines(), proc.returncode


def test_examples():
    assert getopt(["--dep", "x"], "kld", SHOW_LONGS) == (
        ["--", "x"],
        ["getopt: option '--dep' is ambiguous; possibilities: '--depends:direct' '--depends:full' '--depends'"])
    assert getopt(["--build-plan", "x", "--build-plan=foo"], "kld", SHOW_LONGS) == (
        ["--build-plan", "--build-plan", "foo", "--", "x"], [])
    assert getopt(["--build-plan", "x"], "kld", SHOW_LONGS, unquoted=False) == (["--build-plan", "", "--", "x"], [])
    assert getopt(["--plugins", "x y", "a b"], "kld", STORE_LONGS, unquoted=False) == (
        ["--plugins", "x y", "--", "a b"], [])
    assert getopt(["-j4", "-abj", "5", "x"], "j:ab") == (["-j", "4", "-a", "-b", "-j", "5", "--", "x"], [])
    assert getopt(["-x", "-j"], "j:ab") == (
        ["--"], ["getopt: invalid option -- 'x'", "getopt: option requires an argument -- 'j'"])
    assert getopt(["--gc=1", "--ma"], "", BIN_LONGS) == (
        ["--"], ["getopt: option '--gc' doesn't allow an argument",
                 "getopt: option '--max-size' requires an argument"])


@pytest.mark.skipif(sys.platform == "win32", reason="compared with util-linux getopt (MSYS2: other messages)")
@pytest.mark.skipif(shutil.which("getopt") is None, reason="no getopt")
@pytest.mark.parametrize("unquoted", [True, False])
@pytest.mark.parametrize("short, longs, args", CASES, ids=[" ".join(c[2]) or "-" for c in CASES])
def test_as_getopt(short, longs, args, unquoted):
    out, errors, status = _real(short, longs, args, unquoted)
    assert getopt(args, short, longs, unquoted=unquoted) == (out, errors)
    assert (status != 0) == bool(errors)
