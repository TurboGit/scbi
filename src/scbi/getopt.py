"""The options of a command line parsed as util-linux ``getopt`` does
(GNU getopt_long, arguments permuted), without running it.

The driver and its tools parsed their options with ``getopt -u -o SHORT -l
LONGS -- ARGS`` (or without ``-u``, the output read with ``eval set --``):
the same parsing and the same error messages (``getopt: ...``), checked
against util-linux getopt by tests/unit/test_getopt.py.
"""

from __future__ import annotations

from scbi.bashcompat import words

NO_ARG, REQUIRED, OPTIONAL = 0, 1, 2


def _spec(name: str) -> tuple[str, int]:
    """A name of an option list and its argument: ``name``, ``name:``
    (required), ``name::`` (optional)."""
    if name.endswith("::"):
        return name[:-2], OPTIONAL
    if name.endswith(":"):
        return name[:-1], REQUIRED
    return name, NO_ARG


def _short_specs(short: str) -> dict[str, int]:
    specs: dict[str, int] = {}
    i = 0
    while i < len(short):
        c = short[i]
        i += 1
        if c == ":":
            continue
        kind = NO_ARG
        if short[i:i + 2] == "::":
            kind, i = OPTIONAL, i + 2
        elif short[i:i + 1] == ":":
            kind, i = REQUIRED, i + 1
        specs.setdefault(c, kind)
    return specs


def _long_specs(longs) -> list[tuple[str, int]]:
    if isinstance(longs, str):
        longs = [longs]
    specs: list[tuple[str, int]] = []
    for group in longs:
        for name in group.split(","):
            if name:
                specs.append(_spec(name))
    return specs


def getopt(args, short: str = "", longs=(), unquoted: bool = True) -> tuple[list[str], list[str]]:
    """``getopt [-u] -o SHORT -l LONGS -- ARGS``: (the output words, the
    error messages). The output is the options (with their argument), ``--``
    then the other arguments. With ``unquoted`` (``-u``) the output is split
    in words as the callers did (an empty argument is dropped, one with
    blanks split); otherwise the words are the ones of the quoted output
    (``eval set --``). The errors (``getopt: ...``) do not stop the
    parsing, as with getopt."""
    sspecs = _short_specs(short)
    lspecs = _long_specs(longs)
    opts: list[str] = []
    rest: list[str] = []
    errors: list[str] = []
    args = list(args)
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            rest += args[i:]
            break
        if a.startswith("--"):
            body = a[2:]
            name, eq, value = body.partition("=")
            exact = [s for s in lspecs if s[0] == name]
            found = exact[:1] or [s for s in lspecs if s[0].startswith(name)]
            if not found:
                errors.append(f"unrecognized option '{a}'")
                continue
            if len(found) > 1:
                cands = " ".join(f"'--{s[0]}'" for s in found)
                errors.append(f"option '{a}' is ambiguous; possibilities: {cands}")
                continue
            lname, kind = found[0]
            if kind == NO_ARG:
                if eq:
                    errors.append(f"option '--{lname}' doesn't allow an argument")
                    continue
                opts.append(f"--{lname}")
            elif kind == REQUIRED:
                if eq:
                    opts += [f"--{lname}", value]
                elif i < len(args):
                    opts += [f"--{lname}", args[i]]
                    i += 1
                else:
                    errors.append(f"option '--{lname}' requires an argument")
            else:
                opts += [f"--{lname}", value if eq else ""]
            continue
        if a.startswith("-") and a != "-":
            j = 1
            while j < len(a):
                c = a[j]
                j += 1
                kind = sspecs.get(c)
                if kind is None:
                    errors.append(f"invalid option -- '{c}'")
                    continue
                if kind == NO_ARG:
                    opts.append(f"-{c}")
                    continue
                attached = a[j:]
                if attached:
                    opts += [f"-{c}", attached]
                elif kind == OPTIONAL:
                    opts += [f"-{c}", ""]
                elif i < len(args):
                    opts += [f"-{c}", args[i]]
                    i += 1
                else:
                    errors.append(f"option requires an argument -- '{c}'")
                break
            continue
        rest.append(a)
    out = [*opts, "--", *rest]
    if unquoted:
        out = words(" ".join(out))
    return out, [f"getopt: {e}" for e in errors]


def error_text(errors: list[str]) -> str:
    """The error messages as getopt printed them."""
    return "".join(f"{e}\n" for e in errors)
