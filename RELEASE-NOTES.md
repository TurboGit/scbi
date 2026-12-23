# SCBI — changes since v13.0

The changes of the driver since v13.0. The notes of v13.0 (the Python
driver compared with the Bash driver) are attached to the v13.0 release;
the reference manual (`doc/scbi.tex`) describes every feature in detail.

## Highlights

- **Windows**: the driver runs on Windows, with the Python of MSYS2 and
  with a Windows Python, with the features of Linux, parallel builds
  included; the CI runs the testsuite on both.
- **One OS packages table**: the `os@` aliases of all the distributions
  in one YAML file, the distributions detected from it, and the new
  `scbi package` to draft an entry from Repology.
- **Rocky Linux 9** is supported.
- **Python API**: the new module `scbi.api` to use SCBI from a script.

## Upgrading from v13.0

- **OS packages**: the `.pkgs-<distrib>` lists and the users'
  `.scbi-pkgs-<distrib>` files are no longer read: the `os@` aliases are
  in the YAML table `.os-packages.yaml`, extended by
  `.scbi-os-packages[-<id>].yaml` files (see *OS packages*).
- **MinGW**: the MSYS2 distribution is now `mgw` (`SCBI_OS_NAME` and
  discriminant): `@on mingw` in a build plan becomes `@on mgw`, and a
  group `[ = mingw` becomes `[ = mgw`.
- **Plug-ins directory**: `SCBI_PLUGINS` is the one of the environment,
  else `$HOME/.config/scbi`, never `scripts.d` of the current directory.
- **Rebuilds**: the modules calling hooks inherited under a name are
  rebuilt once (see *Builds*), as are the modules with hooks of a
  testsuite or a `run` hook, and the modules depending on them (no
  longer part of the build id, see *Builds*). Extracted archives are
  extracted once more, without rebuild (see *Sources and updates*).
- **Records of the sandbox**: the files `build-id*`, `build-deps*`,
  `source-id*`, `source-ref`... of the sandbox are replaced by
  `state.yaml`, one per module and one per build directory. An existing
  sandbox is converted module by module when it is built, without any
  rebuild. This is one way: a former driver rebuilds the modules
  converted. The hooks reading these files must use `build-info` and
  `source-refs` (`scbi lint` reports them, see *The command language*),
  the scripts `scbi.api`. To force a build use `--force`, not the removal
  of a `build-id` file.
- **Functions are not hooks**: the functions of a plug-in
  (`functions:`) are no longer inherited with the plug-in; list the ones
  to inherit with the new key `functions:` of `inherit`. A function named
  `<module>-<name>` is no longer a custom hook of the module:
  `custom-hooks` of `inherit` names hooks only (a function there is an
  error), and `hook-output` calls hooks only, use `function-output` for a
  function (see *Plug-ins* and *The command language*).

## Plug-ins (YAML)

- **Replacing modules**: a plug-in can stand for another module in the
  dependencies of all the modules (`replaces: c-lcms2` in `p-lcms2.yaml`)
  and in the modules of the meta-modules, so a
  private plug-in getting the sources from another place is used by the
  public plug-ins and meta-modules unchanged; the dependencies it
  inherits are replaced in turn. A build plan gives replacements too,
  `@replace c-lcms2 use p-lcms2` or by pattern `@replace c-* use p-*`, and
  disables one with `@replace c-lcms2 use c-lcms2`. A replaced module
  given on the command line (`scbi c-lcms2`) disables all the
  replacements of the run: the public module with the public
  dependencies (see *Replacing modules*).
- **`inherit` with `functions: [...]`**: the functions of the parent to
  inherit, by name (a function the parent does not have is an error);
  without it no function is inherited. A hook inherited from a plug-in
  still calls the functions of this plug-in.
- **`elif` and `else`**: a guarded item of a list (`if <condition>:`) may
  be followed by `elif <condition>:` and `else:` branches, each one item
  or an indented list of items.
- A plain list item with `: ` inside quotes (`- VAR = "a: b"`) is no
  longer read as a mapping.

## The command language

- **`function-output <module> <function> [<args>]`**: a new function,
  the output of a function of the plug-in of another module (or one it
  inherits by name), empty when it has none; e.g. a meta-module asking
  each of its modules for a directory. `hook-output` is now for hooks
  only.
- **`move SRC... DEST`**: a new built-in replacing `mv`, safe as `copy`
  and `delete` (it only works in the sandbox, `$SCBI_BDIR` and the
  install prefix);
  `scbi lint` reports the `mv` commands it can replace.
- **`calc <expression>`** (integer arithmetic, replaces `expr`) and
  **`format <format> <args>...`** (replaces `printf`): new functions.
- **`build-info <field> [<module>]`** (a new function: source id, build
  id, origin, reference and revision of the sources of a build) and
  **`source-refs [<format>] <module>...`** (a new built-in: a line per
  source reference) read the records of the sandbox.

