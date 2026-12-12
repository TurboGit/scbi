"""Built-in functions usable in the values and environment actions of plug-in definitions.

Ports of the runtime helpers of scripts.d/0_runtime callable as ``$(...)``:
get-version, get-build-type, is-enabled, last-modified-directory,
get-os-inc-dir, and of the commands basename and ls. Each returns the
standard output of the Bash version (without the trailing newline, as a
command substitution would). Also the string functions uppercase and
lowercase, timestamp, format and the integer arithmetic calc; ``$(if <condition> then A [else B])`` is evaluated by
scbi.hooks.expand.

Arguments are given after expansion (including pathname expansion of
unquoted globs, done by the caller as Bash does when calling a function).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from scbi.bashcompat import GLOB_CHARS, glob_in, words
from scbi.errors import strerror
from scbi.hooks.context import HookContext
from scbi.winexec import native_path, windows_argv


class BuiltinError(Exception):
    pass


# ------------------------------------------------------------ globbing


def bash_glob(pattern: str, cwd: Path) -> list[str]:
    """Pathname expansion of one word (no match: the word itself)."""
    if not GLOB_CHARS & set(pattern):
        return [pattern]
    matches = glob_in(pattern, cwd)
    return sorted(matches) if matches else [pattern]


def echo_expand(text: str, cwd: Path) -> str:
    """``echo $text``: word splitting and pathname expansion."""
    return " ".join(m for w in words(text) for m in bash_glob(w, cwd))


def _exists(path: str, cwd: Path) -> bool:
    return os.path.lexists(path if os.path.isabs(path) else cwd / path)


# ------------------------------------------------------------ helpers


def get_version(ctx: HookContext) -> str:
    """Port of ``get-version``: version of the caller plug-in in the plan,
    as seen by the module using it."""
    #  An env hook is called by the module using it (last in the modules
    #  list), the other hooks while handling the module itself.
    idx = -1 if re.search(r"env$", ctx.hook) else -2
    for_module = ""
    if len(ctx.modules_list) >= -idx:
        for_module = ctx.modules_list[idx]
    info = ctx.plan.module_ref(ctx.module, for_module or "@root")
    return info[3] if len(info) > 3 else ""


def get_module_version(ctx: HookContext, modref: str) -> str:
    """Port of ``get-module-version MODREF``."""
    info = ctx.plan.module_ref(modref, ctx.module)
    return info[3] if len(info) > 3 else ""


def get_build_type(ctx: HookContext, kind: str = "", default: str = "") -> str:
    """Port of ``get-build-type KIND DEFAULT``."""
    generic = ctx.env.get(f"SCBI_{kind}_BUILD_TYPE")
    module = ctx.env.get(f"SCBI_{ctx.module.replace('-', '_')}_BUILD_TYPE")
    if generic:
        default = generic
    if module:
        default = module
    return default


def is_enabled(ctx: HookContext, feature: str, then: str = "", other: str = "") -> tuple[bool, str]:
    """Port of ``is-enabled FEATURE [THEN] [ELSE]``: (status, output)."""
    feat = feature.replace("-", "_", 1)
    value = ctx.env.get(f"SCBI_{feat}_SET")
    if not value:
        generic = ctx.env.get(f"SCBI_{feat}_FEATURE")
        module = ctx.env.get(f"SCBI_{ctx.module.replace('-', '_')}_{feat}_FEATURE")
        value = module or generic
    if value == "true":
        return True, then or "yes"
    return False, other


def last_modified_directory(ctx: HookContext, pattern: str = "") -> str:
    """Port of ``last-modified-directory PATTERN`` (``ls -td $PATTERN | head -1``)."""
    paths = [m for w in words(pattern) for m in bash_glob(w, ctx.cwd)]
    existing = [p for p in paths if _exists(p, ctx.cwd)]
    if not existing:
        return ""

    def mtime(p: str) -> int:
        return os.lstat(p if os.path.isabs(p) else ctx.cwd / p).st_mtime_ns

    existing.sort(key=lambda p: (-mtime(p), p))
    return existing[0]


def _ls_ok(pattern: str, cwd: Path) -> bool:
    #  ls $F succeeds when every word (after expansion) exists
    args = [m for w in words(pattern) for m in bash_glob(w, cwd)]
    return bool(args) and all(_exists(a, cwd) for a in args)


def get_os_file(ctx: HookContext, filename: str, *paths: str) -> str:
    """Port of ``get-os-file FILENAME PATH...`` (output of ``echo $FILENAME``)."""
    for p in paths:
        f = f"{p}/{filename}"
        if _ls_ok(f, ctx.cwd):
            filename = f
            break
    return echo_expand(filename, ctx.cwd)


def _os_roots(ctx: HookContext) -> list[str]:
    """The roots of the OS files: ``/usr``, with MSYS2 also its MinGW
    prefix (``$MINGW_PREFIX``, e.g. ``/ucrt64``), first; in the Windows
    form with a Windows Python."""
    roots = ["/usr"]
    mingw = ctx.env.get("MINGW_PREFIX") or os.environ.get("MINGW_PREFIX", "")
    if mingw:
        roots.insert(0, mingw)
    return [native_path(r) for r in roots]


def get_os_inc(ctx: HookContext, f: str) -> str:
    """Port of ``get-os-inc FILE``."""
    t = ctx.target
    bn = f.rsplit("/", 1)[-1]
    dirs = [d for r in _os_roots(ctx) for d in (f"{r}/include/{t}", f"{r}/include", f"{r}/include/{t}/*",
                                                 f"{r}/include/*")]
    r = get_os_file(ctx, f, *dirs)
    if r != f or bn == f:
        return echo_expand(r, ctx.cwd)
    dirs = [d for r in _os_roots(ctx) for d in (f"{r}/include/{t}", f"{r}/include", f"{r}/include/{t}/*",
                                                 f"{r}/include*/*")]
    return get_os_file(ctx, bn, *dirs)


def get_os_inc_dir(ctx: HookContext, f: str = "") -> str:
    """Port of ``get-os-inc-dir FILE`` (``echo ${R%/*}``)."""
    r = get_os_inc(ctx, f)
    if "/" in r:
        r = r.rsplit("/", 1)[0]
    return echo_expand(r, ctx.cwd)


_LIB_DIRS = ("{r}/lib*/{t}", "{r}/lib*/{t}/*", "{r}/lib*", "{r}/lib*/*", "{r}/lib*/*/lib*")


def get_os_lib(ctx: HookContext, f: str = "") -> str:
    """Port of ``get-os-lib FILE``: the library in the system directories
    (``serial/libhdf5.so`` or ``libGL.so``), else FILE."""
    dirs = [d.format(r=r, t=ctx.target) for r in _os_roots(ctx) for d in _LIB_DIRS]
    bn = f.rsplit("/", 1)[-1]
    r = get_os_file(ctx, f, *dirs)
    if r != f or bn == f:
        return r
    return get_os_file(ctx, bn, *dirs)


def get_os_lib_dir(ctx: HookContext, f: str = "") -> str:
    """Port of ``get-os-lib-dir FILE``: the directory of get-os-lib."""
    r = get_os_lib(ctx, f)
    return r.rsplit("/", 1)[0] if "/" in r else r


def get_os_bin(ctx: HookContext, f: str = "") -> str:
    """Port of ``get-os-bin FILE``: the program in /usr/bin* or
    /usr/lib*/*/bin, else FILE."""
    return get_os_file(ctx, f, *(d for r in _os_roots(ctx) for d in (f"{r}/bin*", f"{r}/lib*/*/bin")))


def output(ctx: HookContext, *argv: str) -> str:
    """``output COMMAND ARGS...``: the standard output of the command (run
    without shell, in the environment of the hook), without its final
    newlines."""
    if not argv:
        return ""
    try:
        env = ctx.env.vars.environ()
        proc = subprocess.run(windows_argv(list(argv), env.get("PATH"), str(ctx.cwd)), capture_output=True,
                              text=True, cwd=ctx.cwd, env=env)
    except OSError as e:
        raise BuiltinError(f"output {argv[0]}: {strerror(e)}") from None
    return proc.stdout.rstrip("\n")


def get_os_bin_dir(ctx: HookContext, f: str = "") -> str:
    """Port of ``get-os-bin-dir FILE``: the directory of get-os-bin."""
    r = get_os_bin(ctx, f)
    return r.rsplit("/", 1)[0] if "/" in r else r


def dirname(ctx: HookContext, path: str = "") -> str:
    """The dirname command (``.`` when there is no directory)."""
    p = path.rstrip("/")
    if not p:
        return "/" if path else "."
    d = p.rsplit("/", 1)[0] if "/" in p else "."
    return d.rstrip("/") or "/"


def command_path(ctx: HookContext, tool: str = "") -> str:
    """``command -v TOOL``: the path of the tool found in PATH, empty if
    not found."""
    if not tool:
        return ""
    return shutil.which(tool, path=ctx.env.get("PATH") or None) or ""


def store_key(ctx: HookContext, key: str = "") -> str:
    """Port of ``scbi-store-get-key KEY``: the value of KEY in
    ``$SCBI_PLUGINS/.store`` (lines ``KEY VALUE``), empty if not found."""
    store = Path(ctx.env.get("SCBI_PLUGINS") or "") / ".store"
    try:
        lines = store.read_text().splitlines()
    except OSError:
        return ""
    for line in lines:
        k, _, v = line.partition(" ")
        if k == key:
            return v.strip()
    return ""


def module_dir(ctx: HookContext, module: str = "", kind: str = "") -> str:
    """``module-dir MODULE [install|src|build]``: the install (default),
    source or build directory of a module of the build (as
    ``${SCBI_MODULES_DIR[MODULE[@src|@build]]}``), empty when the module
    is not in the build."""
    if kind not in ("", "install", "src", "build"):
        raise BuiltinError(f"module-dir: {kind}: install, src or build expected")
    key = module if kind in ("", "install") else f"{module}@{kind}"
    return ctx.arrays.get("SCBI_MODULES_DIR", {}).get(key, "")


def replace(ctx: HookContext, *args: str) -> str:
    """``replace VALUE CHARS1 [CHARS2]``: each character of CHARS1 in VALUE
    replaced by the character at the same position in CHARS2, removed when
    CHARS2 is empty or not given."""
    if len(args) not in (2, 3):
        raise BuiltinError("replace: a value, the characters to replace and their replacements expected"
                           " (quote a value with blanks)")
    value, chars1, chars2 = (*args, "")[:3]
    if chars2 and len(chars2) != len(chars1):
        raise BuiltinError(f"replace: '{chars1}' and '{chars2}' do not have the same length")
    if not chars2:
        return value.translate({ord(c): None for c in chars1})
    return value.translate({ord(a): b for a, b in zip(chars1, chars2)})


#  The default format of timestamp, the one of the messages of the driver
TIMESTAMP_FORMAT = "%Y/%m/%d %H:%M:%S"


def timestamp(ctx: HookContext, *args: str) -> str:
    """``timestamp [FORMAT]``: the current local time in the strftime
    format (the words joined with a space; a leading ``+`` is ignored, as
    for ``date +FORMAT``), default ``YYYY/MM/DD HH:MM:SS``."""
    fmt = " ".join(args)
    fmt = fmt.removeprefix("+")
    return time.strftime(fmt or TIMESTAMP_FORMAT, time.localtime())


def basename(ctx: HookContext, *args: str) -> str:
    """The basename command (one name, optionally a suffix)."""
    if not args or len(args) > 2:
        raise BuiltinError("basename: one name and an optional suffix expected")
    name = args[0]
    stripped = name.rstrip("/")
    if not stripped:
        return "/" if name else ""
    base = stripped.rsplit("/", 1)[-1]
    if len(args) == 2 and args[1] and base != args[1] and base.endswith(args[1]):
        base = base[: -len(args[1])]
    return base


def ls(ctx: HookContext, *args: str) -> str:
    """The ls command, non-interactive output (one name per line)."""
    def path(a: str) -> Path:
        return Path(a) if os.path.isabs(a) else ctx.cwd / a

    def entries(d: str) -> list[str]:
        return sorted(e for e in os.listdir(path(d)) if not e.startswith("."))

    if not args:
        return "\n".join(entries("."))
    existing = [a for a in args if _exists(a, ctx.cwd)]
    files = sorted(a for a in existing if not path(a).is_dir())
    dirs = sorted(a for a in existing if path(a).is_dir())
    if len(args) == 1 and dirs:
        return "\n".join(entries(dirs[0]))
    blocks = ["\n".join(files)] if files else []
    for d in dirs:
        blocks.append(f"{d}:\n" + "\n".join(entries(d)))
    return "\n\n".join(blocks)


#  A conversion of the format of format-line: %% or %[-][width][.precision]s
_LINE_SPEC = re.compile(r"%(?:%|-?[0-9]*(?:\.[0-9]+)?s)")


def parse_line_format(fmt: str) -> tuple[list[str], list[str]]:
    """The format of ``format-line``: (literals, specs), the literal text
    around the ``%s`` specs (one more literal than specs, ``%%`` gives
    ``%``). Only ``%s`` with ``-``, a width and a precision."""
    literals, specs, lit, i = [], [], [], 0
    while i < len(fmt):
        if fmt[i] != "%":
            lit.append(fmt[i])
            i += 1
            continue
        m = _LINE_SPEC.match(fmt, i)
        if not m:
            raise BuiltinError(f"unsupported conversion in the format {fmt!r} "
                               "(only %s, %-Ns, %N.Ms and %%)")
        if m.group(0) == "%%":
            lit.append("%")
        else:
            literals.append("".join(lit))
            lit = []
            specs.append(m.group(0))
        i = m.end()
    literals.append("".join(lit))
    return literals, specs


def format_line(literals: list[str], specs: list[str], line: str) -> str:
    """A line laid out by a format of ``format-line`` (parse_line_format):
    its words (split on blanks) formatted by the specs in turn, with the
    literal text between them; the words after the last spec appended,
    separated by a space; the output stops after the last word when there
    are fewer words than specs. Trailing blanks removed."""
    words = [w for w in re.split(r"[ \t\n]+", line) if w]
    if not words:
        return ""
    n = min(len(words), len(specs))
    out = literals[0]
    for i in range(n):
        out += specs[i] % words[i]
        if i < n - 1 or len(words) >= len(specs):
            out += literals[i + 1]
    if len(words) > len(specs):
        out += (" " if out else "") + " ".join(words[n:])
    return out.rstrip(" \t")


#  Functions whose arguments are not globbed (``*`` is an operator of calc)
NO_GLOB = ("calc",)


def _int(word: str, fn: str) -> int:
    """A decimal integer: leading zeros allowed, as expr (``0008`` is 8)."""
    if not re.fullmatch(r"[+-]?[0-9]+", word.strip()):
        raise BuiltinError(f"{fn}: '{word}': integer expected")
    return int(word)


_CALC_TOKEN = re.compile(r"\s*(?:([0-9]+)|([-+*/%()]))")


def _div(a: int, b: int, op: str) -> int:
    """Division and remainder truncated toward zero, as in C and expr."""
    if b == 0:
        raise BuiltinError("calc: division by zero")
    q = abs(a) // abs(b) * (1 if (a < 0) == (b < 0) else -1)
    return q if op == "/" else a - b * q


def calc(ctx: HookContext, *args: str) -> str:
    """``calc EXPRESSION``: the value of an integer expression (the words
    joined with a space): ``+ - * / %``, unary ``+ -``, parentheses. ``/``
    and ``%`` truncate toward zero; numbers with leading zeros are
    decimal."""
    text = " ".join(args)
    tokens: list[str] = []
    pos = 0
    while pos < len(text.rstrip()):
        m = _CALC_TOKEN.match(text, pos)
        if not m:
            bad = text[pos:].split()[0]
            raise BuiltinError(f"calc: '{bad}': integer expected in '{text}'")
        tokens.append(m.group(1) or m.group(2))
        pos = m.end()
    if not tokens:
        raise BuiltinError("calc: an expression expected")
    i = 0

    def peek() -> str:
        return tokens[i] if i < len(tokens) else ""

    def take() -> str:
        nonlocal i
        i += 1
        return tokens[i - 1]

    def primary() -> int:
        t = take() if i < len(tokens) else ""
        if t in ("+", "-"):
            v = primary()
            return -v if t == "-" else v
        if t == "(":
            v = sum_()
            if peek() != ")":
                raise BuiltinError(f"calc: ')' expected in '{text}'")
            take()
            return v
        if t.isdigit():
            return int(t)
        raise BuiltinError(f"calc: syntax error in '{text}'")

    def product() -> int:
        v = primary()
        while peek() in ("*", "/", "%"):
            op = take()
            r = primary()
            v = v * r if op == "*" else _div(v, r, op)
        return v

    def sum_() -> int:
        v = product()
        while peek() in ("+", "-"):
            v = v + product() if take() == "+" else v - product()
        return v

    value = sum_()
    if i != len(tokens):
        raise BuiltinError(f"calc: syntax error in '{text}'")
    return str(value)


#  A conversion of format: %% or %[flags][width][.precision]type
_FORMAT_SPEC = re.compile(r"%(?:%|[-0+ #]*[0-9]*(?:\.[0-9]+)?([diouxXs]))")


def format_(ctx: HookContext, *args: str) -> str:
    """``format FORMAT ARGS...``: the arguments formatted as printf does,
    one argument per conversion (``%d %i %o %u %x %X %s``, with flags,
    width and precision; ``%%``). The integers are decimal (leading zeros
    allowed)."""
    if not args:
        raise BuiltinError("format: a format expected")
    fmt, values = args[0], list(args[1:])
    out, pos = [], 0
    while (start := fmt.find("%", pos)) >= 0:
        out.append(fmt[pos:start])
        m = _FORMAT_SPEC.match(fmt, start)
        if not m:
            raise BuiltinError(f"format: unsupported conversion in '{fmt}'"
                               " (only %d %i %o %u %x %X %s and %%)")
        if m.group(0) == "%%":
            out.append("%")
        else:
            if not values:
                raise BuiltinError(f"format: missing argument for '{m.group(0)}' in '{fmt}'")
            v = values.pop(0)
            spec = m.group(0)
            if m.group(1) == "s":
                out.append(spec % v)
            else:
                out.append(spec.replace("u", "d") % _int(v, "format"))
        pos = m.end()
    out.append(fmt[pos:])
    if values:
        raise BuiltinError(f"format: too many arguments for '{fmt}': {' '.join(values)}")
    return "".join(out)


def call(ctx: HookContext, name: str, args: list[str]) -> str:
    """Run built-in ``name`` with ``args``, return its output."""
    if name == "get-version":
        #  get-version [PLUG-IN]: the version of the module, or of a plug-in
        return get_module_version(ctx, args[0]) if args else get_version(ctx)
    if name == "get-build-type":
        return get_build_type(ctx, *args[:2])
    if name == "is-enabled":
        return is_enabled(ctx, *(args + ["", "", ""])[:3])[1]
    if name == "last-modified-directory":
        return last_modified_directory(ctx, *args[:1])
    if name == "get-os-inc-dir":
        return get_os_inc_dir(ctx, *args[:1])
    if name == "get-os-lib":
        return get_os_lib(ctx, *args[:1])
    if name == "get-os-lib-dir":
        return get_os_lib_dir(ctx, *args[:1])
    if name == "get-os-bin":
        return get_os_bin(ctx, *args[:1])
    if name == "output":
        return output(ctx, *args)
    if name == "get-os-bin-dir":
        return get_os_bin_dir(ctx, *args[:1])
    if name == "dirname":
        return dirname(ctx, *args[:1])
    if name == "command-path":
        return command_path(ctx, *args[:1])
    if name == "store-key":
        return store_key(ctx, *args[:1])
    if name == "basename":
        return basename(ctx, *args)
    if name == "ls":
        return ls(ctx, *args)
    if name == "module-dir":
        return module_dir(ctx, *args[:2])
    if name == "replace":
        return replace(ctx, *args)
    if name == "timestamp":
        return timestamp(ctx, *args)
    if name == "calc":
        return calc(ctx, *args)
    if name == "format":
        return format_(ctx, *args)
    if name == "uppercase":
        return " ".join(args).upper()
    if name == "lowercase":
        return " ".join(args).lower()
    raise BuiltinError(f"unknown function {name}")
