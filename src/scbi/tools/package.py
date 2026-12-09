"""scbi package: draft the entry of the OS packages table (scbi.ostable)
for a package of the running distribution.

The package is looked up in Repology (https://repology.org), which
aggregates the repositories of the distributions: its project gives the
binary packages of every repository. For each distribution of the table
(its ``repology`` repositories, ``{major}`` / ``{minor}`` substituted by
its version: the running one, else ``repology-version``) the binary
package with the same role (development files, Python module, other) and
the closest name is chosen; the entry is factored per family
(ostable.factor) and printed ready to be pasted in a table.

Network: one request to the Repology API (its redirections are not
counted in its rate limit), with a User-Agent naming SCBI; no user data
is sent. In the testsuite (SCBI_TESTSUITE=yes) SCBI_TEST_REPOLOGY names a
directory of recorded answers: ``project-by.txt`` (lines ``repo name
project``) and ``<project>.json``.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from scbi import ostable
from scbi.bashcompat import words
from scbi.getopt import getopt
from scbi.plugin import yamlwrite

API = "https://repology.org"
USER_AGENT = "scbi/{version} (+https://github.com/TurboGit/scbi)"
TIMEOUT = 30

USAGE = """
SCBI-PACKAGE {version}

{argv0} package [options] <package> [os@-<name>]

   -h | --help             this help message
   -v | --version          display driver & plug-ins versions
      | --plugins=<dir>    specify the plugins' directory
      | --project=<name>   the Repology project to use (default: the one
                           of <package> in the running distribution)
      | --stat             display some status of current setup