## Builds

- **A failing install is run again**: a module whose `post-install` or
  `wrapup` hook failed was reported up to date (`no build needed`) by the
  next run. The status of each step is now recorded, and the next run
  restarts at the install (or the wrapup) when the build itself is still
  valid. Changing only the install hooks of a module installs it again
  without building it. `--force` still runs all the steps.
- **Cross builds, a module built for the host and for the target**: the
  modules depending on it use the build id of its build for their target.
  They used the one of its last build, whatever the target: they were
  rebuilt when the order of the two builds changed (a parallel build, a
  sequential one after it), `↳ <module> changed` though nothing changed.
- **Parallel builds, `host@` dependencies**: a dependency for the host of
  a cross build is built once, with its dependencies, before the modules
  needing it. It was built by the worker of each of them: rebuilt while
  another module was using it (its installation missing under it), and
  without its own dependencies. It is never built at the same time as a
  module it builds for the host is built for the target. The modules of
  the run for the host are displayed in blocks of their own.
- **Parallel builds**: a dependency given with a variant or a version in
  a plug-in (`c-foo:#1` in a `build-depends`) is built with it when the
  build plan has no reference for the module (its worker was given the
  module name only, the version lost).
- **Cached module plan**: the `@alias` of the build plan are kept when
  the module plan comes from the cache (they were ignored, a dependency
  on an aliased plug-in then not found).
- **Build directory of a new version**: the build directory of an
  out-of-tree module is removed before its configuration when the module
  is built from another version, branch or tag than the last time (an
  old CMake cache kept the settings of the former version); new commits
  of the same branch still build incrementally.
- **Missing OS packages**: the packages of a `native` variant to install
  are listed with the version of the module in the build plan
  (`boost-regex version 1.83 should be installed`), not `[v]`.
- **Build id**: the hooks not run by the build of a module are no longer
  part of its build id: the ones of its testsuite (`tests`, `pre-tests`,
  `post-tests`, `tests-env`, `tests-depends`) and `run`. Changing them
  does not rebuild the module and the modules depending on it; `--tests`
  runs the testsuite of a module up to date too. Their binary keys change
  once.
- **Hooks inherited under a name** (`inherit` with `name:`, called as
  `<name>-post-install`...) are part of the build id: changing them
  rebuilds the modules.
