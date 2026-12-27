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

A Python module may be in a project of its own in some distributions
(Debian's python3-jinja2 in jinja2-misnamed, the other ones in
python:jinja2): these projects are looked up together. A package not in
the running version of the distribution is looked up in its previous
versions, then in the other distributions of the family.

Network: a few requests to the Repology API, one per second at most (its
limit; sent again later when it answers "too many requests"), with a
User-Agent naming SCBI; no user data is sent. In the testsuite (SCBI_TESTSUITE=yes) SCBI_TEST_REPOLOGY names a
directory of recorded answers: ``project-by.txt`` (lines ``repo name
project``) and ``<project>.json``.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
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
#  seconds between two requests, and before a request refused is sent again
INTERVAL = 1.0
RETRY_DELAYS = (5, 15, 30)
MAX_DELAY = 60

USAGE = """
SCBI-PACKAGE {version}

{argv0} package [options] <package> [os@-<name>]

Drafts the entry of the OS packages table (.os-packages.yaml) for
<package>, a package of the running distribution, from the packages of the
other distributions known by Repology (repology.org, queried over the
network).

The alias is os@-<name> when given, else os@- and the package name without
a leading "lib". The entry is printed ready to be pasted under
"packages:"; check it: the choice of a package is a guess when several
match (the others are given in a comment).

Options:

   -h | --help             this help message
   -v | --version          display driver & plug-ins versions
      | --plugins=<dir>    specify the plugins' directory
      | --project=<name>   the Repology project to use (default: the one
                           of <package> in the running distribution)
      | --stat             display some status of current setup

Examples:

   {argv0} package libgmic-dev os@-gmic-dev"""


class PackageError(Exception):
    pass


# ------------------------------------------------------------ Repology


_last_request = 0.0


def _retry_delay(error: urllib.error.HTTPError, default: int) -> int:
    """The delay asked for by the answer (Retry-After, in seconds)."""
    value = (error.headers.get("Retry-After") or "").strip() if error.headers else ""
    return min(int(value), MAX_DELAY) if value.isdigit() else default


def _get(url: str, version: str) -> tuple[str, bytes]:
    """The final URL and the body of a GET (redirections followed)."""
    global _last_request
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT.format(version=version or "dev")})
    for delay in (*RETRY_DELAYS, None):
        wait = _last_request + INTERVAL - time.monotonic()
        if _last_request and wait > 0:
            time.sleep(wait)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.geturl(), resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return "", b""
            if e.code != 429:
                raise PackageError(f"Repology: {url}: HTTP {e.code}") from None
            if delay is None:
                raise PackageError("Repology: too many requests (HTTP 429), try again later") from None
            time.sleep(_retry_delay(e, delay))
        except (urllib.error.URLError, OSError) as e:
            raise PackageError(f"Repology: cannot reach {API}: {getattr(e, 'reason', e)}") from None
        finally:
            _last_request = time.monotonic()
    raise AssertionError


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
            f = self.recorded / f"{project.replace(':', '_')}.json"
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
    if MSYS2_PREFIX.sub("", name).startswith(("python3-", "python-")):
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


PYTHON = "python:"


def python_module(name: str) -> str:
    """The module of a Python package (python3-jinja2: jinja2), else ""."""
    if role(name) != "python":
        return ""
    return re.sub(r"^python3?-", "", MSYS2_PREFIX.sub("", name))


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


def _score(cand: str, name: str, stem: str, project: str = "") -> int | None:
    """0 the same name, 1 the same normalized name, 2 one prefix of the
    other; None: not a match. With the ``project`` of a Python module
    (python:scikit-learn) also 1 its name (python3-scikit-learn for
    python3-sklearn), 3 any other module of this project."""
    if cand == name:
        return 0
    n = normalized(cand)
    if n == stem:
        return 1
    module = project.removeprefix(PYTHON) if project.startswith(PYTHON) else ""
    if module and n == normalized(f"python-{module}"):
        return 1
    if n.startswith(stem + "-") or stem.startswith(n + "-"):
        return 2
    return 3 if module and role(cand) == "python" else None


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
            score = _score(cand, name, stem, entry.get("project", "") if wanted == "python" else "")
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


