"""The OS packages table: the distributions and the ``os@-`` aliases.

One YAML file per layer (``.os-packages.yaml``), organised per alias:

    distributions:
      deb:
        family: dpkg
        id: [debian]
      rky:
        family: rpm
        id: [rocky]
    packages:
      os@-boost-dev:
        dpkg: libboost-all-dev
        rpm: boost-devel
        rhl: boost
        deb~12: libboost1.81-all-dev

- ``distributions``: the acronym of each distribution (``SCBI_OS_NAME``),
  its family (``dpkg``, ``rpm``, ``pacman``: how its packages are queried,
  ``SCBI_OS_FAMILY``), the os-release ``ID`` values it is detected by
  (``id``), a ``description``, and for ``scbi package`` the Repology
  repositories (``repology``, ``{major}`` / ``{minor}`` substituted by the
  version, ``repology-version`` when it is not the running distribution),
  and the target triplets of a cross build whose OS packages are the
  ones of the distribution (``targets``, shell patterns: the target
  distribution, its packages installed in a sysroot), and for ``scbi
  sysroot`` the repository of its packages (``repository``, a URL), the
  package of its signing keys (``keyring``, the URL of the package
  without version), the directory of the packages in the sysroot
  (``prefix``) and the packages assumed installed when installing (never
  installed in the sysroot: ``assume-installed``, e.g. the toolchain of
  the distribution, whose files would hide the ones of the cross
  compiler), the names with inner capitals its headers are included by
  (``header-aliases``, for a Windows target: ``WinSock2.h`` for
  ``winsock2.h``).
- ``packages``: for each alias the packages (words or a list) of a family,
  of a distribution or of a version of a distribution (``deb~12``,
  ``deb~12.4``); the most specific key wins. An empty value is no package.
  An alias known by the table but without value for a distribution is
  known with no package (not a missing alias).

The layers, read in order, the later ones overriding the earlier ones
(per alias and per key, per distribution and per field):
``$SCBI_PLUGINS/.os-packages.yaml``, ``$SCBI_PLUGINS/.os-packages-<id>.yaml``,
then ``.scbi-os-packages.yaml`` and ``.scbi-os-packages-<id>.yaml`` in
``$SCBI_BDIR`` then in the current directory.

The detection of the distribution: the os-release ``ID`` among the ``id``
of the distributions, else the first word of ``ID_LIKE`` which is.
"""

from __future__ import annotations

import fnmatch
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from scbi.plugin import yamlfmt, yamlwrite

FILE = ".os-packages.yaml"
TOP_KEYS = ("distributions", "packages")
DIST_FIELDS = ("family", "id", "description", "repology", "repology-version", "targets",
               "repository", "keyring", "prefix", "assume-installed",
               "header-aliases")
#  the families the driver knows how to query (scbi.ospkg.FAMILIES)
FAMILIES = ("dpkg", "rpm", "pacman")
ALIAS_RE = re.compile(r"^os@-\S+$")
VERSION_KEY_RE = re.compile(r"^([^~\s]+)~([0-9]+(?:\.[0-9]+)?)$")


class TableError(Exception):
    pass


@dataclass
class Distribution:
    name: str
    family: str = ""
    ids: list[str] = field(default_factory=list)
    description: str = ""
    repology: list[str] = field(default_factory=list)
    repology_version: str = ""
    targets: list[str] = field(default_factory=list)
    repository: str = ""
    keyring: str = ""
    prefix: str = ""
    assume_installed: list[str] = field(default_factory=list)
    header_aliases: list[str] = field(default_factory=list)


@dataclass
class Issue:
    where: str  # "file:line" or "file"
    message: str
    error: bool = True


