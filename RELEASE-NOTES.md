# SCBI — the Python driver

Release notes of the Python driver (branch `po/python-driver`), compared
with the Bash driver of the `master` branch. The reference manual
(`doc/scbi.tex`) describes every feature in detail.

## Highlights

- **A new driver in Python**, with no Bash at all: the driver, the hooks
  and the steps run without a shell, and without the system tools (`tar`,
  `patch`, `rsync`, `sed`...) the Bash driver needed. It is faster and its errors are
  reported with the plug-in file and the line.
- **YAML plug-ins and environment files**: a declarative format, a small
  command language for the steps, checked by `scbi lint` and written in a
  canonical form by `scbi format`. The 107 plug-ins of `scripts.d` are
  converted.
- **Faster updates**: one network access per module with `--update`, none
  without it, and `--update:prefetch` fetching the sources ahead, in
  parallel, while the modules before them are built.
- **Better builds**: a progress bar, one report log per module, the build
  order of the command line computed from the dependencies, interrupted
  builds redone, fewer needless rebuilds.
- **Editor support**: a VSCode extension (lint, format, completion and
  help of the plug-ins, highlighting and completion of the build plans,
  the ini sections as build tasks).

## Requirements and installation

- Python 3.9 or later and PyYAML (`apt install python3-yaml`).
- No other tool but `gcc`: the driver does itself what it ran `tar`,
  `zip`/`unzip`, `patch`, `rsync`, `sed`, `sort`, `getopt`, `find`,
  `grep` and the coreutils for, with the same results and messages. The
  tools are still used for the archive formats Python does not handle
  (`.7z`, lzip, Zstandard before Python 3.14).
- `make` installs the driver in `~/.local/lib/scbi` with the command
  `~/.local/bin/scbi`, the plug-ins in `~/.config/scbi` and the Bash
  completion. The old Bash tools (`scbi-lint`, `scbi-show`...) are
  removed from `~/.local/bin`.
- SCBI is now distributed under the GNU GPL, version 3 or later.

## Upgrading from the Bash driver

- **Plug-ins**: the driver reads YAML plug-ins only (`<name>.yaml`). A
  Bash plug-in is converted once with

      python3 -m scbi.convert <plug-in>

  The converter writes `<name>.yaml` (canonical form) and reports what it
  cannot convert (code at the top level, loops after a pipe, `case`...),
  to be rewritten by hand. A Bash plug-in found by the driver is refused
  with this hint.
- **Environment files**: `.env-<name>` becomes `.env-<name>.yaml`, converted
  with `python3 -m scbi.envconvert .env-<name>` (settings to `vars`,
  `source` to `inherit`; functions and commands to rewrite by hand).
- **Renamed**: the `os-variants` key is now `with-variants`.
- **scbi shell**: three modes, `--mode:build` (the build environment, was
  `--mode:sandbox`/`sb`), `--mode:tests` and `--mode:use` (the default).
  `--mode:dev` is removed: use `--mode:build <module>:dev` to go to the
  user's checkout. `SCBI_SHELL` starts with `b:` in build mode.
- **Removed**: the `gprbuild-project` built-in (use `ok("gprbuild ...")` in
  a condition), the Bash runtime files, the `module-src` link (where a
  plug-in put its own sources in the source tree): use the `source-tree`
  hook.
- **OS packages**: the `.pkgs-<distrib>` lists and the users'
  `.scbi-pkgs-<distrib>` files are no longer read: the `os@` aliases are
  in the YAML table `.os-packages.yaml`, extended by
  `.scbi-os-packages[-<id>].yaml` files (see *OS packages*).
- **MinGW**: the MSYS2 distribution is now `mgw` (`SCBI_OS_NAME` and
  discriminant): `@on mingw` in a build plan becomes `@on mgw`, and a
  group `[ = mingw` becomes `[ = mgw`.
- **Build cache**: `SCBI_CACHE_DIR` is no longer read; the binary store
  replaces the build cache and is used only with `--binary-store` (or
  the ini key `binary-store = yes`), see below.
