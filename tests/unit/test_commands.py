"""The inline documentation of the sub-commands (scbi, scbi --help and
scbi <command> --help)."""

import importlib

import pytest

from scbi.tools import COMMANDS, TOOLS


def test_all_commands_described():
    assert set(COMMANDS) == set(TOOLS)


@pytest.mark.parametrize("name", COMMANDS)
def test_summary(name):
    assert COMMANDS[name]
    assert len(f"   {name:<15} {COMMANDS[name]}") <= 80


@pytest.mark.parametrize("name", TOOLS)
def test_usage(name):
    usage = importlib.import_module(TOOLS[name]).USAGE.format(version="1.0", argv0="scbi")
    lines = usage.splitlines()
    assert lines[1] == f"SCBI-{name.upper()} 1.0"
    assert lines[3].startswith(f"scbi {name} ")
    #  the description comes before the options
    head, options = usage.split("\nOptions:\n")
    assert len(head.splitlines()) > 6
    assert "--help" in options and "\nExamples:\n" in options
    assert max(len(line) for line in lines) <= 80
