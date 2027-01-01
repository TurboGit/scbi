# SCBI — changes since v14.1

The changes of the driver since v14.1. The notes of v14.1 are attached to
the v14.1 release; the reference manual (`doc/scbi.tex`) describes every
feature in detail.

## Highlights

- **A failing install is run again**: the next run restarts at the step
  which failed, without building the module again.
- **One record file**: the many files of the builds in the sandbox are
  replaced by `state.yaml`, read with `build-info`, `source-refs` and
  `scbi.api`.
- **Cross builds**: the `host@` dependencies are built once, also in a
  parallel build, and no longer cause useless rebuilds; `scbi sysroot` and
  the target distribution are no longer experimental.
- **Help**: `scbi` lists its sub-commands, and each one describes itself
  with `--help`.

## Upgrading from v14.1

- **Records of the sandbox**: the files `build-id*`, `build-deps*`,
  `source-id*`, `source-ref`... of the sandbox are replaced by
  `state.yaml`, one per module and one per build directory. An existing
  sandbox is converted module by module when it is built, without any
  rebuild. This is one way: a former driver rebuilds the modules
  converted. The hooks reading these files must use `build-info` and
  `source-refs` (`scbi lint` reports them, see *The command language*),
  the scripts `scbi.api`. To force a build use `--force`, not the removal
  of a `build-id` file.
- **Rebuilds**: the modules with hooks of a testsuite or a `run` hook, and
  the modules depending on them, are rebuilt once: these hooks are no
  longer part of the build id (see *Builds*).
- **Module references**: the versions `keep` and `force` are replaced, the
  former ones are errors giving the new form (command line, ini files,
  build plans, dependencies):
  - `<module>:keep` is now the prefix `keep@<module>`, as `force@` and
    `purge@`: on the command line and in the `modules` of an ini file only,
    not in a build plan. It also works for a module without a reference in
    the build plan, for one variant (`keep@<module>/<variant>`), and wins
    over `--force` and `--purge`.
  - `<module>:force` is now `<module>:unskip`: it cancels a `:skip` of the
    build plan and has nothing to do with `force@`. A variant given with it
    is used (it was ignored).
  - A version given on the command line (`<module>:v2`) now builds the
    module even when the build plan skips it.
- **Ini files**: the precedence of the sections is fixed, a value which
  was ignored may now apply (see *Ini files*).

## The command language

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
- **Build id**: the hooks not run by the build of a module are no longer
  part of its build id: the ones of its testsuite (`tests`, `pre-tests`,
  `post-tests`, `tests-env`, `tests-depends`) and `run`. Changing them
  does not rebuild the module and the modules depending on it; `--tests`
  runs the testsuite of a module up to date too. Their binary keys change
  once.
- **`targets`** (a new hook): the targets a module can be built for, shell
  patterns of the target triplet (`'*mingw*'`, `'x86_64-*'`). A build for
  another target stops with an error before any module is built, also when
  the module is a dependency or is in a meta-module. `c-win32ada`,
  `c-wposix`, `c-mingw` and `c-mingw-header` use it.
- **Archives**:
  - a module with an `archive` hook and no `vcs` hook is built from its
    archive whatever its reference: without a version (`$VERSION` is then
    `NONE`) or with a version given without `#` (it was reported as having
    no sources);
  - an archive already extracted for the same version is not extracted
    again when the module was built from another origin in between.
- **Auto variants**: when the standard variant is selected only because
  packages of the `native` variant are not installed, a hint lists the
  packages to install.
- **`--dry-run`** does not touch the installation of the aggregate
  meta-modules any more: it removed and copied it again, and ran their
  setup and wrapup hooks and the final step.
- **Final step**: a module which is a default dependency of any module of
  the build is given to `module-final-step` with the kind `default`, even
  when it was first reached by a `build-depends`.
- **Features** with several dashes in their name (`--enable-a-b-c`) are
  found (they were never seen as enabled).
