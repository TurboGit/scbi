# DevOps: tests, lint, static analysis

The Python environment and the dev tools are managed with
[uv](https://docs.astral.sh/uv/). The tools are declared as extras in
`pyproject.toml`:

| Extra  | Tools              | Used for       |
|--------|--------------------|----------------|
| `dev`  | pytest, pytest-xdist | tests         |
| `lint` | ruff               | lint / format  |
| `type` | ty                 | static analysis |

Run the commands from the directory containing `pyproject.toml`.

## Setup

Install the environment once (creates `.venv/` and keeps `uv.lock`
up to date):

```bash
uv sync --extra dev --extra lint --extra type
```

`uv run` re-syncs the environment automatically before each command,
so this step is only needed to warm up the environment.

## Tests (pytest)

Unit tests (`tests/unit`, the `testpaths` of `pyproject.toml`):

```bash
uv run --extra dev pytest
```

The regression test suite (`tests/drivers/testNNN.py`, in parallel with
pytest-xdist):

```bash
uv run --extra dev pytest -n auto tests/drivers
```

One driver only:

```bash
uv run --extra dev pytest tests/drivers/test001.py
```

With a JUnit XML report (`tests/junit.xml`, ignored by git):

```bash
uv run --extra dev pytest -n auto --junitxml=tests/junit.xml tests/drivers
```

## Lint (ruff)

Check (rules in `ruff.toml`):

```bash
uv run --extra lint ruff check .
```

Apply the safe automatic fixes:

```bash
uv run --extra lint ruff check . --fix
```

Format (`[format]` section of `ruff.toml`); `--check` only reports the
files that would be changed:

```bash
uv run --extra lint ruff format --check .
uv run --extra lint ruff format
```

## Static analysis (ty)

Type check `src/` and `tests/` (configuration in the `[tool.ty.*]`
sections of `pyproject.toml`):

```bash
uv run --extra type ty check
```

## CI (GitLab)

`.gitlab-ci.yml` runs the same commands in GitLab CI: `tests` (unit + 
regression drivers, JUnit report) must pass, while `lint` and `static-analysis`
are allowed to fail (a warning in the pipeline).

## CI (GitHub)

`.github/workflows/ci.yml` is the GitHub Actions counterpart: the same jobs,
the `tests` matrix (Python 3.9 to 3.14) being a plain job matrix, the JUnit
reports uploaded as artifacts. `lint` and `static-analysis` only warn: their
findings are warning annotations and the jobs fail only when ruff or ty
themselves fail. It does not run on a tag push (see the release below).

## Release (GitHub)

`.github/workflows/release.yml` runs on a version tag (`v*`): pushing the
tag (`git push origin v12.7`) starts it, or by hand for an existing tag
(`gh workflow run release.yml -f tag=v12.7`). It runs the jobs of `ci.yml`
on the tag, builds the reference manual (`make -C doc CORE_VER=<tag>`, with
LaTeX and Inkscape) and creates a draft GitHub release for the tag with
`scbi.pdf` attached and generated notes (a run again replaces the PDF).
The tests must pass; the draft is published by hand.

## Generated files

The tools above (and `uv sync`) create local artefacts that must not be
committed; they are listed in `.gitignore`:

- `.venv/` — the uv virtual environment
- `.ruff_cache/` — ruff's cache
- `build/` — setuptools build output
- `.cache/` — driver plan cache
- `__pycache__/`, `.pytest_cache/`, `tests/junit.xml` (tests)

`uv.lock` is the environment lock file: keep it tracked.
