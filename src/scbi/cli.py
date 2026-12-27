"""Command line entry point of the Python SCBI driver."""

from __future__ import annotations

import os
import signal
import sys
import time

from scbi.driver import Driver
from scbi.errors import Exit, NotImplementedYet
from scbi.plugin.formats import PluginFormatError
from scbi.plugin.registry import LegacyPluginError, PluginError


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if sys.platform == "win32":
        #  UTF-8 (a pipe or a file has the ANSI code page: no ↳) and \n
        #  line ends in the output read by the MSYS2 tools; a console
        #  handles them too
        for stream in (sys.stdout, sys.stderr):
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8", newline="\n")
    #  $0 of the Bash driver (the wrapper script gives its own)
    argv0 = os.environ.get("SCBI_ARGV0", "scbi")
    driver = Driver(argv0)
    try:
        return driver.main(argv)
    except Exit as e:
        return e.status
    except KeyboardInterrupt:
        interrupted(driver)
        return 130
    except (LegacyPluginError, PluginFormatError, PluginError) as e:
        sys.stdout.flush()
        print(driver.home_text(f"error: {e}"), file=sys.stderr)
        return 1
    except NotImplementedYet as e:
        sys.stdout.flush()
        print(f"scbi (python): not implemented yet: {e}", file=sys.stderr)
        return 1
    finally:
        sys.stdout.flush()
        driver.clean_up()


def interrupted(driver: Driver) -> None:
    """Ctrl-C: one message, no traceback (none in a worker of a parallel
    build: the main process says it); a second Ctrl-C meanwhile ignored."""
    from scbi import parallel

    try:
        previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    except ValueError:
        #  not the main thread (the driver run by a program)
        previous = None
    try:
        if parallel.is_worker(driver):
            return
        log = getattr(driver, "log", None)
        if log is not None:
            log.interrupted()
        else:
            sys.stdout.write(f"\n{time.strftime('%Y/%m/%d %H:%M:%S')} : build has been interrupted\n")
            sys.stdout.flush()
    finally:
        if previous is not None:
            signal.signal(signal.SIGINT, previous)