- A build no longer stops with a traceback when `$SCBI_ROOT` does not
  exist (`SCBI_BDIR` set elsewhere).

## Parallel builds

- **`host@` dependencies**: a dependency for the host of a cross build is
  built once, with its dependencies, before the modules needing it. It was
  built by the worker of each of them: rebuilt while another module was
  using it (its installation missing under it), and without its own
  dependencies. It is never built at the same time as a module it builds
  for the host is built for the target. The modules of the run for the
  host are displayed in blocks of their own.
- A dependency given with a variant or a version in a plug-in (`c-foo:#1`
  in a `build-depends`) is built with it when the build plan has no
  reference for the module (the version was lost).
- The spinner of the status bar uses the full height of the character
  (8-dot braille).

## Cross compilation

- **A module built for the host and for the target**: the modules
  depending on it use the build id of its build for their target. They
  used the one of its last build, whatever the target: they were rebuilt
  when the order of the two builds changed (a parallel build, a sequential
  one after it), `↳ <module> changed` though nothing changed.
- A module handled by a run for the host is not checked again by the next
  ones of the same build.
- The **target distribution** (`SCBI_TARGET_OS_NAME`, `SCBI_SYSROOT`) and
  **`scbi sysroot`** are no longer experimental: the names of their
  variables, the fields of the OS packages table and the lock list are
  stable.
- **`scbi sysroot`** runs the install scripts of the packages (`dot -c` of
  graphviz, the certificates of `ca-certificates`...): they are
  interpreted, without shell, their programs of the target run by an
  emulator (`SCBI_SYSROOT_EMULATOR`, default `wine` for Windows).

## Sub-commands

- **`scbi`** without argument lists the sub-commands with a short
  description (it listed the options of the builds); `scbi --help` lists
  the sub-commands, then the options. `scbi <command> --help` gives the
  purpose of the sub-command and some examples, with its options.
- The home directory is written `~` in the help, the messages and the
  report logs. The outputs read by programs (JSON, build plans, scripts)
  keep the full paths.
- **`scbi lint`** reports:
  - an option given to a built-in which has none (`make-dir -p`), an
    error: the hook failed when it was run;
  - a module of `build-depends` or `tests-depends` also in `depends`,
    where it is enough;
  - the hooks reading the former record files of the sandbox.
- **`scbi package`** finds the Python modules having another project or
  another name in some distributions, and looks up a package missing from
  the running version of a distribution in its previous versions and in the
  other distributions of the family. A request refused by Repology (too
  many requests) is sent again.

## Ini files

- A value replaces the one of the global settings, of `common` and of
  `scbi-<sub-command>`, in this order, for all the keys; the command line
  replaces them all. Before, a section could not change `env`, `plan`,
  `target`, `jobs` and the directories of the global settings, `common`
  could replace the values of the section given by `--ini`, and `safe`,
  `tar`, `no-patch`, `clear-cache` and `tests` could not be set back to
  `no`.
- The keys `tar` and `clear-cache` work (the build stopped with an error).
- A value can contain the character `=` (`options = --jobs=4`; the line was
  ignored).

## Python API

- `Session.build_info` and `Session.source_refs` give the records of the
  builds of the sandbox: ids, sources, dependencies and steps.

## Windows

- `PYTHONPATH` is given with the separator of the platform to the runs for
  the host and to the uploader of the binary store: they failed when it
  was already set (`No module named scbi`).

## OS packages

- Fixed for RHEL and Rocky Linux: lark, NLopt and xlwt.
- libAfterImage added for RHEL, CentOS Stream and Rocky Linux 9.
- python3-toml removed for Fedora 44 and CentOS Stream 10, which no longer
  have it.

## Documentation

- The reference manual has an introduction (vocabulary, a first build, what
  a build does), overview tables of the hooks, functions, built-in commands
  and ini keys, and is reworded and simplified. The appendix on the Bash
  plug-ins is removed.