- **First build**: the build identifier of a module is now computed from
  its resolved plug-in (see below): the modules are rebuilt once after the
  upgrade.

## Plug-ins (YAML)

- A plug-in maps the hooks to their definition; a hook is a body or a
  mapping of qualifiers: `common`, `_` (the plain hook), `default`, a
  variant, `cross` (nested qualifiers when cross-compiling).
- Three kinds of hooks: command hooks (`config`, `build`...: the command
  language), value hooks (`depends`, `config-options`...: lists) and
  environment hooks (`env`, `build-env`...: lists of actions such as
  `set-var`, `add-to-var`, `make-dir`). The items of a list can be guarded with
  `if <condition>:` (`if cross:`, `if on deb,12:`, `if enabled(doc):`,
  `if version(c-gcc) >= 13:`...), one item or an indented list of items
  under the condition, followed by `elif <condition>:` and `else:` branches.
- `vcs` and `archive` as records (`proxy`, `options`, `protocol`, `url`,
  `file`, `dir`).
- `inherit` (the hooks of other plug-ins), `with-variants` (variants using
  the OS packages, e.g. `native`), `variants` (a variant including
  others), `functions` (reusable functions in the command language),
  `vars`.
- **Plug-in variables** (`vars`) are expanded in the context of each hook
  (e.g. `DEBUG: $(is-enabled debug ON OFF)`) and available in all the
  hooks, value and environment hooks included; the inherited ones too.
- **Scope of the functions and variables**: a name used in a hook of a
  module is looked for in its plug-in (and the ones it inherits), then in
  the meta-modules aggregating it (the innermost first; `direct`: its
  modules, `recursive`: their dependencies too), then in the environment
  file, whose functions can be called from the plug-in hooks. Two
  plug-ins can define a function of the same name (the Bash driver used
  the last one loaded for all the modules). The functions and variables
  of the aggregating meta-modules are part of the build id of the
  modules using them.
- `build-<target>` hooks: the build step used with
  `--build-target=<target>`.
- An item of `config-options` expanding to nothing is dropped.
- `SCBI_VERSION` (the version of the driver), `SCBI_MAJOR_VERSION` and
  `SCBI_MINOR_VERSION` (its major and minor parts, `12` and `6` for
  `v12.6`) in the plug-ins and the environment of the hooks.

- **`archive-sha256`**: the SHA-256 of the archives (`sha256sum`
  lines); an archive of a different SHA-256 is not extracted, the build
  fails. Not part of the build id; checked by `scbi lint` (format, one
  SHA-256 per file, files of the `archive` hook).
- **`source-tree`**: the source tree of the build made of the sources of
  several modules (e.g. GCC, GNAT in `gcc/ada`, gcc-interface in
  `gcc/ada/gcc-interface`), entries applied in order, each one an exact
  copy of its sources (files removed upstream removed); each `from` must
  be a dependency of the module.

## The command language

The command hooks and the functions are run by the driver, without a
shell: one command per line, `&&`, `||`, pipes and redirections,
variables (`$VAR`, `${VAR:-default}`, `${VAR%pattern}`...).

- Blocks: `if <condition>:` / `elif` / `else`, `for NAME in <words>:` (also
  with several names), `write FILE:` / `append FILE:` (a text, expanded),
  `write-raw FILE:` / `append-raw FILE:` (not expanded).
- Built-in commands: `cd`, `echo`, `export`, `unset`, `return`, `copy`
  (recursive, replaces `cp`), `delete` and `delete-tree` (replace `rm`),
  `sync-tree [--delete] [--exclude=PATTERN]... SOURCE... DEST` (replaces
  `rsync -a`: only the changed files copied, the links kept),
  `edit-file SCRIPT FILE [DEST]` (replaces `sed -i`, GNU sed script
  syntax and semantics for the commands `s`, `d`, `a`, `i`, `c` with an
  address; `sed` itself is always the system tool),
  `make-dir DIR...` (replaces `mkdir -p`; `mkdir` itself is always the
  system tool), `link-dir TARGET LINK` (replaces `ln -s` for a
  directory, as `ln -sfn`; on Windows a junction or a copy when a
  symbolic link cannot be created), `move SRC... DEST` (replaces `mv`),
  `format-line FORMAT FILE...` (the lines of the files with their words
  laid out by `%s` specifications, `%-25s %-11s`..., the words after the
  last one appended; e.g. `format-line "%-25s %-11s %-20s %-9s"
  source-ref >> refs.txt` to gather source references in an aligned file),
  `check-versions`, `apply-var`, `store-set-key <key> <value>` (records a
  key in the private store, read back with `$(store-key <key>)`), and
  `log <level> <message>` (a message of the driver for the module, on the
  console and in the report log).
