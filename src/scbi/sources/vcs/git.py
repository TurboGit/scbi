"""Git (port of git-co, git-set-submodule-url, git-branch and the git
cases of get-vcs-commit-id, get-vcs-ref and vcs-build-id)."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess

from scbi.bashcompat import words
from scbi.sources.vcs.base import Vcs, VcsRun, option_list

BUILD_BRANCH = "scbi"


def _basename(url: str, suffix: str = "") -> str:
    """``basename URL SUFFIX``."""
    name = os.path.basename(url.rstrip("/")) if url.strip("/") else ("/" if url else "")
    if suffix and name.endswith(suffix) and name != suffix:
        name = name[: -len(suffix)]
    return name


def set_submodule_url(r: VcsRun, options: str) -> None:
    """``git-set-submodule-url OPTIONS``: options ``submodule:PATH:URL``."""
    for o in option_list(options):
        cmd = o.split(":", 1)[0]
        if cmd != "submodule":
            continue
        so = o.removeprefix("submodule:")
        pth = so.split(":", 1)[0]
        url = so.split(":", 1)[1] if ":" in so else so
        if r.run("git", "submodule", "set-url", *words(pth), *words(url)) != 0:
            #  maybe a too old version without set-url (git < 2.25): the
            #  url of the submodule set in .gitmodules and .git/config
            set_gitmodules_url(r.cwd, pth, url)


_SECTION = re.compile(r'^\s*\[\s*submodule\s+"((?:[^"\\]|\\.)*)"\s*\]')
_KEY = re.compile(r"^(\s*)([A-Za-z][A-Za-z0-9-]*)(\s*=\s*)(.*?)(\r?\n?)$")


def _sections(lines: list[str]):
    """(line, submodule name or None, key, value) for each line of a git
    configuration file (key None outside a key = value line)."""
    name = None
    for line in lines:
        m = _SECTION.match(line)
        if m:
            name = m.group(1).replace('\\"', '"').replace("\\\\", "\\")
            yield line, None, None, None
            continue
        if line.lstrip().startswith("["):
            name = None
        k = _KEY.match(line)
        yield line, name, (k.group(2).lower() if k else None), (k.group(4) if k else None)


def set_gitmodules_url(cwd: str, path: str, url: str) -> None:
    """The url of the submodule at ``path`` (its name in .gitmodules, or
    the path itself) set in ``.gitmodules`` and ``.git/config`` of ``cwd``
    (what ``git submodule set-url`` does)."""
    modules = os.path.join(cwd, ".gitmodules")
    config = os.path.join(cwd, ".git", "config")
    names = {path}
    try:
        with open(modules, encoding="utf-8", errors="surrogateescape") as f:
            for _, name, key, value in _sections(f.read().splitlines(keepends=True)):
                if name is not None and key == "path" and value.strip() == path:
                    names.add(name)
    except OSError:
        return
    for file in (modules, config):
        try:
            with open(file, encoding="utf-8", errors="surrogateescape") as f:
                lines = f.read().splitlines(keepends=True)
        except OSError:
            continue
        out, changed = [], False
        for line, name, key, _ in _sections(lines):
            if name in names and key == "url":
                m = _KEY.match(line)
                assert m is not None  # a key = value line
                line = f"{m.group(1)}{m.group(2)}{m.group(3)}{url}{m.group(5)}"
                changed = True
            out.append(line)
        if changed:
            with open(file, "w", encoding="utf-8", errors="surrogateescape", newline="\n") as f:
                f.write("".join(out))


class Git(Vcs):
    names = ("git",)
    label = "git"
    id_kind = "sha-1"
    default_ref = "master"
    tool = "git"
    marker = ".git"

    def checkout(self, r: VcsRun, url: str, options: str, name: str, dir: str,
                 *, fetch: bool = True) -> int:
        repo = dir or _basename(url, ".git")
        #  HAS_LFS is set to "true" but tested against "yes" in Bash: the
        #  lfs fetch is never done
        #  the submodules are not touched here: only the ones of the
        #  reference to build are checked out, by branch (a broken
        #  submodule commit on another branch, the default one included,
        #  must not stop the update)
        os.makedirs(f"{r.bdir}/.vcs", exist_ok=True)
        if not r.cd(f"{r.bdir}/.vcs"):
            return 1
        if not r.isdir(repo):
            res = r.run("git", "clone", *words(url), *words(repo))
            if res == 0 and not r.cd(repo):
                res = 1
        else:
            r.cd(repo)
            if not r.isdir(".git"):
                r.logger.ilog("build", "error:", *words(r.cwd), "not", "a", "git", "repository")
                return 1
            #  the URL is set in case the repository has been relocated
            r.run("git", "remote", "set-url", "origin", *words(url))
            res = 0
            if fetch:
                res = r.run("git", "fetch", "origin", "--force", "--tags", "--no-recurse-submodules")
        if res != 0:
            return res
        if not r.cd(f"{r.bdir}/{name}"):
            return 1
        return r.run("ln", "-s", f"../.vcs/{repo}", "vcs")

    def branch(self, r: VcsRun, options: str, module: str, branch: str, dir: str,
               *, fetch: bool = True) -> int:
        r.cd(f"{r.bdir}/{module}/vcs")
        r.run("git", "checkout", "--force", "master")
        if fetch:
            r.run("git", "fetch", "origin", "--tags", "--no-recurse-submodules")

        if branch == "NONE":
            rc, defbr = r.output("git", "rev-parse", "--abbrev-ref", "origin/HEAD")
            if rc != 0:
                defbr = _default_branch(r)
            branch = defbr.removeprefix("origin/")

        #  only an exit status of 1 means "not found"
        if r.run("git", "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{branch}") == 1:
            if r.run("git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}") == 1:
                if r.run("git", "show-ref", "--verify", "--quiet", f"refs/tags/{branch}") == 1:
                    rc = subprocess.run(["git", "rev-parse", "-q", "--verify", f"{branch}^{{commit}}"],
                                        cwd=r.cwd, env=r.env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
                    if rc == 1:
                        r.logger.ilog("build", "error: switching git branch")
                        return 1
                br = branch
            else:
                br = f"refs/heads/{branch}"
        else:
            br = f"refs/remotes/origin/{branch}"

        if r.run("git", "show-ref", "--verify", "--quiet", f"refs/heads/{BUILD_BRANCH}") == 1:
            r.run("git", "branch", BUILD_BRANCH)

        r.run("git", "checkout", BUILD_BRANCH)
        _, cur = r.output("git", "rev-parse", "--short", "HEAD")
        r.run("git", "reset", "--hard", *words(br))
        _, new = r.output("git", "rev-parse", "--short", "HEAD")

        if cur != new:
            r.mail(f"scbi: {module} updated {cur}..{new}")
            r.logger.ilog(module, f"scbi: {module} updated {cur}..{new}")

        if f",{options}," == f",{options},".replace(",no-recursive,", "", 1) and r.isfile(".gitmodules"):
            set_submodule_url(r, options)
            return r.run("git", "submodule", "update", "--force", "--init", "--recursive")
        return 0

    def commit_id(self, short: bool, dir: str, env: dict[str, str]) -> str:
        args = ["git", "--git-dir", f"{dir}/.git", "rev-parse"]
        args += ["--short=6", "HEAD"] if short else ["HEAD"]
        proc = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, capture_output=True)
        return proc.stdout.decode(errors="surrogateescape").rstrip("\n")

    def source_id(self, r: VcsRun) -> str:
        def out(*args: str) -> bytes:
            return subprocess.run(list(args), cwd=r.cwd, env=r.env, stdin=subprocess.DEVNULL,
                                  capture_output=True).stdout

        gver = out("git", "rev-list", "-1", "HEAD", "--").decode(errors="surrogateescape").rstrip("\n")
        diff = out("git", "diff", "HEAD", "--") + out(
            "git", "submodule", "--quiet", "foreach", "--recursive", "git", "diff", "HEAD", "--")
        return gver + hashlib.md5(diff).hexdigest()


def _default_branch(r: VcsRun) -> str:
    """The default branch of the remote when there is no origin/HEAD (a
    clone of a bundle by a recent git): set from the remote, else its HEAD
    (ls-remote), else master or main when the remote has it."""
    r.run("git", "remote", "set-head", "origin", "--auto")
    rc, defbr = r.output("git", "rev-parse", "--abbrev-ref", "origin/HEAD")
    if rc == 0 and defbr:
        return defbr
    rc, out = r.output("git", "ls-remote", "--symref", "origin", "HEAD")
    for line in out.splitlines() if rc == 0 else []:
        if line.startswith("ref: refs/heads/") and line.endswith("\tHEAD"):
            return line[len("ref: refs/heads/"):-len("\tHEAD")]
    for name in ("master", "main"):
        if r.run("git", "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{name}") == 0:
            return name
    return ""