- **Auto variants**:
  - when the OS packages of the `native` variant resolve to no package
    on the distribution, the standard variant is built ("no OS package
    on <distribution>");
  - each package of an `os@` alias of several packages is reported;
  - an `os@` dependency without alias is an unknown dependency: the
    standard variant is used;
  - a cached plan is no longer reused from another plug-ins directory
    (the key has the plug-ins directory and the aliases), and
    `scbi show` neither reads nor writes the plan cache.
- **Parallel builds**: the setup of a meta-module is done before its
  modules, its wrapup after them, as in a sequential build; the live
  output is the one of the module holding the build slot (a paused module
  ends with `... to be continued (waiting for a build slot)` and is
  continued later, marked `(continued)`); in the status bar a step is a
  symbol (▶ starting, ⤓ setup, ☰ config, ⧗ build, ⇩ install, ※ tests,
  ■ wrapup), its letter when the terminal cannot show it; the spinner
  uses the full height of the character (8-dot braille).
- **Ctrl-C**: an interrupted build displays `build has been interrupted`
  in red (also with `--quiet`, and in the report log of `build`) and
  exits with the status 130, without a Python traceback; the modules of
  a parallel build in progress are stopped, the message is displayed
  once.
- **Aggregated modules**: a dependency of a module of an aggregated
  module is no longer marked `IS_AGGREGATED=direct`.
- **Build plans**:
  - in a group, the variant additions and removals (`] /-x+y`) are
    applied in the order they are written;
  - an explicit `/default` variant is kept when a group adds variants
    (`m/default` with `/+core` gives `m/default.core`);
  - `@` in the variants of `@load <plan>/<variants>` stands for the
    variants of the current plan (`@load another/me.@`).

## Cross compilation

- A module may depend on its own build for the host
  (`host@<module>` in its `build-depends`, guarded with `if cross`), for
  a library whose build runs its own code generator.
- The build for the host of a `host@` module has the variant of the plan
  for the host (a group for the target giving it another variant no
  longer applies).
- The environment of a `with-variant` is given in cross builds.
- A `host@` module is no longer listed as a missing OS package.
- **Target distribution** (experimental): in a cross build, the `os@`
  dependencies of the `depends` and `tests-depends` are packages of a
  distribution of the target (`SCBI_TARGET_OS_NAME`, else the new field
  `targets` of the OS packages table: `mgw` for
  `x86_64-w64-mingw32ucrt`), installed in a sysroot (`SCBI_SYSROOT`);
  the ones of the `build-depends` stay packages of the host. The
  discriminant `target-<name>` is set. Cross builds to
  `x86_64-w64-mingw32ucrt` now have one: `SCBI_TARGET_OS_NAME=none`
  keeps the packages of the host for them. Without target distribution
  nothing changes.
- **`c-sandbox`**: with a target distribution, the CMake toolchain file
  and the pkg-config files of the sysroot are given to the build, and for
  a Windows target wine runs the programs of the target.

## Sources and updates

- **Archives**:
  - the extracted sources are reused only when they come from the same
    archive (file, sub-directory and SHA-256, recorded in
    `archive-src-id`): a local archive is no longer extracted at each
    run, and changing the sub-directory of the `archive` hook extracts
    it again;
  - a local `.sha1` file which is not a SHA-1 (an error page saved by a
    former driver) is ignored and removed;
  - the SHA-1 is downloaded in a file of the process (concurrent runs
    no longer share it).
  - a module with an `archive` hook and no `vcs` hook is built from its
    archive whatever its reference: without a version (`$VERSION` is
    then `NONE`) or with a version given without `#` (it was reported as
    having no sources).
- **Patches**: a git diff of a missing file is reported and skipped, the
  patch failing, as with GNU patch (it was a crash).
- **git**: the default branch is found without `origin/HEAD` (a clone of
  a bundle by a recent git); the `vcs` and `src` links are replaced when
  the sources are handled again (`--safe`).

## Sub-commands

- **`scbi sysroot [--list|--upgrade|--lock=<file>] <modules>`** (new,
  experimental): installs in the sysroot of a cross build the packages of
  the target distribution needed by the modules (pacman distributions:
  MSYS2), with a lock list to install the same versions again; writes the
  CMake toolchain file of the cross build. The install scripts of the
  packages (`dot -c` of graphviz, the certificates of `ca-certificates`...)
  are interpreted, without shell, their programs of the target run by an
  emulator (`SCBI_SYSROOT_EMULATOR`, default `wine` for Windows).
- **`scbi package <package> [os@-<name>]`** (new): drafts the entry of
  the OS packages table for a package of the running distribution, looked
  up in Repology for every distribution of the table (alternatives and
  distributions without the package in comments); `--project=<name>`
  when the Repology project is not the one of the package. It needs no
  query tool of the distribution, and runs on Windows (MSYS2 packages).
- **`scbi lint`**: the command-hook conditions (`is-dir()`, `is-file()`,
  `is-link()`, `ok()`, `status`...) are errors in the guards of the value
  and environment lists, where they cannot be evaluated. `scbi lint` and
  `scbi format` also handle the OS packages tables.
- **`scbi lint`** warns about the duplicates in the dependency hooks
  (`modules`, `depends`, `build-depends`, `tests-depends`): a module
  listed twice in a list, listed in `common` and again in a variant, or
  listed in all the variants (to move to `common`, or to put in a new
  `common` hook).
- **`scbi show --depends`** lists every direct dependency, also the ones
  reached deeper first through another dependency.
- **`--standalone`**: `bin/scbi` of the archive runs
  `${SCBI_PYTHON:-python3}`.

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
- `Session.build_info` and `Session.source_refs` give the records of the
  builds of the sandbox: ids, sources, dependencies and steps.
- Demos in `tools/` (`scbi-info.py`, `scbi-deps.py`, `scbi-call.py`,
  `scbi-plan-walk.py`, see `tools/README.md`); documented in the
  *Python API* section of the manual.

## Windows

The driver runs on Windows with the Python of MSYS2 (or Cygwin) and with
a Windows Python (MSYS2 providing bash, make and the other tools). With a
Windows Python, the scripts of the command hooks (`./configure`...) are
run by the interpreter of their `#!` line, and `PATH` stays in the Windows
form. Without the privilege for symbolic links, the links the driver makes
are junctions, else copies. `get-os-inc-dir`, `get-os-lib` and
`get-os-bin` also search the MinGW prefix (`$MINGW_PREFIX`). The CI runs
the testsuite on Windows for both Pythons. `scbi replay --script`
writes the same Bash script as on Linux, run with the bash of MSYS2.

The parallel builds (`--parallel`) work on Windows as on Linux: with a
Windows Python the build slots are a named semaphore, the locks of the
modules built at the same time are file locks (`LockFileEx`), and a
module failing or interrupted is killed with its processes (`make`, the
compilers).

The Windows support is now complete: every feature of the driver works
on Windows as on Linux. The only differences come from Linux tools
without a Windows counterpart: the isolation of `--check-deps:isolate`
(`bwrap`: without it the build goes on with a warning, not isolated),
`--check-deps:trace` (`strace`), and the CPU time of the steps, not
measured (`-1` in `<target>-steps.log`, no cores used in `--stat:full`).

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
- New aliases (Boost, Cython, expat, lzma, zstd, netCDF, YAML, qmake,
  PyQt5 and its sip module on MSYS2...) and fixed rpm names;
  `os@-pypy-setuptools` removed.
