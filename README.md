# SCBI

SCBI (Source Code Build Infrastructure) builds software from its
sources, together with its dependencies. Each project is described by
a small YAML plug-in. Its hooks are the commands you would type to
build it by hand: configure, build, install. The driver does the rest:
it gets the sources, prepares a sandbox, builds the dependencies first,
and rebuilds a module only when something changed.

## Key features

- **Dependencies**: they are built recursively, in order. A
  dependency can also be a package of the distribution
  (`os@-<name>`).
- **Sources**: Git, Subversion or Mercurial checkouts, or archives
  (checked against their SHA-256), with patches applied by the driver.
- **Versions**: build any branch or tag (`lcms:lcms2.20`), or pin
  modules, variants and versions in build plans (`--plan=<name>`).
- **Variants**: debug, release, or your own (`lcms/release`),
  including automatic variants that use the system package when it is
  recent enough.
- **Developer checkouts**: build from your own working copy
  (`lcms:dev`), in the same controlled environment.
- **Cross compilation**: `--target=<triplet>`.
- **Fast builds**: incremental, several modules at once
  (`--parallel`), and binary stores to reuse builds across sandboxes or
  machines.
- **Correctness**: `--check-deps` reports undeclared or unused
  dependencies, and with `:isolate` runs the steps in a `bwrap`
  namespace.
- **Tooling**: `scbi lint` and `scbi format` for the plug-ins,
  `scbi show` (including an SBOM), `scbi shell`, `scbi replay`, and a
  [VSCode extension](editors/vscode/README.md).
- **Platforms**: Linux and Windows (MSYS2).

## Install

SCBI needs `python3` and PyYAML (`python3-yaml` on Debian/Ubuntu).

```console
$ git clone https://github.com/TurboGit/scbi
$ cd scbi
$ make
```

This installs:

- the `scbi` command in `~/.local/bin`;
- the driver in `~/.local/lib/scbi`;
- the plug-ins in `~/.config/scbi`;
- the Bash completion in `~/.bash_completion.d`.

To check your setup:

```console
$ scbi --stat:short
SCBI : v14.0

stats
-----
host                  : Debian GNU/Linux forky/sid
                        x86_64-linux-gnu
build dir             : ~/dev/builds
install prefix        : ~/dev/builds/install
archive dir           : ~/dev/builds/.archives
patches dir           : ~/dev/builds/.patches
user's Git repository : ~/dev/repositories/git
user's SVN repository : ~/dev/repositories/svn
plug-ins dir          : ~/.config/scbi
...
```

## Tutorial: building Little-CMS

[Little-CMS](https://www.littlecms.com/) is a color management library
built with autotools. Its sources are on GitHub.

### The plug-in

Create `~/.config/scbi/lcms.yaml`:

```yaml
plugin: lcms

vcs:
  proxy: default
  options: none
  protocol: git
  url: https://github.com/mm2/Little-CMS

config: ../src/configure --prefix=$PREFIX

build: make -j$SCBI_JOBS

install: make install
```

Each key is a hook:

- `vcs` tells where the sources are.
- `config`, `build` and `install` are the commands of each step.

The hooks run in the build directory, so you never need to `cd`: the
sources are always in `../src`. `$PREFIX` is the install directory of
the module in the sandbox. Once the module is installed there, SCBI
copies it into the global install prefix (`~/dev/builds/install`, or
`--prefix=<dir>`).

Check the plug-in:

```console
$ scbi lint lcms
```

### Build it

```console
$ scbi lcms
2026/12/15 23:09:15 : Building lcms [default] (master)
2026/12/15 23:09:15 : native x86_64-linux-gnu
2026/12/15 23:09:15 : steps: setup config build install wrapup
2026/12/15 23:09:15 : get sources from git
2026/12/15 23:09:29 : trigger: not yet built
2026/12/15 23:09:29 : config starting
2026/12/15 23:09:34 : config completed
2026/12/15 23:09:34 : build starting
2026/12/15 23:09:39 : build completed
2026/12/15 23:09:39 : install starting
2026/12/15 23:09:39 : install completed
2026/12/15 23:09:39 : copy install into <sandbox>/install
2026/12/15 23:09:39 : timing: 00:00:23
2026/12/15 23:09:39 : End Building lcms [default] (master)
```

Run it again and nothing is rebuilt, because nothing changed:

```console
$ scbi lcms
2026/12/15 23:09:43 : Building lcms [default] (master)
2026/12/15 23:09:43 : native x86_64-linux-gnu
2026/12/15 23:09:43 : steps: setup config build install wrapup
2026/12/15 23:09:43 : no build needed: versions matching
2026/12/15 23:09:43 : copy install into <sandbox>/install
2026/12/15 23:09:43 : End Building lcms [default] (master)
```

`scbi --update lcms` fetches the new upstream commits first, and
rebuilds only if there are any.

### A release variant

A hook can differ per variant. Give `config` the plain hook (`_`) and a
`release` variant:

```yaml
config:
  _: ../src/configure --prefix=$PREFIX
  release: CFLAGS=-O3 ../src/configure --prefix=$PREFIX
```

Then build the variant:

```console
$ scbi lcms/release
2026/12/15 23:09:48 : Building lcms [release] (master)
...
2026/12/15 23:09:48 : release-config starting
2026/12/15 23:09:52 : release-config completed
...
2026/12/15 23:09:59 : End Building lcms [release] (master)
```

### A tagged version

```console
$ scbi --update lcms:lcms2.20
2026/12/15 23:10:00 : Building lcms [default] (lcms2.20)
...
2026/12/15 23:10:00 : build directory removed: built from master, now lcms2.20
...
2026/12/15 23:10:09 : End Building lcms [default] (lcms2.20)
```

### Your own checkout

To work on Little-CMS, clone it into your Git repository directory
(`~/dev/repositories/git` by default, or set `SCBI_GIT_REPO`). Then
build your working copy with `:dev`:

```console
$ git clone https://github.com/mm2/Little-CMS ~/dev/repositories/git/Little-CMS
$ scbi lcms:dev
2026/12/15 23:10:27 : Building lcms [default] (dev)
...
2026/12/15 23:10:36 : End Building lcms [default] (dev)
```

Variants work the same way: `scbi lcms/release:dev`.

## Documentation

The reference manual covers the hooks, the command language, the
environment files, build plans and the tools:

- [scbi.pdf](https://github.com/TurboGit/scbi/releases/latest/download/scbi.pdf),
  the manual of the
  [latest release](https://github.com/TurboGit/scbi/releases/latest).
- Its source is [doc/scbi.tex](doc/scbi.tex). `make doc` builds the PDF.

## License

SCBI is free software, distributed under the GNU General Public
License, version 3 or (at your option) any later version: see the
[LICENSE](LICENSE) file.
