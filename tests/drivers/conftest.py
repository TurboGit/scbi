"""pytest plumbing of the regression drivers (testNNN.py): the fixture
``t`` (tests/harness.py) gives each driver its own test root; the checks
which failed are reported when the driver ends."""

import json
import os
import shutil
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import Driver, make_root

#  the built-in local binary store of the user (scbi.binstore.stores):
#  the drivers keep HOME, a run using it by mistake would fill it
USER_STORE = Path(os.environ.get("HOME", "/nonexistent")) / ".cache" / "scbi" / "binaries"


def _leaked_entries(since: float, roots: tuple[str, ...]) -> list[Path]:
    """The JSON of the entries of the user's local store written since
    ``since`` by a build of a test root (their origin sandbox in it); the
    builds of the user, concurrent, are not touched."""
    out = []
    if not USER_STORE.is_dir():
        return out
    for path in USER_STORE.glob("*/*/*.json"):
        try:
            if path.stat().st_mtime < since:
                continue
            origin = json.loads(path.read_text()).get("origin", {})
        except (OSError, ValueError):
            continue
        if any(str(v).startswith(roots) for v in origin.values()):
            out.append(path)
    return out


def _remove_entry(json_path: Path) -> None:
    key = json_path.name[:-len(".json")]
    module_dir = json_path.parent
    json_path.unlink(missing_ok=True)
    for f in module_dir.glob(f"{key}.*"):
        f.unlink(missing_ok=True)
    for d in (module_dir, module_dir.parent):
        try:
            d.rmdir()
        except OSError:
            break


@pytest.fixture
def t(request, tmp_path) -> Iterator[Driver]:
    root = tmp_path / "tests"
    root.mkdir()
    make_root(root)
    start = time.time() - 1
    yield Driver(root, str(request.path))
    #  a driver must not write to the user's local binary store: the
    #  entries removed, the driver failed
    leaked = _leaked_entries(start, (str(tmp_path), os.path.realpath(tmp_path)))
    for path in leaked:
        _remove_entry(path)
    if leaked:
        leaked_entries = ", ".join(
            f"{path.parent.name}/{path.name[:16]}"
            for path in leaked
        )
        message = (
            f"entries written to the user's binary store {USER_STORE} "
            f"(removed): {leaked_entries}"
        )
        raise pytest.fail.Exception(message, pytrace=False)


#  The drivers building the C sources of the test repositories with the
#  Linux conventions of the test plug-ins (lib*.so, LIBRARY_PATH and
#  LD_LIBRARY_PATH lists separated by :, -l of a .so): skipped on Windows
#  (MinGW gcc links neither a .so nor these lists)
LINUX_C_BUILDS = frozenset((
    "test004", "test005", "test006", "test007", "test008", "test009", "test010", "test012", "test014",
    "test015", "test024", "test033", "test035", "test036", "test043", "test044", "test045", "test046",
    "test052", "test066", "test076", "test083", "test086", "test089", "test091", "test098", "test100",
    "test109", "test113", "test117", "test118", "test119", "test120", "test122", "test125", "test129",
    "test134", "test135", "test136", "test138", "test140", "test143", "test144", "test146", "test147",
    "test148", "test152", "test153", "test154", "test155", "test156", "test157", "test158", "test159",
    "test160", "test165", "test166", "test178", "test181", "test182", "test184", "test186", "test206",
    "test207", "test209", "test210", "test214", "test216", "test217", "test225", "test227",
))


#  The drivers checking the define-var of Linux (: lists, the PATH given):
#  on Windows the lists are ; separated and PATH in the Windows form
LINUX_DEFINE_VAR = frozenset(("test017", "test037", "test073", "test093", "test114", "test202", "test203"))
#  The drivers checking the OS packages of the host (dpkg-query of Debian,
#  the version of the gcc package for the auto variants)
HOST_PACKAGES = frozenset(("test041", "test057", "test070", "test071", "test074", "test078", "test079",
                           "test090", "test096", "test108", "test121", "test150", "test205"))
#  The drivers of the parallel builds (no fcntl nor mkfifo on Windows: the
#  build is sequential there)
PARALLEL_BUILDS = frozenset(("test208", "test236"))
#  The drivers using Linux paths outside the sandbox (/etc, /tmp)
LINUX_PATHS = frozenset(("test204", "test221", "test223", "test224"))
#  The replay scripts run by bash (realpath -m of GNU, Linux paths)
REPLAY_SCRIPTS = frozenset(("test179",))
#  Linux tools: the ELF links relocated (test211), an ssh:// URL made of a
#  local path (test215), the bwrap isolation of --check-deps (test229)
LINUX_TOOLS = frozenset(("test211", "test215", "test229"))
#  svn of MSYS2 (Cygwin paths) switching branches through the vcs link
MSYS2_SVN = frozenset(("test107",))
#  Skipped on Windows, with the reason
WINDOWS_SKIPS = (
    (LINUX_C_BUILDS, "Linux C build of the test plug-ins (.so, : lists)"),
    (LINUX_DEFINE_VAR, "define-var of Linux (Windows: ; lists, Windows PATH)"),
    (HOST_PACKAGES, "OS packages of a Debian host"),
    (PARALLEL_BUILDS, "parallel builds (sequential on Windows)"),
    (LINUX_PATHS, "Linux paths outside the sandbox (/etc, /tmp)"),
    (REPLAY_SCRIPTS, "replay scripts run by bash"),
    (LINUX_TOOLS, "Linux tools (ELF, ssh URL of a local path, bwrap)"),
    (MSYS2_SVN, "svn of MSYS2 switching branches through the vcs link"),
)


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "requires(*tools): skip the driver if an external tool (hg, svn...) is not installed"
    )


def pytest_collection_modifyitems(config, items):
    for item in items:
        for names, reason in WINDOWS_SKIPS if sys.platform == "win32" else ():
            if item.path.stem in names:
                item.add_marker(pytest.mark.skip(reason=f"Windows: {reason}"))
        for marker in item.iter_markers(name="requires"):
            missing = [tool for tool in marker.args if shutil.which(tool) is None]
            if missing:
                item.add_marker(pytest.mark.skip(reason="not installed: " + ", ".join(missing)))


#@pytest.hookimpl(wrapper=True)
@pytest.hookimpl(hookwrapper=True)
def pytest_pyfunc_call(pyfuncitem):
    result = yield
    driver = pyfuncitem.funcargs.get("t")
    counts = os.environ.get("SCBI_TEST_COUNTS")
    if counts and isinstance(driver, Driver):
        #  the number of checks of each driver (to compare two runs)
        with open(counts, "a", encoding="utf-8") as f:
            f.write(f"{Path(driver.test_file).stem} {driver.checks}\n")
    if isinstance(driver, Driver) and driver.failures:
        raise pytest.fail.Exception(driver.report(), pytrace=False)
    return result
