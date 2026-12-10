# SCBI Python API demos

Scripts using `scbi.api` (the *Python API* section of `doc/scbi.tex`) to
read an SCBI set-up without building anything. They take the `scbi`
package from `../src` when run from the repository, else from the
installation of `make` (`~/.local/lib/scbi`).

All of them accept the options selecting the set-up, as `scbi` does:

| Option | |
|--------|---|
| `--plugins=DIR` | the plug-ins directory (default: `$SCBI_PLUGINS`, else `~/.config/scbi`) |
| `-e ENV`, `--env=ENV` | the environment file |
| `--plan=PLAN` | the build plan |
| `-t TARGET`, `--target=TARGET` | the target |
| `--build-dir=DIR` | the build directory |

## scbi-info.py: the set-up

Version, host and OS, discriminants, plug-ins and plans available, the
directories used.

```
$ tools/scbi-info.py --plugins=scripts.d
SCBI           : v12.6
host           : x86_64-linux-gnu
OS             : deb 13
discriminants  : deb x86_64 linux debian gnu native ...
plug-ins       : 107
plans          : default

directories
  build        : /home/me/dev/builds
  prefix       : /home/me/dev/builds/install
  ...
```

## scbi-deps.py: a plug-in and its dependencies

The plug-in (file, inherited plug-ins, variants, functions), then its
direct dependencies with their kind (`default`, `build`, `tests`) and
their variant and version in the plan; for an OS package (`os`), the
installed version and the distribution packages. `--closure` adds all
the modules needed to build it, in build order. Other module references
set their variant/version in the plan, as on the `scbi` command line.

```
$ tools/scbi-deps.py --plugins=scripts.d c-darktable
plug-in   : c-darktable (c-darktable.yaml)
...
dependencies
  os@-cairo-dev            default  os       1.18.6  [libcairo2-dev]
  ...
  c-exiv2                  default  native   0.28.9
```

## scbi-call.py: a function of the plug-ins

Calls a function (`functions:` of the plug-ins) for each module able to
call it, by default all the plug-ins; `--arg` gives its arguments. A
default can be given by the environment file, the plug-ins overriding
it, e.g. a `ctest-dir` function:

```yaml
# .env-ctest.yaml
functions:
  ctest-dir:
    params: [DIR]
    run: echo $DIR
```

```
$ tools/scbi-call.py -e ctest --arg=build ctest-dir
c-foo: build/tests/unit
c-bar: build
...
```

## scbi-plan-walk.py: a build plan

The modules of the plan with their variant and version, then the build
order of the modules (default: the ones of the plan), each with the
modules needing it and the kind of the dependency; `--tests` adds the
tests dependencies.

```
$ tools/scbi-plan-walk.py --plugins=scripts.d c-lcms2
plan: default
  c-readline               default      VERSION  6.2
  ...

build order of c-lcms2
  1. c-sandbox/system:NONE <- c-lcms2 (build)
  2. c-lcms2/default:NONE <- @root (default)
```

`scbidemo.py` holds the part common to the demos (finding the package,
the options): a script of your own only needs `from scbi.api import
Session`.
