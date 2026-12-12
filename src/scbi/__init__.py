"""SCBI - Source Code Build Infrastructure, Python driver."""

import sys

__version__ = "0.0.0"

if sys.platform == "win32":
    #  the programs run from the PATH, the scripts by their interpreter
    from scbi.winexec import install as _install

    _install()