- **Safe `copy`, `sync-tree`, `edit-file`, `make-dir`, `link-dir`, `move`, `delete` and `delete-tree`**: they
  only work in the sandbox (`$SCBI_BDIR`, and the install prefix when it is elsewhere).
  Every path is checked first, at its real location (symbolic links
  resolved): a path outside the sandbox is an error of the plug-in,
  nothing is copied, created or deleted, the hook stops and the step fails, with
  the message on the console. `copy` may also read from the plug-ins directory
  (`$SCBI_PLUGINS`, never written), to copy a file shipped with the
  plug-ins. `delete` refuses a directory (an empty variable in
  `$DIR/$NAME` does not remove a whole tree, the hook stops): use
  `delete-tree`. The directories matched by a glob pattern are skipped
  (`delete dir/*` deletes the files of `dir` only).
  `copy`, `sync-tree` and `make-dir` accept the sandbox and the install prefix
  themselves as destination (`copy lib $SCBI_PREFIX`, `make-dir $PREFIX`); `delete`,
  `delete-tree` and `sync-tree --delete` refuse them.
  `link-dir` needs its target (a directory) and its link in the sandbox.
  The sources of the module (`$SCBI_BDIR/<module>/src`, at its real
  location) are read only for them: the sources of `copy` and
  `sync-tree`, the file of `edit-file` with a destination and the target
  of `link-dir` may be there, so a developer's checkout (`<module>:dev`,
  outside `$SCBI_BDIR`) is read, never written
  (`link-dir ../../src/.git ../src/.git`).
  `scbi lint` reports the `cp`, `rm`, `rsync -a`, `sed -i`, `mkdir`,
  `ln -s` and `mv` commands these built-ins can replace. The environment action `mkdir`
  is renamed `make-dir` and is restricted to the sandbox too.
- Functions, as `$(...)` in a word or `NAME = <function> <args>` in an
  assignment: `config-options`, `get-version [<plug-in>]`,
  `get-build-type`, `is-enabled`, `if <condition> then ... else ...`,
  `output` / `output-words` (the output of a command), `command-path`,
  `uppercase`, `lowercase`, `replace`, `first-line`, `basename`, `dirname`,
  `timestamp [<format>]` (default `YYYY/MM/DD HH:MM:SS`),
  `calc <expression>` (integer arithmetic, replaces `expr`) and
  `format <format> <args>...` (replaces `printf`), `ls`, `last-modified-directory`, `get-os-lib`, `get-os-bin`...,
  `store-key`, `hook-output`, `all-variants`, `all-modules`, and
  `module-dir <module> [install|src|build]` (a directory of a module of
  the build, as `${SCBI_MODULES_DIR[<module>@<kind>]}`).
- Each step writes a replay file: `scbi replay <step>.cmd` reruns the
  step alone, `--trace` shows each command, `--script` (or
  `--script:inline`) writes an equivalent shell script.

## Environment files (YAML)

`.env-<name>.yaml` (and the local `.scbi-env*.yaml`): `inherit`, `vars`,
`passthrough`, `functions`, and the hooks of the driver (`define-var`,
`rewrite-vcs`, `rewrite-archive`, `proxy`, `module-final-step`), in the
command language.

## Builds

- **Progress**: `[n/N] module` with the elapsed time, in a status bar on
  the last row of the terminal (`--progress[:bar|line|no]`,
  `SCBI_PROGRESS`); the bar takes the whole width, the time on the right.