Drafts the entry of the OS packages table (.os-packages.yaml) for
<package>, a package of the running distribution (Linux), from the
packages of the other distributions known by Repology (repology.org,
queried over the network). The alias is os@-<name> when given, else
os@- and the package name without a leading "lib". The entry is printed
ready to be pasted under "packages:"; check it: the choice of a package
is a guess when several match (the others are given in a comment)."""


class PackageError(Exception):
    pass


# ------------------------------------------------------------ Repology


def _get(url: str, version: str) -> tuple[str, bytes]:
    """The final URL and the body of a GET (redirections followed)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT.format(version=version or "dev")})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.geturl(), resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return "", b""
        raise PackageError(f"Repology: {url}: HTTP {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        raise PackageError(f"Repology: cannot reach {API}: {getattr(e, 'reason', e)}") from None


class Repology:
    """The queries (``recorded``: the directory of recorded answers of the
    testsuite)."""

    def __init__(self, version: str = "", recorded: str = ""):
        self.version = version
        self.recorded = Path(recorded) if recorded else None

    def project_of(self, repo: str, name: str) -> str:
        """The project of the binary package ``name`` of ``repo``, "" if
        not found."""
        if self.recorded is not None:
            index = self.recorded / "project-by.txt"
            for line in index.read_text().splitlines() if index.is_file() else []:
                f = line.split()
                if len(f) == 3 and f[0] == repo and f[1] == name:
                    return f[2]
            return ""
        query = urllib.parse.urlencode({"repo": repo, "name_type": "binname",
                                        "target_page": "api_v1_project", "name": name})
        url, _ = _get(f"{API}/tools/project-by?{query}", self.version)
        prefix = f"{API}/api/v1/project/"
        return urllib.parse.unquote(url[len(prefix):]) if url.startswith(prefix) else ""

    def packages(self, project: str) -> list[dict]:
        """The packages of a project (the entries of the API)."""
        if self.recorded is not None:
            f = self.recorded / f"{project}.json"
            body = f.read_bytes() if f.is_file() else b""
        else:
            _, body = _get(f"{API}/api/v1/project/{urllib.parse.quote(project)}", self.version)
        if not body:
            raise PackageError(f"Repology: project {project} not found")
        try:
            data = json.loads(body)
        except ValueError:
            raise PackageError(f"Repology: project {project}: invalid answer") from None
        return data if isinstance(data, list) else []


def binnames(entry: dict) -> list[str]:
    names = list(entry.get("binnames") or [])
    if entry.get("binname") and entry["binname"] not in names:
        names.append(entry["binname"])
    return names


# ------------------------------------------------------------ matching

#  the MSYS2 packages of an environment (ucrt64, mingw64, clang64)
MSYS2_PREFIX = re.compile(r"^mingw-w64-(ucrt-|clang-)?x86_64-")
#  never the package of an alias
_SKIP = re.compile(r"(-debuginfo|-debugsource|-dbg|-dbgsym|-static|-doc|-udeb|-locales?)$"
                   r"|^(lib32|lib64|libn32|libx32)")
_CROSS = re.compile(r"^(mingw32|mingw64|ucrt64)-")


def role(name: str) -> str:
    """dev (development files), python (a module) or other."""
    if name.endswith(("-dev", "-devel")):
        return "dev"
    if name.startswith(("python3-", "python-")):
        return "python"
    return "other"


def normalized(name: str) -> str:
    """The name without what differs between distributions: the MSYS2
    prefix, the -dev/-devel suffix, a leading lib, the versions (zlib1g,
    libboost1.83-all, libarchive13t64)."""
    n = MSYS2_PREFIX.sub("", name)
    n = re.sub(r"-(dev|devel)$", "", n)
    n = n.removeprefix("lib")
    return re.sub(r"(?<=[a-z+])[0-9][0-9.]*(t64|g)?(?=-|$)", "", n)


def _fits(cand: str, wanted_role: str, family: str) -> bool:
    if _SKIP.search(MSYS2_PREFIX.sub("", cand)):
        return False
    if family == "pacman":
        #  MSYS2: no split of the development files
        return bool(MSYS2_PREFIX.match(cand)) and not cand.endswith("-libs")
    if _CROSS.match(cand):
        return False
    cand_role = role(cand)
    if wanted_role == "dev":
        return cand.endswith("-dev" if family == "dpkg" else "-devel")
    return cand_role == wanted_role or (wanted_role == "other" and cand_role == "other")


def _version_rank(cand: str) -> tuple:
    """The unversioned name first (the default package of the
    distribution), then the highest version (boost1.83 before boost1.74)."""
    m = re.search(r"(?<=[a-z])([0-9]+(?:\.[0-9]+)*)(?=-|$)", MSYS2_PREFIX.sub("", cand))
    if not m:
        return (0,)
    return (1,) + tuple(-int(x) for x in m.group(1).split("."))


def _score(cand: str, name: str, stem: str) -> int | None:
    """0 the same name, 1 the same normalized name, 2 one prefix of the
    other; None: not a match."""
    if cand == name:
        return 0
    n = normalized(cand)
    if n == stem:
        return 1
    if n.startswith(stem + "-") or stem.startswith(n + "-"):
        return 2
    return None


@dataclass
class Choice:
    value: str = ""  # the package chosen, "" not found
    others: list[str] = field(default_factory=list)  # as good


def choose(name: str, repos: list[str], entries: list[dict], family: str) -> Choice:
    """The package of the repositories ``repos`` (in order of preference)
    for the package ``name`` of the running distribution."""
    stem = normalized(name)
    wanted = role(name)
    found: dict[str, tuple] = {}
    for entry in entries:
        repo = entry.get("repo", "")
        if repo not in repos:
            continue
        if entry.get("subrepo") == "i686":
            continue
        for cand in binnames(entry):
            if not _fits(cand, wanted, family):
                continue
            score = _score(cand, name, stem)
            if score is None:
                continue
            key = (score, repos.index(repo), _version_rank(cand), len(cand), cand)
            if cand not in found or key < found[cand]:
                found[cand] = key
    if not found:
        return Choice()
    ranked = sorted(found.values())
    best = ranked[0]
    others = [k[-1] for k in ranked[1:] if k[0] == best[0]][:3]
    return Choice(best[-1], others)


# ------------------------------------------------------------ the entry


def repositories(dist: ostable.Distribution, version: str) -> list[str]:
    """The Repology repositories of a distribution at ``version`` (else
    its repology-version)."""
    m = re.match(r"([0-9]+)(?:\.([0-9]+))?", version or "") or \
        re.match(r"([0-9]+)(?:\.([0-9]+))?", dist.repology_version or "")
    major, minor = (m.group(1), m.group(2) or "") if m else ("", "")
    out = []
    for repo in dist.repology:
        if ("{major}" in repo and not major) or ("{minor}" in repo and not minor):
            continue
        out.append(repo.replace("{major}", major).replace("{minor}", minor.zfill(2) if minor else ""))
    return out


def default_alias(name: str) -> str:
    return "os@-" + name.removeprefix("lib")


def draft(table: ostable.OsTable, name: str, os_name: str, os_version: str, repology: Repology,
          project: str = "", alias: str = "") -> str:
    """The text of the entry of ``name``, a package of ``os_name``."""
    dist = table.distributions.get(os_name)
    if dist is None:
        raise PackageError(f"distribution {os_name or 'none'} not in the OS packages table")
    own = repositories(dist, os_version)
    if not own:
        raise PackageError(f"no Repology repository for {os_name} (repology in the OS packages table)")
    if not project:
        project = repology.project_of(own[0], name)
        if not project:
            raise PackageError(f"package {name} not found in {own[0]} (Repology)")
    entries = repology.packages(project)
    alias = alias or default_alias(name)

    values: dict[str, str] = {}
    others: dict[str, list[str]] = {}
    missing: list[str] = []
    for dname, d in table.distributions.items():
        if dname == os_name:
            values[dname] = name
            continue
        repos = repositories(d, "")
        choice = choose(name, repos, entries, d.family) if repos else Choice()
        if choice.value:
            values[dname] = choice.value
            if choice.others:
                others[dname] = choice.others
        else:
            #  no package (a family value must not apply to it)
            values[dname] = ""
            missing.append(dname)
    entry = ostable.factor(values, table)

    comments = yamlwrite.Comments()
    comments.header = [f"# Repology project {project} (check the packages before use)"]
    for key in entry:
        alts = sorted({o for d, o_list in others.items() for o in o_list
                       if d == key or (key in table.families() and table.family(d) == key and d not in entry)})
        if alts:
            comments.inline[("packages", alias, key)] = f"# or: {' '.join(alts)}"
    footer: list[str] = []
    if missing:
        footer.append(f"# not found: {' '.join(missing)}")
    current = table.packages.get(alias)
    if current is not None:
        footer.append(f"# {alias} is in the table:")
        footer += [f"#   {k}: {v}" for k, v in current.items()]
    comments.footer = footer
    order = list(table.distributions)
    return ostable.write({"packages": {alias: entry}}, comments, order)


# ------------------------------------------------------------ main


def main(driver, args: list[str]) -> int:
    opts, _ = getopt(words(" ".join(args)), "hv", "help,version,plugins:,project:")
    if driver.get("DO_HELP") == "yes":
        print(USAGE.format(version=driver.get("SCBI_VERSION"), argv0=driver.argv0))
        return 1
    project = ""
    for i, o in enumerate(opts):
        if o == "--project" and i + 1 < len(opts):
            project = opts[i + 1]
        elif o.startswith("--project="):
            project = o.split("=", 1)[1]
    names = words(" ".join(driver.modules))
    if not 1 <= len(names) <= 2 or (len(names) == 2 and not names[1].startswith("os@-")):
        print(f"usage: {driver.argv0} package [--project=<name>] <package> [os@-<name>]", file=sys.stderr)
        return 1
    if driver.get("SCBI_IS_WINDOWS") == "yes":
        print("error: scbi package runs on Linux only", file=sys.stderr)
        return 1
    recorded = os.environ.get("SCBI_TEST_REPOLOGY", "") if driver.testsuite else ""
    try:
        text = draft(driver.ostable, names[0], driver.get("SCBI_OS_NAME"), driver.get("SCBI_OS_VERSION"),
                     Repology(driver.get("SCBI_VERSION"), recorded), project,
                     names[1] if len(names) == 2 else "")
    except PackageError as e:
        sys.stdout.flush()
        print(f"error: {e}", file=sys.stderr)
        return 1
    sys.stdout.write(text)
    sys.stdout.flush()
    return 0