def lookup_repositories(table: ostable.OsTable, os_name: str, version: str) -> list[str]:
    """Where a package of ``os_name`` is looked up: the repositories of
    its version, of the two previous ones, then of the other distributions
    of the family."""
    dist = table.distributions[os_name]
    out = repositories(dist, version)
    m = re.match(r"([0-9]+)(.*)", version or "") or re.match(r"([0-9]+)(.*)", dist.repology_version or "")
    if m:
        for back in (1, 2):
            if int(m.group(1)) > back:
                out += repositories(dist, f"{int(m.group(1)) - back}{m.group(2)}")
    for name, d in table.distributions.items():
        if name != os_name and d.family == dist.family:
            out += repositories(d, "")
    return list(dict.fromkeys(out))


def default_alias(name: str) -> str:
    return "os@-" + name.removeprefix("lib")


def _entries(repology: Repology, project: str, optional: bool = False) -> list[dict]:
    """The packages of a project, with its name."""
    try:
        return [{**e, "project": project} for e in repology.packages(project)]
    except PackageError:
        if optional:
            return []
        raise


def draft(table: ostable.OsTable, name: str, os_name: str, os_version: str, repology: Repology,
          project: str = "", alias: str = "") -> str:
    """The text of the entry of ``name``, a package of ``os_name``."""
    dist = table.distributions.get(os_name)
    if dist is None:
        raise PackageError(f"distribution {os_name or 'none'} not in the OS packages table")
    own = repositories(dist, os_version)
    if not own:
        raise PackageError(f"no Repology repository for {os_name} (repology in the OS packages table)")
    module = python_module(name)
    found_in = ""
    if not project:
        repos = lookup_repositories(table, os_name, os_version)
        for repo in repos:
            project = repology.project_of(repo, name)
            if project:
                found_in = repo
                break
        else:
            raise PackageError(f"package {name} not found in {own[0]}, nor in the other"
                               f" {dist.family} repositories (Repology)")
    projects = [project]
    entries = _entries(repology, project)
    if module and not project.startswith(PYTHON):
        more = _entries(repology, PYTHON + module, optional=True)
        if more:
            projects.append(PYTHON + module)
            entries += more
    alias = alias or default_alias(name)

    #  the package of another distribution of the family only
    foreign = found_in and found_in not in own and not any(
        r.split("{")[0] and found_in.startswith(r.split("{")[0]) for r in dist.repology)

    def choices() -> dict[str, Choice]:
        out = {}
        for dname, d in table.distributions.items():
            if dname == os_name and not foreign:
                out[dname] = Choice(name)
                continue
            repos = repositories(d, "")
            out[dname] = choose(name, repos, entries, d.family) if repos else Choice()
        return out

    chosen = choices()
    if module:
        #  a family without package (but the one given): the name of a
        #  module is mostly the same in all of them, its project there added
        for family in ("dpkg", "rpm"):
            dists = [n for n, d in table.distributions.items() if d.family == family and n != os_name]
            if any(chosen[n].value for n in dists):
                continue
            other = ""
            for repo in dict.fromkeys(r for n in dists for r in repositories(table.distributions[n], "")):
                other = repology.project_of(repo, f"python3-{module}")
                if other:
                    break
            if other and other not in projects:
                projects.append(other)
                entries += _entries(repology, other, optional=True)
        chosen = choices()

    values = {n: c.value for n, c in chosen.items()}
    others = {n: c.others for n, c in chosen.items() if c.others}
    #  no package: a family value must not apply to it
    missing = [n for n, c in chosen.items() if not c.value]
    entry = ostable.factor(values, table)

    comments = yamlwrite.Comments()
    comments.header = [f"# Repology project{'s' if len(projects) > 1 else ''} {', '.join(projects)}"
                       " (check the packages before use)"]
    if found_in and found_in not in own:
        comments.header.append(f"# {name}: not in {', '.join(own)}, found in {found_in}")
    for key, value in entry.items():
        if not value:
            comments.inline[("packages", alias, key)] = "# not found"
            continue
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
        print(USAGE.format(version=driver.get("SCBI_VERSION"), argv0=driver.prog))
        return 1
    project = ""
    for i, o in enumerate(opts):
        if o == "--project" and i + 1 < len(opts):
            project = opts[i + 1]
        elif o.startswith("--project="):
            project = o.split("=", 1)[1]
    names = words(" ".join(driver.modules))
    if not 1 <= len(names) <= 2 or (len(names) == 2 and not names[1].startswith("os@-")):
        print(f"usage: {driver.prog} package [--project=<name>] <package> [os@-<name>]", file=sys.stderr)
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