- **Build order**: without `--deps`, the modules of the command line are
  built after their dependencies (the order is displayed when changed).
- **Report log**: one report log per module, complete (no more
  truncation) and without color codes.
- **Missing OS packages**: the packages of a `native` variant to install
  are listed with the version of the module in the build plan
  (`boost-regex version 1.83 should be installed`), not `[v]`.
- **Hooks inherited under a name** (`inherit` with `name:`, called as
  `<name>-post-install`...) are part of the build id: changing them
  rebuilds the modules (rebuilt once after the upgrade).
- **Interrupted builds**: a build interrupted or failed (Ctrl-C, a change
  of `out-of-tree`...) is redone at the next run, meta-modules included.
- **Build identifier**: computed from the resolved plug-in (the hooks
  selected for the variant and the target, the functions, the variables)
  and the environment of the dependencies. Reformatting a plug-in,
  reordering its keys, its variables, its functions or its dependencies,
  or changing its own `env` hook no longer triggers a rebuild.
- **`purge@` and `force@`**: a module of the command line (or of the
  `modules` of an ini file) prefixed with `purge@` is purged before its
  build, with `force@` built even when up to date, the other modules
  being left alone: `scbi --deps force@c-gmp c-mpfr`. All the variants
  of the module, or the one given (`purge@c-gmp/shared`); also when the
  module is reached as a dependency; both prefixes together in any order
  (`purge@force@c-gmp`). With `--purge:only` only the `purge@` modules
  are purged, none built. A `force@` module keeps its build id when
  nothing changed (the modules depending on it are not rebuilt) and is
  not looked up in the binary stores. The prefixes are for the command
  line only: in a dependency or a build plan they are an error (also
  reported by `scbi lint`).
- **Binary store** (replaces the build cache): a module whose build is in
  a store is installed from it instead of built, its paths relocated to
  the sandbox; otherwise its installation is written to the writable
  stores. The key covers the build id, the keys of the dependencies (the
  `native` variants included), the normalized environment of the build
  and the OS: builds are shared between sandboxes, machines and users.
  - Off by default, used only with `--binary-store` (or the ini key
    `binary-store = yes`): the stores of the `binary-stores` key of the
    environment file (in order, read and written by default, `mode: ro`
    for read only), or the built-in local store `~/.cache/scbi/binaries`
    when the environment file defines none. An environment file listing
    stores can be shared: each run chooses (a machine without network
    builds without them). `--binary-store:pull` only reads the stores,
    `--binary-store:no` uses none (over the ini key).
  - Transports: `file://` (a directory, a NFS mount), `http(s)://` (GET,
    PUT), `ssh://` and `sftp://` (non-interactive, one shared connection,
    `SCBI_BINARY_STORE_SSH_OPTIONS`), and any scheme given by functions of
    the environment file (`binary-store-transports`, by scheme; for a
    built-in scheme they replace its operations one by one, and `options`
    adds arguments to curl, ssh or sftp).
  - Asynchronous writes: the remote stores (all but `file://`, or
    `async: yes|no` per store, `SCBI_BINARY_STORE_ASYNC=no` for none) are
    written in the background by an uploader, after the end of the run
    too, the failed writes retried; the build does not wait for the
    network.
  - `scbi binary-store --show-key|--list|--explain` (what differs when a
    build is not shared; `--list` shows the days since the last use of
    each entry), `--gc` (by default the entries not used for 30 days and
    the files left by interrupted writes; `--older-than`,
    `SCBI_BINARY_STORE_MAX_AGE`, `--max-size`, least recently used first),
    `--rm`, `--pending` and `--push` (the queued writes);
    `SCBI_BINARY_STORE_MAX_SIZE` (applied at the end of each build unless
    `SCBI_BINARY_STORE_AUTO_GC=no`); signed entries
    (`binary-store-sign`, `binary-store-verify`); a longer RPATH relocated
    with patchelf.
