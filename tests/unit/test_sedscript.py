"""scbi.sedscript: sed scripts in Python, checked against GNU sed."""

import os
import shutil
import subprocess
import sys

import pytest

from scbi import sedscript

TEXT = """\
set(OPENJPEG_VERSION_BUILD 3)
CFLAGS = -O2 -g
LDFLAGS	=	-lm
import gp, PlotItems, termdefs, Errors
if("${CMAKE_C_COMPILER_ID}" STREQUAL "Clang" AND COMPILER_VERSION VERSION_LESS 10)
version: unknown date
a.b.c a+b (x) {1} a|b
# compute_versions =
distant installation paths here
foo foo foo foo
last line"""

SCRIPTS = [
    "s/set(OPENJPEG_VERSION_BUILD 3)/set(OPENJPEG_VERSION_BUILD 4)/",
    "s,unknown date,2024-01-01,g",
    r"s%CFLAGS\([[:space:]]*\)=\([[:space:]]*\)\(.*\)%CFLAGS\1=\2-fPIC \3%g",
    (r"s%CFLAGS\([[:space:]]*\)=\([[:space:]]*\)\(.*\)%CFLAGS\1=\2-fPIC \3%g;"
     r"s%LDFLAGS\([[:space:]]*\)=\([[:space:]]*\)\(.*\)%LDFLAGS\1=\2 \3 -lpthread%g"),
    r"s/import gp, PlotItems, termdefs, Errors/import gp, PlotItems, termdefs\nimport Gnuplot.Errors as Errors/g",
    r's/\(.*"Clang".*\)COMPILER_VERSION VERSION_LESS [0-9][0-9]/\1COMPILER_VERSION VERSION_LESS 14/',
    "s|# compute_versions =|compute_versions = :x|",
    r"/distant installation paths/a\slurm_cronos=/a/b\nslurm_gaia=/c/d",
    "6i_newclass=True",
    "$d",
    "s/foo/bar/2",
    "s/foo/bar/2g",
    "s/FOO/bar/Ig",
    r"s/a.b/[&]/g",
    r"s/a+b/plus/;s/(x)/paren/;s/{1}/brace/;s/a|b/pipe/",
    r"s/\(a\)\+/A/g;s/b\|c/X/g",
    r"s/^/> /;s/$/ </",
    r"s/[^a-z ]//g",
    r"s/\<foo\>/F/2",
    "/^#/d;/CFLAGS/s/-O2/-O3/",
    "1c first\n$a appended",
    "3d",
    r"s/[]x]/Y/g",
    r"s/\./_/g",
    "s/o*/0/g",
]


#  the sed of the system (Windows: of MSYS2, from the PATH)
_PATH = os.environ.get("PATH", "") if sys.platform == "win32" else "/usr/bin:/bin"
#  MSYS2 converts the arguments looking like paths (the script) given by
#  a Windows program: not here
_NO_CONV = {"MSYS2_ARG_CONV_EXCL": "*"} if sys.platform == "win32" else {}


def _gnu(script: str, text: str) -> str:
    return subprocess.run(["sed", "-e", script], input=text, capture_output=True, text=True, check=True,
                          env={"LANG": "C.UTF-8", "PATH": _PATH, **_NO_CONV}).stdout


@pytest.mark.parametrize("script", SCRIPTS)
@pytest.mark.parametrize("final_nl", [True, False])
def test_as_gnu_sed(script, final_nl):
    text = TEXT + ("\n" if final_nl else "")
    got = sedscript.run(sedscript.parse(script), text)
    if shutil.which("sed") is None:
        raise pytest.skip.Exception("no sed")
    if sys.platform == "win32":
        #  sed of MSYS2 uses the regex of Cygwin ({1} is an interval)
        pytest.skip("Windows: compared with GNU sed and the regex of glibc")
    assert got == _gnu(script, text)


def test_examples():
    run = lambda s, t: sedscript.run(sedscript.parse(s), t)
    assert run("s/a/b/", "aa\na\n") == "ba\nb\n"
    assert run("s,x,y,g", "xx") == "yy"
    assert run(r"s/\(.\)\(.\)/\2\1/", "ab\n") == "ba\n"
    assert run("2i inserted", "1\n2\n") == "1\ninserted\n2\n"


@pytest.mark.parametrize("script, message", [
    ("y/a/b/", "unknown command: `y'"),
    ("s/a/b", "unterminated `s' command"),
    ("s/a/b/x", "unknown option to `s'"),
    ("s/[[:nope:]]/x/", "invalid character class"),
    ("", "no command"),
])
def test_errors(script, message):
    with pytest.raises(sedscript.SedError, match=message.replace("`", ".").replace("'", ".")):
        sedscript.parse(script)