@dataclass
class OsTable:
    distributions: dict[str, Distribution] = field(default_factory=dict)
    #  alias -> key (family, distribution, dist~version) -> packages
    packages: dict[str, dict[str, str]] = field(default_factory=dict)

    # -------------------------------------------------------- queries

    def family(self, name: str) -> str:
        dist = self.distributions.get(name)
        return dist.family if dist else ""

    def families(self) -> list[str]:
        """The families of the distributions, in order of appearance."""
        out: list[str] = []
        for dist in self.distributions.values():
            if dist.family and dist.family not in out:
                out.append(dist.family)
        return out

    def members(self, family: str) -> list[str]:
        return [n for n, d in self.distributions.items() if d.family == family]

    def detect(self, os_id: str, id_like: list[str]) -> str:
        """The distribution of an os-release ID / ID_LIKE, "none" if
        unknown."""
        for candidate in [os_id] + list(id_like):
            if not candidate:
                continue
            for name, dist in self.distributions.items():
                if candidate in dist.ids:
                    return name
        return "none"

    def target(self, triplet: str) -> str:
        """The distribution whose packages are the ones of the target
        ``triplet`` of a cross build (a pattern of its ``targets``), ""
        if none."""
        for name, dist in self.distributions.items():
            if any(fnmatch.fnmatchcase(triplet, pattern) for pattern in dist.targets):
                return name
        return ""

    def value(self, alias: str, name: str, version: str = "", family: str = "") -> str | None:
        """The packages of ``alias`` on distribution ``name`` (None: the
        alias is not in the table)."""
        entry = self.packages.get(alias)
        if entry is None:
            return None
        for key in lookup_keys(name, version, family or self.family(name)):
            if key in entry:
                return entry[key]
        return ""

    def aliases(self, name: str, version: str = "", family: str = "") -> dict[str, str]:
        """SCBI_ALIAS: every alias of the table and its packages on the
        distribution ``name``."""
        keys = lookup_keys(name, version, family or self.family(name))
        out: dict[str, str] = {}
        for alias, entry in self.packages.items():
            value = ""
            for key in keys:
                if key in entry:
                    value = entry[key]
                    break
            out[alias] = " ".join(value.split())
        return out

    # -------------------------------------------------------- building

    def merge(self, data: dict) -> None:
        """Add a layer (already checked by `check_data`)."""
        for name, fields in (data.get("distributions") or {}).items():
            dist = self.distributions.setdefault(name, Distribution(name))
            fields = fields or {}
            if "family" in fields:
                dist.family = fields["family"]
            if "id" in fields:
                dist.ids = _words(fields["id"])
            if "description" in fields:
                dist.description = fields["description"]
            if "repology" in fields:
                dist.repology = _words(fields["repology"])
            if "repology-version" in fields:
                dist.repology_version = fields["repology-version"]
            if "targets" in fields:
                dist.targets = _words(fields["targets"])
            for k in ("repository", "keyring", "prefix"):
                if k in fields:
                    setattr(dist, k, fields[k])
            if "assume-installed" in fields:
                dist.assume_installed = _words(fields["assume-installed"])
            if "header-aliases" in fields:
                dist.header_aliases = _words(fields["header-aliases"])
        for alias, entry in (data.get("packages") or {}).items():
            target = self.packages.setdefault(alias, {})
            for key, value in (entry or {}).items():
                target[key] = " ".join(_words(value))


def lookup_keys(name: str, version: str, family: str) -> list[str]:
    """The keys of an alias entry for a distribution, the most specific
    first: ``name~major.minor``, ``name~major``, ``name``, ``family``."""
    keys: list[str] = []
    m = re.search(r"([0-9]+)(\.([0-9]+))?", version or "")
    if m:
        if m.group(3):
            keys.append(f"{name}~{m.group(1)}.{m.group(3)}")
        keys.append(f"{name}~{m.group(1)}")
    keys.append(name)
    if family and family != name:
        keys.append(family)
    return keys