- **Parallel build**: `--parallel[=k]` (with `--deps`) builds up to k
  independent modules at the same time, one `build` or `tests` step at a
  time (`SCBI_BUILD_SLOTS`), the output of each module printed as one
  block; the build ids are the ones of a sequential build; aggregate
  meta-modules included (a meta-module with a plan hook makes the build
  sequential). A summary at
  the end (modules running, waiting for dependencies or for the build
  slot) and a timeline (`<target>-parallel.log`) show how parallel it
  was.
- **Step times**: the wall and CPU time of each step are recorded in
  `<target>-steps.log`; `--stat:full` summarizes the last run (time in
  the steps using many cores, CPU used).
- **Dependency check**: `--check-deps[:error|:trace]` (ini key
  `check-deps`) reports the files a module uses (dependency files of the
  compilers and of Ninja, shared libraries of its ELF files, imports of
  its Python files) installed by a module of the sandbox which is not one
  of its dependencies, and the dependencies none of whose files is used;
  `:trace` records everything the steps open or run with `strace`
  (tools, data, Python imports). `:isolate` runs the commands of the
  steps in a `bwrap` namespace holding only the declared dependencies
  (the sandbox, the global install directories, `$HOME`, `/usr/local`
  and `/opt` hidden; the global install directories replaced by a
  read-only view of the installations of the dependencies): an
  undeclared dependency is not there; with `:trace` the files looked for
  in vain because hidden are reported. The network is cut for the
  config, build and install steps (kept for the tests); `:trace` reports
  the connections they attempt, isolated or not, and the OS packages used
  (Debian and Ubuntu: `dpkg-query -S`) known as `os@` dependencies which
  no `os@` dependency of the module or of its dependencies gives
  (`build-essential` and the Essential packages excepted). The modes
  combine; the
  new `isolate` hook (paths, `network`, `none`) and `SCBI_ISOLATE_PATHS`
  give what a build needs outside the sandbox.
- **Reinstall**: the files of the previous installation of a module
  (its manifest) are removed from the global install directory before
  it is installed again: a file the module no longer installs is no
  longer left there (also wrong in the Bash driver). A `prefix` hook
  `none` (any case) skips the clean-up as it skips the global install.
- **Install conflicts**: a file of a module already in its global install
  directory, installed by another module of the sandbox, is reported
  before the copy (`warning: install conflict with c-bar (1 file):
  lib/libz.so`), a note when no module of the sandbox installs it (a file
  left or installed by hand); two modules of an aggregate meta-module
  installing the same file with different contents are reported too (an
  identical file, a license or an `__init__.py`, is not). With `--check-deps:error`
  a conflict with another module is an error and the copy is not done.
  The cost is a `stat` per file installed.
- **Aggregation**: the dependencies of the modules aggregated by a direct
  aggregate meta-module are not aggregated; a `build-depends` on a
  meta-module never uses the aggregated mode.

## Cross compilation

- **The environment comes from the plug-ins only**: the driver adds no
  compiler environment of its own (the `system-compiler` setting and the
  driver cross environment are removed). The plug-in `c-sandbox`, first
  item of the `build-depends`, gives the base environment with its
  variants: `c-sandbox` (the native sandbox, or the target with
  `--target`: the cross compiler and binutils of the sandbox, `pkg-config`
  and `cmake` set for the target libraries), `c-sandbox/host` (the tools
  running on the host, e.g. to build a cross compiler) and
  `c-sandbox/system` (the compiler and tools of the system only).
- **`host@` dependencies**: as the `:native` build dependencies of Debian,
  `host@<module>` in `depends`, `build-depends` or `tests-depends` is a
  tool running on the build machine (`host@c-gprbuild`, `host@c-cmake`).
  In a native build it is the module itself; in a cross build the module
  is not built for the target, its build for the host is used: its
  environment, `$PREFIX` and `module-dir`, and its build id (a new build
  of the tool rebuilds the module). With `--deps` it is built for the
  host by a run of the driver without `--target`; a `host@` aggregate
  meta-module gives the environment of its modules.
- **`native` discriminant**: set for a native build, as `cross` for a
  cross build: `if on native:` in a plug-in, `@on native use ...` or a
  barrier in a build plan.
