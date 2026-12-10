"""Common part of the SCBI API demos: finding the scbi package and the
options selecting the set-up (plug-ins directory, environment file, build
plan, target, build directory).

The scbi package is taken, in order, from the src directory of the
repository holding this file, from $PYTHONPATH, then from the
installation of ``make`` (~/.local/lib/scbi).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent.parent / "src"
if (_SRC / "scbi" / "api.py").is_file():
    sys.path.insert(0, str(_SRC))
else:
    sys.path.append(os.path.expanduser("~/.local/lib/scbi"))

from scbi.api import Error, Session

__all__ = ["Error", "Session", "parser", "session"]


def parser(description: str) -> argparse.ArgumentParser:
    """A parser with the set-up options of the demos."""
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--plugins", help="the plug-ins directory (default: $SCBI_PLUGINS, else ~/.config/scbi)")
    p.add_argument("-e", "--env", help="the environment file name")
    p.add_argument("--plan", help="the build plan")
    p.add_argument("-t", "--target", help="the target")
    p.add_argument("--build-dir", help="the build directory")
    return p


def session(args: argparse.Namespace, modules: list[str] | None = None) -> Session:
    """The session of the options ``args``; ``modules``: module references
    setting their variant/version in the plan. Exits on error."""
    try:
        return Session(plugins=args.plugins, env=args.env, plan=args.plan, target=args.target,
                       build_dir=args.build_dir, modules=modules or ())
    except Error as e:
        sys.exit(f"error: {e}")
