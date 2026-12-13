"""Common to the unit tests and the regression drivers."""

import pathlib
import sys

if sys.platform == "win32":
    #  the subprocesses of the tests too run the programs of PATH (not
    #  bash.exe of System32, the WSL launcher), the scripts by their
    #  interpreter (scbi.winexec.install)
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
    import scbi  # noqa: F401

    #  Windows Python: the texts the tests write (scripts run by the MSYS2
    #  sh, files compared with the outputs) keep their \n line ends, and
    #  are UTF-8, as on Linux
    def _write_text(self, data, encoding=None, errors=None, newline=None):
        with self.open("w", encoding=encoding or "utf-8", errors=errors, newline=newline or "\n") as f:
            return f.write(data)

    _read_text = pathlib.Path.read_text

    def _read_text_utf8(self, encoding=None, errors=None):
        return _read_text(self, encoding=encoding or "utf-8", errors=errors)

    pathlib.Path.write_text = _write_text  # type: ignore[method-assign]
    pathlib.Path.read_text = _read_text_utf8  # type: ignore[method-assign]