- Many plug-ins fixed for cross builds (binutils, GNAT tools, AWS,
  libadalang-tools, gpr2...).

## Sources and updates

- Git, Subversion, Mercurial and archives (download with `cp`, `scp`,
  `curl`, `wget`, `ftp`), with the proxy settings of the environment file.
- The tar (uncompressed, gzip, Bzip2, XZ, Zstandard from Python 3.14) and
  zip archives are extracted by the driver; the `patches` hook is applied
  by the driver as GNU `patch -p1` (fuzz, `.rej` and `.orig` files, a
  patch already applied skipped).
- Fixed: with git < 2.25 (no `git submodule set-url`), rewriting the url
  of a submodule no longer damages the end of `.gitmodules` and
  `.git/config`.
- **`--update`**: one fetch per git module (the tags were fetched twice).
- **Without `--update` the remote is not accessed**: a module is built from
  the commits fetched last time (the Bash driver fetched the tags, and so
  the new commits, at every build). A module whose reference changes is
  still updated. The fetches use `origin` only.
- **`--update:prefetch`** (or `update = prefetch` in an ini file): the git
  clones and the archives of the modules of the build are updated ahead,
  in parallel (`SCBI_PREFETCH_JOBS`, default 4), while the modules before
  them are built; a module then only switches to its reference or
  extracts its archive. The result and the messages are those of
  `--update`. On a large project (143 modules, all up-to-date) the update
  went from 42 s to 15 s with the single fetch alone.

## Sub-commands

- `scbi lint`: checks the YAML plug-ins: unknown hooks and keys (with the
  closest name), structure, values, conditions, environment actions;
  warnings for empty hooks, `out-of-tree` in a meta-module, variables not
  known in a hook (knowing the variables of the environment file, of the
  dependencies — their `env` hooks and `with-variants` — and of the
  inherited plug-ins; not the text of the raw blocks), variables set but
  never used, invalid `log` levels. `--json` (issues with their line and
  column) and `--stdin` for the editors. The command-hook conditions
  (`is-dir()`, `is-file()`, `is-link()`, `ok()`, `status`...) are errors
  in the guards of the value and environment lists, where they cannot be
  evaluated. `scbi lint` and `scbi format` also handle the OS packages
  tables.
- `scbi format`: the canonical form (key order, `common` first, a body of
  one line inline); `--replace`, `--stdin`.
- `scbi show --resolved`: the plug-in of a module as the driver uses it
  for a variant and a target.
- `scbi show --freeze`: the build plan of the last build with every
  reference pinned (Git commits, archive versions), to rebuild the same
  sources later; the references not pinned are commented.
- `scbi show --plan-diff=<plan>`: the differences between the build of
  the current build plan and the one of another plan (`none`: no plan),
  the modules given or the ones of each plan with their dependencies, the
  `auto` variants resolved for the current OS: the modules with another
  variant or version, and the ones in one build only (OS packages
  included). The status is 1 when the builds differ, e.g. `scbi
  --plan=ver-2026-11 show --plan-diff=ver` after a freeze.
- `scbi show --rdepends[:direct|:full]`: the modules of the build plan
  (and of their dependencies) depending on the given modules, directly or
  through other modules, with the kinds of dependency (`c-foo:1.2 (build,
  test)`); an OS package can be given; without a build plan, all the
  plug-ins are walked. The former textual search of the plug-ins is
  `--rdepends:plugins`. `--depends` without a suffix is now
  `--depends:direct`; it lists every direct dependency, also the ones
  reached deeper first through another dependency.
- `scbi show --json`: the graph of the build (modules, versions,
  sources, licenses, dependencies, every parent of a module); `scbi show --sbom`: a CycloneDX 1.5
  SBOM. The new `license` hook (an SPDX expression) is not part of the
  build id.
- `scbi show --archive-sha256`: the `archive-sha256` lines of the
  archives of a build, to paste in the plug-ins.