def _words(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [w for v in value for w in str(v).split()]
    return str(value).split()


# ------------------------------------------------------------ reading


def load_data(text: str, where: str = ""):
    """The data of a layer (every scalar a string)."""
    try:
        data = yaml.load(text, Loader=yamlfmt._Loader)
    except yaml.YAMLError as e:
        raise TableError(f"{where}: {' '.join(str(e).split())}") from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise TableError(f"{where}: a mapping is expected")
    return data


def _line_of(text: str) -> dict[tuple, int]:
    """Path of the keys -> line (1-based)."""
    out: dict[tuple, int] = {}
    try:
        node = yaml.compose(text, Loader=yamlfmt._Loader)
    except yaml.YAMLError:
        return out

    def walk(n, path):
        if isinstance(n, yaml.MappingNode):
            for k, v in n.value:
                p = path + (k.value,)
                out.setdefault(p, k.start_mark.line + 1)
                walk(v, p)

    walk(node, ())
    return out


def check_data(data: dict, text: str = "", where: str = "", known: OsTable | None = None,
               extra: tuple[str, ...] = ()) -> list[Issue]:
    """The issues of a layer. ``known``: the table of the layers read
    before (the distributions and families it defines are known);
    ``extra``: other keys accepted in the aliases (the fake distribution
    of the testsuite)."""
    lines = _line_of(text) if text else {}
    issues: list[Issue] = []

    def add(path: tuple, msg: str, error: bool = True) -> None:
        line = lines.get(path)
        issues.append(Issue(f"{where}:{line}" if line else where, msg, error))

    for key in data:
        if key not in TOP_KEYS:
            add((key,), f"unknown key {key!r} (expected: {', '.join(TOP_KEYS)})")
    dists = data.get("distributions")
    names = dict(known.distributions) if known else {}
    if dists is not None and not isinstance(dists, dict):
        add(("distributions",), "distributions: a mapping is expected")
        dists = {}
    for name, fields in (dists or {}).items():
        p = ("distributions", name)
        if not re.match(r"^[a-z][a-z0-9]*$", name):
            add(p, f"distribution {name!r}: a lowercase word is expected")
        if name in FAMILIES:
            add(p, f"distribution {name!r}: a family has this name")
        if fields is None:
            fields = {}
        if not isinstance(fields, dict):
            add(p, f"distribution {name}: a mapping is expected")
            continue
        for k, v in fields.items():
            if k not in DIST_FIELDS:
                add(p + (k,), f"distribution {name}: unknown field {k!r} (expected: {', '.join(DIST_FIELDS)})")
            elif k in ("family", "description", "repology-version", "repository", "keyring",
                       "prefix") and not isinstance(v, str):
                add(p + (k,), f"distribution {name}: {k}: a string is expected")
            elif k in ("id", "repology", "targets", "assume-installed", "header-aliases") and not isinstance(v, (str, list)):
                add(p + (k,), f"distribution {name}: {k}: a list is expected")
        family = fields.get("family", names[name].family if name in names else "")
        if not family:
            add(p, f"distribution {name}: no family")
        elif isinstance(family, str) and family not in FAMILIES:
            add(p + ("family",), f"distribution {name}: unknown family {family!r} "
                f"(expected: {', '.join(FAMILIES)})")
        names[name] = Distribution(name, family if isinstance(family, str) else "")
    families = set(FAMILIES) | set(extra)
    pkgs = data.get("packages")
    if pkgs is not None and not isinstance(pkgs, dict):
        add(("packages",), "packages: a mapping is expected")
        pkgs = {}
    for alias, entry in (pkgs or {}).items():
        p = ("packages", alias)
        if not ALIAS_RE.match(alias):
            add(p, f"alias {alias!r}: os@-<name> expected")
        if entry is None:
            continue
        if not isinstance(entry, dict):
            add(p, f"{alias}: a mapping of families / distributions is expected")
            continue
        for key, value in entry.items():
            m = VERSION_KEY_RE.match(key)
            base = m.group(1) if m else key
            if base not in names and not (base in families and not m):
                add(p + (key,), f"{alias}: unknown family or distribution {key!r}")
            if isinstance(value, list):
                if not all(isinstance(v, str) for v in value):
                    add(p + (key,), f"{alias}: {key}: package names are expected")
            elif not isinstance(value, str):
                add(p + (key,), f"{alias}: {key}: package names are expected")
            elif m is None and base in names and names[base].family in entry and \
                    " ".join(value.split()) == " ".join(_words(entry[names[base].family])):
                add(p + (key,), f"{alias}: {key}: same value as its family {names[base].family}", error=False)
    return issues


def layer_files(plugins: str, bdir: str, cwd: str) -> list[Path]:
    """The files of the layers, in order (the existing ones)."""
    out: list[Path] = []

    def add(directory: str, base: str) -> None:
        if not directory:
            return
        d = Path(directory)
        main = d / f"{base}.yaml"
        for f in [main] + sorted(d.glob(f"{base}-*.yaml")):
            if f.is_file() and f not in out:
                out.append(f)

    add(plugins, ".os-packages")
    add(bdir, ".scbi-os-packages")
    add(cwd, ".scbi-os-packages")
    return out


def load(files: list[Path], extra: tuple[str, ...] = ()) -> tuple[OsTable, list[Issue]]:
    """The table of the layers; the layers with errors are skipped
    (``extra``: see `check_data`)."""
    table = OsTable()
    issues: list[Issue] = []
    for f in files:
        try:
            text = f.read_text(errors="replace")
            data = load_data(text, str(f))
        except (OSError, TableError) as e:
            issues.append(Issue(str(f), str(e)))
            continue
        found = check_data(data, text, str(f), table, extra)
        issues += found
        if any(i.error for i in found):
            continue
        table.merge(data)
    return table, issues


# ------------------------------------------------------------ factoring


def factor(values: dict[str, str], table: OsTable) -> dict[str, str]:
    """An alias entry from the packages of each distribution (``values``:
    distribution -> packages, "" none): the most common value of the
    members of a family is the family value, the members with another value
    are overrides. A family is left out when its value is none; the value of
    a family of a single distribution is given for the distribution."""
    entry: dict[str, str] = {}
    for family in table.families():
        members = [n for n in table.members(family) if n in values]
        if not members:
            continue
        if len(table.members(family)) == 1:
            if values[members[0]]:
                entry[members[0]] = values[members[0]]
            continue
        counts = Counter(values[n] for n in members)
        top = max(counts.values())
        #  on a tie the value of the first member
        common = next(values[n] for n in members if counts[values[n]] == top)
        if common:
            entry[family] = common
        for n in members:
            if values[n] != common:
                entry[n] = values[n]
    for key, value in values.items():
        if key not in table.distributions:
            entry[key] = value
    return entry


# ------------------------------------------------------------ writing


def _order(table_keys: list[str]):
    """The canonical order of the keys of the mapping at a path."""
    rank_dist = {k: i for i, k in enumerate(DIST_FIELDS)}

    def keys_order(path: tuple, value: dict):
        if not path:
            return lambda k: (TOP_KEYS.index(k) if k in TOP_KEYS else len(TOP_KEYS), k)
        if path[0] == "packages" and len(path) == 1:
            return lambda k: (0, k)
        if path[0] == "packages" and len(path) == 2:
            return lambda k: _entry_rank(k, table_keys)
        if path[0] == "distributions" and len(path) == 2:
            return lambda k: (rank_dist.get(k, len(rank_dist)), k)
        return None

    return keys_order


def _entry_rank(key: str, table_keys: list[str]) -> tuple:
    """Families first, then the distributions (in the order of the table),
    each followed by its versions."""
    m = VERSION_KEY_RE.match(key)
    base = m.group(1) if m else key
    if base in FAMILIES:
        return (0, FAMILIES.index(base), 0, key)
    pos = table_keys.index(base) if base in table_keys else len(table_keys)
    ver = tuple(int(x) for x in m.group(2).split(".")) if m else ()
    return (1, pos, base, 1 if m else 0, ver)


def write(data: dict, comments: yamlwrite.Comments | None = None, dist_order: list[str] | None = None) -> str:
    """The canonical text of a layer."""
    order = dist_order if dist_order is not None else list((data.get("distributions") or {}).keys())
    return yamlwrite.write(data, comments, keys_order=_order(order))


def format_text(text: str, where: str = "", dist_order: list[str] | None = None) -> str:
    """The canonical form of a layer (comments kept)."""
    data = load_data(text, where)
    result = write(data, yamlwrite.collect_comments(text), dist_order)
    if load_data(result, where) != data:
        raise TableError(f"{where}: internal error, the formatted table differs")
    return result


def is_table_file(path: Path) -> bool:
    """A layer of the table (by its name)."""
    n = path.name
    return n.endswith(".yaml") and (n == FILE or n.startswith(".os-packages-")
                                    or n.startswith(".scbi-os-packages"))
