"""Ctrl-C: one message and the exit status 130, no traceback; nothing in a
worker of a parallel build (the main process says it)."""

import signal

from scbi import cli


def _interrupt(self, argv):
    raise KeyboardInterrupt


def test_interrupted(monkeypatch, capsys):
    monkeypatch.setattr(cli.Driver, "main", _interrupt)
    monkeypatch.delenv("SCBI_PARALLEL_WORKER", raising=False)
    handler = signal.getsignal(signal.SIGINT)
    assert cli.main(["foo"]) == 130
    out = capsys.readouterr().out
    assert out.startswith("\n")
    assert out.rstrip("\n").endswith(" : build has been interrupted")
    #  the handler of SIGINT given back
    assert signal.getsignal(signal.SIGINT) is handler


def test_interrupted_worker(monkeypatch, capsys):
    monkeypatch.setattr(cli.Driver, "main", _interrupt)
    monkeypatch.setenv("SCBI_PARALLEL_WORKER", "yes")
    assert cli.main(["foo"]) == 130
    assert capsys.readouterr().out == ""