- `scbi package <package> [os@-<name>]`: drafts the entry of the OS
  packages table for a package of the running distribution, looked up in
  Repology for every distribution of the table (alternatives and
  distributions without the package in comments); `--project=<name>`
  when the Repology project is not the one of the package.
- `scbi schema`: the JSON Schema of the plug-ins (completion and help in
  the editors).
- `scbi ini`: the sections of the ini files (`--json`).
- `scbi replay`: see *The command language*.
- `scbi store`, `scbi shell` (honours the `run` key of the ini files),
  `scbi source-archive`: ported.

## Python API

- New module `scbi.api` to use SCBI from a Python script, without
  building anything: a `Session` (plug-ins directory, environment file,
  build plan, target, as on the command line) gives the settings
  (version, OS, discriminants, directories), the plug-ins, their direct
  dependencies with their kind, variant and version (OS packages with
  their distribution packages and installed versions), the walk of the
  build plan in build order, and the calls of the functions of the
  plug-ins (`functions:`, e.g. a `ctest-dir` function in each plug-in,
  with a default in the environment file).
- Demos in `tools/` (`scbi-info.py`, `scbi-deps.py`, `scbi-call.py`,
  `scbi-plan-walk.py`, see `tools/README.md`); documented in the
  *Python API* section of the manual.

## VSCode extension

In `editors/vscode` (`make vscode` builds the `.vsix`):

- plug-ins: diagnostics of `scbi lint` while typing, *Format Document* with
  `scbi format`, completion and help of the hooks (with the YAML
  extension);
- build plans (`.plan-*`, `.scbi-plan-*`): highlighting (directives,
  groups and barriers, variants and versions) and completion;
- the sections of the `.scbi` ini files as tasks (`Ctrl+Shift+B`), the
  selected section and a run button in the status bar, an *SCBI Shell*
  terminal.

## Windows

The driver runs on Windows with the Python of MSYS2 (or Cygwin) and with
a Windows Python (MSYS2 providing bash, make and the other tools). With a
Windows Python, the scripts of the command hooks (`./configure`...) are
run by the interpreter of their `#!` line, and `PATH` stays in the Windows
form. Without the privilege for symbolic links, the links the driver makes
are junctions, else copies. `get-os-inc-dir`, `get-os-lib` and
`get-os-bin` also search the MinGW prefix (`$MINGW_PREFIX`). The CI runs
the testsuite on Windows for both Pythons. Not supported on Windows for
now: the parallel builds (`--parallel`, the build is sequential) and
`scbi replay --script` (a Bash script; PowerShell scripts are planned).

## OS packages

- **One table**: `scripts.d/.os-packages.yaml` replaces the
  `.pkgs-<distrib>` lists (and `make sync-os-deps`). Each `os@-<name>`
  alias gives the packages of a family (`dpkg`, `rpm`, `pacman`),
  overridden for a distribution or one of its versions (`fed:`,
  `deb~12:`); adding an alias or a distribution is one edit. Projects
  and users extend it with `.os-packages-<id>.yaml` next to it, or
  `.scbi-os-packages[-<id>].yaml` in `$SCBI_BDIR` or the current
  directory; an invalid table is an error at start-up.
- **Distributions in the table**: each one with its family and the
  os-release IDs it is detected by: a distribution is added without
  changing the driver. Known: Debian (`deb`), Ubuntu (`ubt`), Red Hat
  (`rhl`), CentOS (`cos`), Rocky Linux (`rky`, new), Fedora (`fed`) and
  MSYS2 (`mgw`, UCRT64 packages, was `mingw`).
- **Rocky Linux 9** is supported (CRB and EPEL repositories enabled).
- **dnf**: the available packages are listed once per run (start-up from
  about 5 s to 2 s on Rocky Linux), from the cache of the metadata, which
  is downloaded when there is none.
- `n/a` (a field missing from os-release) is no longer a discriminant.

## Testsuite (contributors)

The regression testsuite is now pytest (`make test`, drivers
`tests/drivers/testNNN.py`, parallel with pytest-xdist), with unit tests
(`make unit`); `make lint` checks the plug-ins of `scripts.d`.
