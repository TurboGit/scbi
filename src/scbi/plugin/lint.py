"""Checks of a YAML plug-in (scbi lint).

All the problems are reported, not only the first one: each section and
each hook (each qualifier of a hook) is validated on its own with the
loader (scbi.plugin.yamlfmt), plus checks the loader does not do.

Errors: unknown keys (typos), invalid structure or values, guards,
built-ins, environment actions. Warnings: empty hooks and variables not
known in a hook (not a parameter of the hook, not set by the plug-in or
the hook itself, not a driver or a usual environment variable).
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from scbi.modref import cli_prefix, obsolete_keyword, strip_host
from scbi.plugin import catalog, yamlfmt
from scbi.plugin.model import Commands, EnvOp, EnvOps, Guarded, LocalAssign, SourceEntry, Values, guarded_branches

ERROR = "error"
WARNING = "warning"


@dataclass(frozen=True)
class Issue:
    level: str
    where: str  # the hook (or section) concerned
    message: str
    #  position in the file (1-based, 0: unknown): scbi.plugin.lintpos
    line: int = 0
    column: int = 0


#  Values expected for some single-value hooks
CHOICES = {
    "out-of-tree": ("true", "false"),
    "only-explicit-build": ("true", "false"),
    "aggregate": ("direct", "recursive", "no"),
    #  false: documented to disable the propagation, works as no
    "propagate-version": ("version", "variant", "both", "no", "false"),
}

#  Variables usual in a build environment, never reported
STANDARD_VARS = frozenset([
    "PATH", "HOME", "PWD", "OLDPWD", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "LC_ALL",
    "LC_CTYPE", "TMPDIR", "TERM", "HOSTNAME", "HOSTTYPE", "OSTYPE", "MACHTYPE", "UID", "EUID",
    "IFS", "RANDOM", "SECONDS", "LINENO", "FUNCNAME", "BASH", "BASH_SOURCE", "BASH_VERSION",
    "BASH_REMATCH", "PIPESTATUS", "REPLY", "OPTARG", "OPTIND", "CC", "CXX", "CPP", "FC", "LD",
    "AR", "AS", "NM", "RANLIB", "STRIP", "CFLAGS", "CXXFLAGS", "CPPFLAGS", "FFLAGS", "LDFLAGS",
    "LIBS", "MAKE", "MAKEFLAGS", "DESTDIR", "PKG_CONFIG", "PKG_CONFIG_PATH", "LD_LIBRARY_PATH",
    "LIBRARY_PATH", "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH", "CPATH", "PYTHONPATH", "PYTHONHOME",
    "PERL5LIB", "GPR_PROJECT_PATH", "ADA_PROJECT_PATH", "ADA_INCLUDE_PATH", "ADA_OBJECTS_PATH",
    "CMAKE_PREFIX_PATH", "ACLOCAL_PATH", "MANPATH", "INFOPATH", "XDG_DATA_DIRS", "JAVA_HOME",
])

#  Driver variables visible in the hooks (besides SCBI_*)
DRIVER_VARS = frozenset(["log", "module", "variant", "VERSION_OK", "VERSION_ERROR"])

_REF = re.compile(r"\$(?:\{[#!]?)?([A-Za-z_][A-Za-z0-9_]*)")
_ASSIGN = re.compile(r"(?:^|[\s;&|(`])([A-Za-z_][A-Za-z0-9_]*)(?:\[[^\]]*\])?\+?=")
_DECL = re.compile(r"(?:^|[\s;&|(])(?:local|export|declare|readonly|typeset)((?:\s+-\w+)*)\s+([^;&|\n]*)")
_READ = re.compile(r"(?:^|[\s;&|(])read((?:\s+-[A-Za-z]+)*)\s+([A-Za-z_][A-Za-z0-9_ \t]*)")
_FOR = re.compile(r"(?:^|[\s;&|(])(?:for|select)\s+((?:[A-Za-z_][A-Za-z0-9_]*\s+)+)in\b")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*")
#  command language: VAR = value, export VAR = value
_CMD_ASSIGN = re.compile(r"(?m)^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s+\+?=(?:\s|$)")


def _strip_single_quotes(script: str) -> str:
    """The script without single-quoted strings and comments (no expansion
    there)."""
    out, i, n = [], 0, len(script)
    in_dq = False
    while i < n:
        c = script[i]
        if c == "\\" and i + 1 < n:
            out.append(script[i:i + 2])
            i += 2
            continue
        if c == '"':
            in_dq = not in_dq
        elif c == "'" and not in_dq:
            j = script.find("'", i + 1)
            i = n if j < 0 else j + 1
            out.append("''")
            continue
        elif c == "#" and not in_dq and (i == 0 or script[i - 1] in " \t\n;"):
            j = script.find("\n", i)
            i = n if j < 0 else j
            continue
        out.append(c)
        i += 1
    return "".join(out)


def referenced(text: str) -> list[str]:
    """Variables expanded in shell text (``$NAME``, ``${NAME...}``), in
    order, without duplicates; ``\\$`` is not an expansion."""
    names: list[str] = []
    for m in _REF.finditer(text):
        start = m.start()
        backslashes = 0
        while start - backslashes - 1 >= 0 and text[start - backslashes - 1] == "\\":
            backslashes += 1
        if backslashes % 2:
            continue
        if m.group(1) not in names:
            names.append(m.group(1))
    return names


def assigned(script: str) -> set[str]:
    """Variables set by a body (command language: ``VAR = ...``, ``export
    VAR = ...``, ``for NAME in ...:``, ``NAME=value`` words; and the shell
    forms: local/export/declare, read)."""
    names = {m.group(1) for m in _ASSIGN.finditer(script)}
    names.update(m.group(1) for m in _CMD_ASSIGN.finditer(script))
    for m in _DECL.finditer(script):
        for word in m.group(2).split():
            nm = _NAME.match(word)
            if nm:
                names.add(nm.group(0))
    for m in _READ.finditer(script):
        names.update(m.group(2).split())
    names.update(n for m in _FOR.finditer(script) for n in m.group(1).split())
    return names


def _all_params() -> dict[str, list[str]]:
    """Parameter -> hooks having it."""
    result: dict[str, list[str]] = {}
    for spec in catalog.HOOKS.values():
        for p in spec.params:
            if spec.name not in result.setdefault(p, []):
                result[p].append(spec.name)
    return result


ALL_PARAMS = _all_params()


class Linter:
    def __init__(self, name: str, data: dict, where: str, known: frozenset[str] = frozenset(),
                 find=None):
        self.name = name
        self.data = data
        self.where = where
        #  find(name): the YAML file of a plug-in, or None (the parents of
        #  an inheritance checked when given)
        self.find = find
        self.issues: list[Issue] = []
        self.plugin_vars: set[str] = set()
        self.function_refs: set[str] = set()
        #  the variables of the environment (settings of the environment
        #  file, passthrough variables): known in every hook
        self.known = known

    def error(self, where: str, msg: str) -> None:
        self.issues.append(Issue(ERROR, where, msg))

    def warning(self, where: str, msg: str) -> None:
        self.issues.append(Issue(WARNING, where, msg))

    def load(self, section: dict):
        """The loader on a part of the plug-in; its error reported."""
        try:
            return yamlfmt.from_data(self.name, section, self.name)
        except yamlfmt.FormatError as e:
            msg = str(e)
            prefix = f"{self.name}: " if msg.startswith(f"{self.name}: ") else ""
            first = msg[len(prefix):]
            where, _, text = first.partition(": ")
            if where.startswith(f"{self.name}."):
                where = where[len(self.name) + 1:]
            self.error(where if text else "plugin", text or first)
            return None

    # ------------------------------------------------------------ checks

    def run(self) -> list[Issue]:
        data = self.data
        if "plugin" in data and str(data["plugin"]) != self.name:
            self.error("plugin", f"plugin name {data['plugin']!r} does not match the file name {self.name!r}")

        header = {}
        for key in catalog.HEADER_KEYS:
            if key in data and key != "plugin":
                pdef = self.load({key: data[key]})
                header[key] = pdef
        if header.get("inherit") is not None:
            self.check_inherit(header["inherit"])
        fpdef = header.get("functions")
        #  the variables read by the functions of the plug-in
        self.function_refs: set[str] = set()
        for f in (fpdef.functions.values() if fpdef is not None else ()):
            self.function_refs.update(referenced(f.script))
        self.plugin_vars = {str(k) for k in (data.get("vars") or {})}
        self.plugin_vars |= self._env_defined()

        names = catalog.step_names()
        for key, value in data.items():
            key = str(key)
            if key in yamlfmt.RESERVED:
                continue
            if not catalog.is_hook(key):
                close = difflib.get_close_matches(key, names + list(yamlfmt.RESERVED), n=1)
                hint = f", did you mean {close[0]!r}?" if close else ""
                self.error(key, f"unknown hook {key!r}{hint}")
                continue
            self.check_hook(key, value)

        self.check_cli_prefixes()

        for hook in _DEP_HOOKS:
            if hook in data:
                self.check_duplicates(hook)

        for hook in ("build-depends", "tests-depends"):
            if hook in data and "depends" in data:
                self.check_also_depends(hook)

        if "source-tree" in data:
            self.check_source_tree()

        if "archive-sha256" in data:
            self.check_archive_sha256()

        #  the variables used in the values of vars (expanded in every
        #  hook: all the hook parameters are known)
        for name, value in (data.get("vars") or {}).items():
            texts = [str(i) for i in value] if isinstance(value, list) else [str(value or "")]
            for text in texts:
                self.check_names(f"vars.{name}", referenced(text), set(ALL_PARAMS), set(), other_params=False)

        #  a meta-module (modules, no sources) is not built: out-of-tree
        #  has no use
        if "modules" in data and "out-of-tree" in data and not ({"vcs", "archive"} & set(map(str, data))):
            self.warning("out-of-tree", "not used by a meta-module (no sources)")

        if fpdef is not None:
            for fname, f in fpdef.functions.items():
                known = set(f.params) | set(ALL_PARAMS)
                self.check_shell(f"function {fname}", f.script, known, other_params=False)
        return self.issues

    def check_duplicates(self, hook: str) -> None:
        """A module listed twice in a dependency hook: in one body, in
        common and in another qualifier (they are used together), or in
        all the variants (it belongs to common). Guarded items and
        computed names are not checked."""
        try:
            pdef = yamlfmt.from_data(self.name, {hook: self.data[hook]}, self.name)
        except yamlfmt.FormatError:
            return
        has_native = any(k.qualifier == "native" for k in pdef.hooks) or \
            "native" in (self.data.get("with-variants") or {})
        for cross in (False, True):
            #  qualifier -> {module: the words naming it}
            bodies: dict[str, dict[str, list[str]]] = {}
            for key, body in pdef.hooks.items():
                if key.cross != cross or not isinstance(body, Values):
                    continue
                q = key.qualifier or yamlfmt.PLAIN_KEY
                where = _qualified(hook, self.data[hook], q, cross)
                found: dict[str, list[str]] = {}
                for item in body.items:
                    if not isinstance(item, str):
                        continue
                    for w in item.split():
                        if "$" not in w:
                            found.setdefault(re.split(r"[/:]", w, maxsplit=1)[0], []).append(w)
                for m, words in found.items():
                    if len(words) > 1:
                        specs = "" if len(set(words)) == 1 else f" ({', '.join(dict.fromkeys(words))})"
                        self.warning(where, f"{m} is listed twice{specs}")
                bodies[q] = found
            common = bodies.get("common", {})
            for q, found in bodies.items():
                if q in ("common", "native"):
                    continue
                where = _qualified(hook, self.data[hook], q, cross)
                for m in found:
                    if m in common:
                        self.warning(where, f"{m} is also in common")
            variants = [q for q in bodies if q not in ("common", "native")]
            if len(variants) < 2 or (yamlfmt.PLAIN_KEY in variants and not has_native):
                continue
            first = bodies[variants[0]]
            for m, words in first.items():
                if m in common or not all(bodies[q].get(m) == words for q in variants[1:]):
                    continue
                todo = "move it to common" if "common" in bodies else "add a common hook with it"
                where = f"{hook}.cross" if cross else hook
                self.warning(where, f"{m} is in all the variants ({', '.join(variants)}): {todo}")

    def _dep_bodies(self, hook: str) -> dict[bool, dict[str, dict[str, str]]]:
        """The modules of a dependency hook: cross -> qualifier -> {the
        module with its variant, without version: its name}. The guarded
        items and the computed names are left out, as the native hooks."""
        result: dict[bool, dict[str, dict[str, str]]] = {False: {}, True: {}}
        try:
            pdef = yamlfmt.from_data(self.name, {hook: self.data[hook]}, self.name)
        except yamlfmt.FormatError:
            return result
        for key, body in pdef.hooks.items():
            q = key.qualifier or yamlfmt.PLAIN_KEY
            if q == "native" or not isinstance(body, Values):
                continue
            result[key.cross][q] = {w.split(":", 1)[0]: re.split(r"[/:]", w, maxsplit=1)[0]
                                    for item in body.items if isinstance(item, str)
                                    for w in item.split() if "$" not in w}
        return result

    def check_also_depends(self, hook: str) -> None:
        """A module of ``hook`` (build-depends, tests-depends) always in
        depends too: the environment of the build and of the tests has the
        one of depends. Only reported when sure, whatever the variant and
        the target. Not reported for build-depends: an OS package (the one
        of the host, in depends the one of the target) and the modules of a
        plug-in with a version hook (run without the environment of
        depends)."""
        build = hook == "build-depends"
        if build and "version" in self.data:
            return
        #  the hooks used by a native build and by a cross build (a cross
        #  hook replaces the one of the same qualifier)
        items, deps = self._dep_bodies(hook), self._dep_bodies("depends")
        used = {c: {**items[False], **(items[True] if c else {})} for c in (False, True)}
        dused = {c: {**deps[False], **(deps[True] if c else {})} for c in (False, True)}

        def named(bodies: dict) -> set[str]:
            return set(bodies) - {"common", "default", yamlfmt.PLAIN_KEY}

        def covered(q: str, m: str, cross: bool) -> bool:
            d = dused[cross]
            #  the plain hook is used when there is none for the variants
            plain = not named(d) or (q == yamlfmt.PLAIN_KEY and named(d) <= named(used[cross]))
            return m in d.get("common", ()) or m in d.get(q, ()) and q != yamlfmt.PLAIN_KEY or \
                plain and m in d.get(yamlfmt.PLAIN_KEY, ())

        what = "build" if build else "tests"
        for cross in (False, True):
            for q, found in items[cross].items():
                #  a cross hook: cross builds only; the others: native
                #  builds, and cross ones unless replaced
                builds = [True] if cross else [False] + ([True] if q not in items[True] else [])
                for m, name in found.items():
                    if build and (name.startswith("os@") or
                                  self.find is not None and self.find(strip_host(name)) is None):
                        continue
                    if all(covered(q, m, c) for c in builds):
                        self.warning(_qualified(hook, self.data[hook], q, cross),
                                     f"{m} is also in depends, used by the {what} too: not needed here")

    def check_inherit(self, pdef) -> None:
        """The custom hooks of an inheritance are hooks, its functions are
        functions of the parent (its own, or the ones it inherits by name),
        when the parent is found."""
        for inh in pdef.inherits:
            parent = _parent_functions(inh.parent, self.find) if self.find is not None else None
            for h in inh.custom_hooks:
                if not catalog.is_hook(h):
                    what = "a function, use functions:" if parent is not None and h in parent else "not a hook"
                    self.error("inherit", f"inherit from {inh.parent}: custom hook {h} is {what}")
            if parent is None:
                continue
            for f in inh.functions:
                if f not in parent:
                    self.error("inherit", f"inherit from {inh.parent}: no function {f}")

    def check_cli_prefixes(self) -> None:
        """purge@, force@ and keep@ are for the command line only, not in a
        dependency; the former versions keep and force."""
        for key in _DEP_HOOKS:
            if key not in self.data:
                continue
            try:
                pdef = yamlfmt.from_data(self.name, {key: self.data[key]}, self.name)
            except yamlfmt.FormatError:
                continue  # reported by check_hook
            for body in pdef.hooks.values():
                for text in _texts(body.items if isinstance(body, Values) else ()):
                    for w in text.split():
                        prefix = cli_prefix(w)
                        if prefix is not None:
                            self.error(key, f"{w}: {prefix} is only allowed on the command line")
                        obsolete = obsolete_keyword(w)
                        if obsolete is not None:
                            self.error(key, obsolete)

    def check_source_tree(self) -> None:
        """source-tree: each from a dependency (depends, build-depends, any
        qualifier), no two entries with the same target, no entry replaced
        by a later one, the sources of the module used."""
        def entries(items):
            for it in items:
                if isinstance(it, Guarded):
                    yield from entries(guarded_branches(it))
                elif isinstance(it, SourceEntry):
                    yield it

        try:
            tree = yamlfmt.from_data(self.name, {"source-tree": self.data["source-tree"]}, self.name)
        except yamlfmt.FormatError:
            return  # reported by check_hook
        deps: set[str] = set()
        for key in ("depends", "build-depends"):
            if key not in self.data:
                continue
            try:
                pdef = yamlfmt.from_data(self.name, {key: self.data[key]}, self.name)
            except yamlfmt.FormatError:
                continue
            for body in pdef.hooks.values():
                for text in _texts(body.items if isinstance(body, Values) else ()):
                    for w in text.split():
                        deps.add(re.split(r"[/:]", w, maxsplit=1)[0])
        own = False
        for key, body in tree.hooks.items():
            label = "source-tree" + (".cross" if key.cross else "") + (f".{key.qualifier}" if key.qualifier else "")
            found = list(entries(body.items if isinstance(body, Values) else ()))
            #  the module itself: no from, or its name
            own = own or any(not e.from_ or e.from_ == self.name for e in found)
            for e in found:
                if e.from_ and "$" not in e.from_ and e.from_ != self.name and e.from_ not in deps:
                    self.error(label, f"{e.from_} is not a dependency (depends, build-depends)")
            targets = [e.to for e in found]
            for to in sorted({t for t in targets if targets.count(t) > 1}):
                self.error(label, f"several entries copied to {to}")
            for i, e in enumerate(found):
                for later in found[i + 1:]:
                    if later.to != e.to and (later.to == "." or e.to.startswith(f"{later.to}/")):
                        self.warning(label, f"the entry of {e.from_ or 'the module'} ({e.to}) is replaced by"
                                     f" the later entry of {later.from_ or 'the module'} ({later.to})")
                        break
        if not own and ("vcs" in self.data or "archive" in self.data):
            self.warning("source-tree", "no entry for the sources of the module (from the module or no from):"
                         " unused")

    def check_archive_sha256(self) -> None:
        """archive-sha256: "<sha256>  <file>" lines (sha256sum), one SHA-256
        per file, an archive hook (or inherited)."""
        from scbi.sources.archive.fetch import parse_sha256

        try:
            pdef = yamlfmt.from_data(self.name, {"archive-sha256": self.data["archive-sha256"]}, self.name)
        except yamlfmt.FormatError:
            return  # reported by check_hook
        patterns = self._archive_files()
        for key, body in pdef.hooks.items():
            label = "archive-sha256" + (".cross" if key.cross else "") + (f".{key.qualifier}" if key.qualifier else "")
            sums: dict[str, str] = {}
            for text in _texts(body.items if isinstance(body, Values) else ()):
                if "$" in text:
                    continue
                entry = parse_sha256(text)
                if entry is None:
                    self.error(label, f"{text!r} is not '<sha256>  <file>' (as printed by sha256sum)")
                    continue
                digest, file = entry
                if sums.get(file, digest) != digest:
                    self.error(label, f"two different SHA-256 for {file}")
                sums[file] = digest
                if patterns and not any(rx.fullmatch(file) for _, rx in patterns):
                    files = ", ".join(sorted({p for p, _ in patterns}))
                    self.error(label, f"{file} is not an archive of the archive hook ({files})")
        if "archive" not in self.data and "inherit" not in self.data:
            self.warning("archive-sha256", "no archive hook")

    def _archive_files(self) -> list[tuple[str, re.Pattern]]:
        """The file fields of the archive hook of the plug-in (all its
        qualifiers) and their regular expressions: a variable ($VERSION...)
        or a command substitution matches any text. Empty without archive
        hook (inherited)."""
        if "archive" not in self.data:
            return []
        try:
            pdef = yamlfmt.from_data(self.name, {"archive": self.data["archive"]}, self.name)
        except yamlfmt.FormatError:
            return []
        out = []
        var = re.compile(r"\$\{[^}]*\}|\$\([^)]*\)|\$[A-Za-z_][A-Za-z0-9_]*")
        for body in pdef.hooks.values():
            items = body.items if isinstance(body, Values) else ()
            if len(items) < 5 or not isinstance(items[4], str):
                continue
            pattern = items[4]
            parts = var.split(pattern)
            out.append((pattern, re.compile(".+".join(re.escape(p) for p in parts))))
        return out

    def _env_defined(self) -> set[str]:
        """Variables set by the environment actions of the plug-in."""
        return env_vars(self.name, self.data, ("env", "build-env", "tests-env"))

    def check_hook(self, hook: str, value) -> None:
        """Each qualifier on its own, then the content of the bodies."""
        if yamlfmt._is_qualifier_map(hook, value):
            parts = []
            for q, body in value.items():
                if str(q) == yamlfmt.CROSS_KEY and yamlfmt._is_qualifier_map(hook, body):
                    for q2, body2 in body.items():
                        parts.append((f"{hook}.cross.{q2}", {hook: {"cross": {q2: body2}}}))
                else:
                    parts.append((f"{hook}.{q}", {hook: {q: body}}))
        else:
            parts = [(hook, {hook: value})]
        #  the local variables (NAME = ...) of the hook, known by all its
        #  items
        self.hook_locals: set[str] = set()
        for _, section in parts:
            try:
                pdef = yamlfmt.from_data(self.name, section, self.name)
            except yamlfmt.FormatError:
                continue
            for body in pdef.hooks.values():
                if isinstance(body, (Values, EnvOps)):
                    items = body.items if isinstance(body, Values) else body.ops
                    self.hook_locals |= {a.name for a in _locals(items)}
        #  the items of a list one by one: an error does not hide the next
        #  ones
        expanded = []
        for label, section in parts:
            body, path = _leaf(section, hook)
            if isinstance(body, list) and len(body) > 1:
                expanded += [(label, _replace_leaf(section, hook, path, [item])) for item in body]
            else:
                expanded.append((label, section))
        for label, section in expanded:
            pdef = self.load(section)
            if pdef is None:
                continue
            for body in pdef.hooks.values():
                self.check_body(hook, label, body)

    def check_body(self, hook: str, label: str, body) -> None:
        spec = catalog.spec(hook)
        known = set(spec.params)
        if isinstance(body, Commands):
            if not body.script.strip():
                self.warning(label, "defined but empty")
                return
            self.check_shell(label, body.script, known, other_params=True, hook=hook)
            return
        items = body.items if isinstance(body, Values) else body.ops
        if not items:
            self.warning(label, "defined but empty")
            return
        if isinstance(body, Values) and hook in CHOICES:
            for it in items:
                if isinstance(it, str) and "$" not in it and it.lower() not in CHOICES[hook]:
                    self.error(label, f"{it!r} is not one of {'/'.join(CHOICES[hook])}")
        if isinstance(body, Values) and hook == "targets":
            for it in items:
                for pattern in it.split() if isinstance(it, str) else ():
                    if not any(c in pattern for c in "*?[-$"):
                        self.error(label, f"{pattern!r} matches no target triplet (*{pattern}* ?)")
        if isinstance(body, Values) and hook == "isolate":
            for it in items:
                if (isinstance(it, str) and not it.startswith(("/", "$", "~"))
                        and it.lower() not in ("none", "network")):
                    self.error(label, f"{it!r} is not an absolute path, none nor network")
        local = {a.name for a in _locals(items)} | getattr(self, "hook_locals", set())
        for text in _texts(items):
            self.check_names(label, referenced(text), known, local, other_params=True, hook=hook)

    def check_shell(self, label: str, script: str, known: set[str], other_params: bool,
                    hook: str = "") -> None:
        script = _write_blocks(script)
        text = _strip_single_quotes(script)
        self.check_names(label, referenced(text), known, assigned(text), other_params, hook)
        for line in _bad_log_levels(script):
            self.error(label, f"line {line}: log: level must be an integer >= 1")
        for line, name, opts in _builtin_options(script):
            self.error(label, f"line {line}: {name}: no option supported: {' '.join(opts)}")
        for n, ln in enumerate(script.split("\n"), 1):
            m = _FORMER_RECORDS.search(ln)
            if m and not ln.lstrip().startswith("#"):
                self.warning(label, f"line {n}: {m.group(1)}: this file of the sandbox no longer exists,"
                                    " use build-info or source-refs")
        for line, tool, builtin in _builtin_candidates(script):
            self.warning(label, f"line {line}: {tool} could be the built-in {builtin}"
                                " (restricted to the sandbox)")
        #  a variable set and never read (the functions of the plug-in see
        #  the variables of their caller: one read there counts)
        used = set(referenced(script)) | self.function_refs
        for line, name in _unused_assignments(script, used):
            self.warning(label, f"line {line}: variable {name} is set but never used")

    def check_names(self, label: str, names: list[str], known: set[str], local: set[str],
                    other_params: bool, hook: str = "") -> None:
        for name in names:
            if (name in known or name in local or name in self.plugin_vars or name.startswith("SCBI_")
                    or name in STANDARD_VARS or name in DRIVER_VARS or name in self.known):
                continue
            if other_params and name in ALL_PARAMS:
                hooks = ", ".join(ALL_PARAMS[name])
                self.warning(label, f"{name} is a parameter of {hooks}, not of {hook}")
            else:
                self.warning(label, f"variable {name} is not known in this hook")


def _unused_assignments(script: str, used: set[str]) -> list[tuple[int, str]]:
    """(line, name) of the first assignment (``NAME = ...``, not
    exported) of each variable of a body never read (``$NAME`` nowhere in
    ``used``); none for a body with a syntax error (reported elsewhere)."""
    from scbi.hooks import cmdlang

    try:
        body = cmdlang.parse(script, 1)
    except cmdlang.CmdSyntaxError:
        return []
    found: dict[str, int] = {}

    def walk(steps) -> None:
        for step in steps or ():
            if isinstance(step, cmdlang.Assign):
                if not step.export and step.name not in used:
                    found.setdefault(step.name, step.line)
            elif isinstance(step, cmdlang.If):
                for _, b in step.branches:
                    walk(b)
                walk(step.orelse)
            elif isinstance(step, cmdlang.For):
                walk(step.body)

    walk(body)
    return [(line, name) for name, line in found.items()]


_WRITE = re.compile(r"^(\s*)(write|append|write-raw|append-raw)\s+.+:\s*$")


def _write_blocks(script: str) -> str:
    """The body with the text of its write blocks as the linter sees it:
    nothing in a raw block (write-raw, append-raw: no expansion), the
    quotes of the other ones made blanks (literal there, as in a
    here-document: not the start of a quoted string). The lines are kept
    (the line numbers of the messages)."""
    lines = script.split("\n")
    out: list[str] = []
    block: tuple[int, bool] | None = None  # indentation of the header, raw
    for line in lines:
        indent = len(line) - len(line.lstrip())
        if block is not None and (not line.strip() or indent > block[0]):
            out.append("" if block[1] else line.replace("'", " ").replace('"', " "))
            continue
        block = None
        m = _WRITE.match(line)
        if m:
            block = (len(m.group(1)), m.group(2).endswith("-raw"))
        out.append(line)
    return "\n".join(out)


def _builtin_candidate(texts: list[str]) -> str | None:
    """The built-in replacing the command ``texts`` (its words): ``copy``
    for ``cp [-r|-R] SOURCE... DEST``, ``delete`` for ``rm [-f] PATH...``,
    ``delete-tree`` for ``rm -r|-fr... PATH...``, ``sync-tree`` for ``rsync
    -a[vz] [--delete] [--exclude=P] SOURCE... DEST``, ``edit-file`` for
    ``sed -i [-e] SCRIPT... FILE``, ``make-dir`` for ``mkdir [-p]
    DIR...``, ``link-dir`` for ``ln -s[fn] TARGET... LINK``, ``move`` for
    ``mv SOURCE... DEST``; None for other options."""
    tool = texts[0] if texts else ""
    if tool == "sed":
        #  sed -i SCRIPT FILE, sed -i -e SCRIPT [-e SCRIPT]... FILE
        rest, scripts = texts[1:], 0
        if not rest or rest[0] != "-i":
            return None
        rest = rest[1:]
        while len(rest) >= 2 and rest[0] == "-e":
            scripts, rest = scripts + 1, rest[2:]
        if not scripts and rest and not rest[0].startswith("-"):
            scripts, rest = 1, rest[1:]
        return "edit-file" if scripts and len(rest) >= 1 and not any(w.startswith("-") for w in rest) else None
    if tool == "rsync":
        opts = [w for w in texts[1:] if w.startswith("-")]
        args = [w for w in texts[1:] if not w.startswith("-")]
        short = [o for o in opts if not o.startswith("--")]
        long_ok = all(o == "--delete" or o.startswith("--exclude=") for o in opts if o.startswith("--"))
        flags = "".join(o[1:] for o in short)
        if len(args) >= 2 and "a" in flags and set(flags) <= {"a", "v", "z"} and long_ok:
            return "sync-tree"
        return None
    opts = [w for w in texts[1:] if w.startswith("-")]
    args = [w for w in texts[1:] if not w.startswith("-")]
    flags = "".join(o[1:] for o in opts)
    if any(o == "-" or o.startswith("--") for o in opts):
        return None
    if tool == "mkdir" and args and set(flags) <= {"p"}:
        return "make-dir"
    if tool == "ln" and len(args) >= 2 and "s" in flags and set(flags) <= {"s", "f", "n"}:
        return "link-dir"
    if tool == "mv" and len(args) >= 2 and not flags:
        return "move"
    if tool == "cp" and len(args) >= 2 and set(flags) <= {"r", "R"}:
        return "copy"
    if tool == "rm" and args and set(flags) <= {"f", "r", "R"}:
        return "delete-tree" if set(flags) & {"r", "R"} else "delete"
    return None


def _builtin_candidates(script: str) -> list[tuple[int, str, str]]:
    """The ``cp``, ``rm``, ``rsync``, ``sed -i``, ``mkdir``, ``ln -s`` and
    ``mv`` commands (alone in their pipeline, without redirection) which the
    built-ins ``copy``, ``delete``, ``delete-tree``, ``sync-tree``,
    ``edit-file``, ``make-dir``, ``link-dir`` and ``move`` can replace:
    (line, command, built-in)."""
    from scbi.hooks import cmdlang

    try:
        body = cmdlang.parse(script, 1)
    except cmdlang.CmdSyntaxError:
        return []
    found: list[tuple[int, str, str]] = []

    def walk(steps) -> None:
        for step in steps or ():
            if isinstance(step, cmdlang.AndOr):
                for pipeline in (step.first, *(p for _, p in step.rest)):
                    if len(pipeline.commands) != 1 or pipeline.commands[0].redirects:
                        continue
                    texts = [cmdlang._word_text(w) for w in pipeline.commands[0].words]
                    builtin = _builtin_candidate(texts)
                    if builtin:
                        found.append((step.line, texts[0], builtin))
            elif isinstance(step, cmdlang.If):
                for _, b in step.branches:
                    walk(b)
                walk(step.orelse)
            elif isinstance(step, cmdlang.For):
                walk(step.body)

    walk(body)
    return found


#  the files of the sandbox replaced by state.yaml (scbi.state), in a path
_FORMER_RECORDS = re.compile(r"/(source-ref|source-id|build-id|build-deps)(?![\w./-])")

#  the built-ins without options (an argument starting with - is refused
#  when the hook runs: scbi.hooks.cmdlang)
NO_OPTION_BUILTINS = ("copy", "delete", "delete-tree", "move", "make-dir", "link-dir", "format-line",
                      "source-refs")


def _builtin_options(script: str) -> list[tuple[int, str, list[str]]]:
    """The built-ins without options given some, literally (``make-dir -p
    DIR``): (line, built-in, options)."""
    from scbi.hooks import cmdlang

    try:
        body = cmdlang.parse(script, 1)
    except cmdlang.CmdSyntaxError:
        return []
    found: list[tuple[int, str, list[str]]] = []

    def walk(steps) -> None:
        for step in steps or ():
            if isinstance(step, cmdlang.AndOr):
                for pipeline in (step.first, *(p for _, p in step.rest)):
                    for cmd in pipeline.commands:
                        texts = [cmdlang._word_text(w) for w in cmd.words]
                        if texts and texts[0] in NO_OPTION_BUILTINS:
                            opts = [t for t in texts[1:] if t.startswith("-")]
                            if opts:
                                found.append((step.line, texts[0], opts))
            elif isinstance(step, cmdlang.If):
                for _, b in step.branches:
                    walk(b)
                walk(step.orelse)
            elif isinstance(step, cmdlang.For):
                walk(step.body)

    walk(body)
    return found


def _bad_log_levels(script: str) -> list[int]:
    """The lines of the ``log`` commands whose level, given literally, is
    not an integer >= 1 (a syntax error of the body is reported
    elsewhere)."""
    from scbi.hooks import cmdlang

    try:
        body = cmdlang.parse(script, 1)
    except cmdlang.CmdSyntaxError:
        return []
    lines: list[int] = []

    def walk(steps) -> None:
        for step in steps or ():
            if isinstance(step, cmdlang.AndOr):
                for pipeline in (step.first, *(p for _, p in step.rest)):
                    for cmd in pipeline.commands:
                        texts = [cmdlang._word_text(w) for w in cmd.words]
                        if texts[:1] == ["log"]:
                            level = texts[1] if len(texts) > 1 else ""
                            if "$" not in level and not (level.isdigit() and int(level) >= 1):
                                lines.append(step.line)
            elif isinstance(step, cmdlang.If):
                for _, b in step.branches:
                    walk(b)
                walk(step.orelse)
            elif isinstance(step, cmdlang.For):
                walk(step.body)

    walk(body)
    return lines


def env_vars(name: str, data: dict, keys) -> set[str]:
    """Variables set by the environment actions of the hooks ``keys`` of
    a plug-in (all qualifiers, guarded actions included; for ``env``, the
    environment of the with-variants too)."""
    names: set[str] = set()

    def walk(items) -> None:
        for it in items:
            if isinstance(it, Guarded):
                walk(guarded_branches(it))
            elif isinstance(it, EnvOp) and it.args and it.verb not in ("import", "make-dir"):
                nm = _NAME.match(it.args[0])
                if nm:
                    names.add(nm.group(0))

    for key in keys:
        if key in data:
            try:
                pdef = yamlfmt.from_data(name, {key: data[key]}, name)
            except yamlfmt.FormatError:
                continue
            for body in pdef.hooks.values():
                if isinstance(body, EnvOps):
                    walk(body.ops)
    #  the environment of the with-variants (native...) is the env of
    #  the module for that variant
    if "env" in keys and "with-variants" in data:
        try:
            pdef = yamlfmt.from_data(name, {"with-variants": data["with-variants"]}, name)
        except yamlfmt.FormatError:
            return names
        for wv in pdef.with_variants:
            walk(wv.env)
    return names


_DEP_HOOKS = ("depends", "build-depends", "tests-depends", "modules")


def _qualified(hook: str, value, qualifier: str, cross: bool) -> str:
    """The ``where`` of a qualifier of a hook whose value is ``value``
    (``depends.gui``, ``depends.cross.gui``), as written: a plain body not
    in a qualifier map is the hook (or its ``cross``) alone."""
    parts = [hook]
    if cross:
        parts.append("cross")
        value = value.get(yamlfmt.CROSS_KEY) if isinstance(value, dict) else None
    if qualifier != yamlfmt.PLAIN_KEY or (isinstance(value, dict) and yamlfmt._is_qualifier_map(hook, value)):
        parts.append(qualifier)
    return ".".join(parts)


def _parent_functions(name: str, find) -> set[str] | None:
    """The functions of the YAML plug-in ``name``: its own and the ones
    it inherits by name; None when it is not found or not read."""
    path = find(name)
    if path is None:
        return None
    try:
        data = yaml.load(Path(path).read_text(encoding="utf-8", errors="replace"), Loader=yamlfmt._Loader)
        pdef = yamlfmt.from_data(name, {k: data[k] for k in ("inherit", "functions") if k in data}, name)
    except (OSError, yaml.YAMLError, yamlfmt.FormatError, TypeError):
        return None
    return set(pdef.functions) | {f for inh in pdef.inherits for f in inh.functions}


def _related(name: str, data: dict) -> tuple[list[str], list[str]]:
    """The dependencies (modules of the dependency hooks, all qualifiers,
    guarded items included; os@- packages and computed names left out,
    host@ removed)
    and the inherited plug-ins of a plug-in."""
    deps: list[str] = []

    def walk(items) -> None:
        for it in items:
            if isinstance(it, Guarded):
                walk(guarded_branches(it))
            elif isinstance(it, str):
                for w in it.split():
                    if "$" not in w and not w.startswith("os@-"):
                        deps.append(re.split(r"[/:@]", strip_host(w), maxsplit=1)[0])

    for key in _DEP_HOOKS:
        if key in data:
            try:
                pdef = yamlfmt.from_data(name, {key: data[key]}, name)
            except yamlfmt.FormatError:
                continue
            for body in pdef.hooks.values():
                if isinstance(body, Values):
                    walk(body.items)
    parents: list[str] = []
    if "inherit" in data:
        try:
            parents = [i.parent for i in yamlfmt.from_data(name, {"inherit": data["inherit"]}, name).inherits]
        except yamlfmt.FormatError:
            pass
    return [d for d in deps if d], parents


def dependency_vars(name: str, data: dict, find) -> frozenset[str]:
    """The variables a plug-in gets from the plug-ins it uses: the ``env``
    hooks of its dependencies (recursively, the modules of the
    meta-modules included) and, for its parents (inherit), their variables
    and environment hooks. ``find(name)``: the YAML file of a plug-in, or
    None. A union over all the variants: unknown files are ignored."""
    known: set[str] = set()
    seen: set[str] = {name}

    def load(n: str):
        path = find(n)
        if path is None:
            return None
        try:
            d = yaml.load(Path(path).read_text(encoding="utf-8", errors="replace"), Loader=yamlfmt._Loader)
        except (OSError, yaml.YAMLError):
            return None
        return d if isinstance(d, dict) else None

    #  (plug-in, its data, kind): "dep" gives its env hook, "parent" all
    todo: list[tuple[str, dict, str]] = [(name, data, "self")]
    while todo:
        n, d, kind = todo.pop()
        if kind == "dep":
            known |= env_vars(n, d, ("env",))
        elif kind == "parent":
            known |= {str(k) for k in (d.get("vars") or {})}
            known |= env_vars(n, d, ("env", "build-env", "tests-env"))
        deps, parents = _related(n, d)
        for m, k in [(p, "parent" if kind in ("self", "parent") else "dep") for p in parents] + \
                [(m, "dep") for m in deps]:
            if m in seen:
                continue
            seen.add(m)
            md = load(m)
            if md is not None:
                todo.append((m, md, k))
    return frozenset(known)


def _leaf(section: dict, hook: str):
    """The body in a one-hook section and the keys leading to it."""
    value, path = section[hook], []
    while isinstance(value, dict) and len(value) == 1 and yamlfmt._is_qualifier_map(hook, value):
        (k, value), = value.items()
        path.append(k)
    return value, path


def _replace_leaf(section: dict, hook: str, path: list, body) -> dict:
    if not path:
        return {hook: body}
    inner: object = body
    for k in reversed(path):
        inner = {k: inner}
    return {hook: inner}


def _texts(items) -> list[str]:
    out: list[str] = []
    for it in items:
        if isinstance(it, Guarded):
            out += _texts(guarded_branches(it))
        elif isinstance(it, EnvOp):
            out += [a for a in it.args if it.verb != "import"] or []
            if it.verb == "import" and it.args:
                out.append(it.args[0])
        elif isinstance(it, LocalAssign):
            out.append(it.text)
        elif isinstance(it, SourceEntry):
            out += [it.from_, it.to, *it.exclude]
        elif isinstance(it, str):
            out.append(it)
    return out


def _locals(items) -> list[LocalAssign]:
    out: list[LocalAssign] = []
    for it in items:
        if isinstance(it, Guarded):
            out += _locals(guarded_branches(it))
        elif isinstance(it, LocalAssign):
            out.append(it)
    return out


def lint_text(name: str, text: str, where: str = "", known: frozenset[str] = frozenset(),
              find=None) -> list[Issue]:
    """The issues of the YAML plug-in ``name`` (its text); ``known``: the
    variables of the environment (settings of the environment file...);
    ``find(name)``: the YAML file of a plug-in, or None (Linter)."""
    from scbi.plugin.lintpos import locate

    try:
        data = yaml.load(text, Loader=yamlfmt._Loader) or {}
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None) or getattr(e, "context_mark", None)
        line, column = (mark.line + 1, mark.column + 1) if mark is not None else (1, 1)
        return [Issue(ERROR, "yaml", " ".join(str(e).split()), line, column)]
    if not isinstance(data, dict):
        return [Issue(ERROR, "yaml", "a mapping is expected", 1, 1)]
    return locate(text, Linter(name, data, where or name, known, find).run())
