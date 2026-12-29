import pytest

from scbi.modref import (
    FORCE_PREFIX,
    KEEP_PREFIX,
    PURGE_PREFIX,
    ModuleRef,
    all_variants,
    cli_prefix,
    has_variant,
    is_host_prefixed,
    obsolete_keyword,
    parse_module_ref,
    split_prefixes,
    strip_host,
)


@pytest.mark.parametrize(
    "ref, expected",
    [
        ("lcms2", ModuleRef("lcms2", "default", "NONE", "NONE")),
        ("lcms2/fast", ModuleRef("lcms2", "fast", "NONE", "NONE")),
        ("gimp=lcms2/slow", ModuleRef("gimp=lcms2", "slow", "NONE", "NONE")),
        ("lcms2:v2.0", ModuleRef("lcms2", "default", "BRANCH", "v2.0")),
        ("lcms2/fast:v2.0", ModuleRef("lcms2", "fast", "BRANCH", "v2.0")),
        ("lcms2/@:v2.0", ModuleRef("lcms2", "@", "BRANCH", "v2.0")),
        ("lcms2:#v1.0", ModuleRef("lcms2", "default", "VERSION", "v1.0")),
        ("lcms2:dev", ModuleRef("lcms2", "default", "DEV", "dev")),
        ("lcms2:skip", ModuleRef("lcms2", "default", "BRANCH", "skip")),
        ("mod/mpi.openmp", ModuleRef("mod", "mpi.openmp", "NONE", "NONE")),
        ("host@gpr", ModuleRef("gpr", "default", "NONE", "NONE", True)),
        ("host@gpr/v:#1.0", ModuleRef("gpr", "v", "VERSION", "1.0", True)),
    ],
)
def test_parse_module_ref(ref, expected):
    assert parse_module_ref(ref) == expected


def test_variants():
    assert all_variants("default") == []
    assert all_variants("mpi") == ["mpi"]
    assert all_variants("mpi.openmp") == ["mpi", "openmp"]
    assert parse_module_ref("m/a.b").variants == ["a", "b"]
    assert has_variant("a.b", "b")
    assert not has_variant("a.b", "c")
    assert not has_variant("default", "default")


def test_to_bash_array_drops_empty_fields():
    assert parse_module_ref("a:").to_bash_array() == ["a", "default", "BRANCH"]


def test_host_prefix():
    assert is_host_prefixed("host@gpr/v") and not is_host_prefixed("gpr")
    assert strip_host("host@gpr/v:1") == "gpr/v:1" and strip_host("gpr") == "gpr"
    #  host@ is not part of the module name
    assert parse_module_ref("host@gpr").to_bash_array() == ["gpr", "default", "NONE", "NONE"]


def test_cli_prefixes():
    assert split_prefixes("purge@gpr/v:1") == ("gpr/v:1", {PURGE_PREFIX})
    assert split_prefixes("gpr") == ("gpr", frozenset())
    assert split_prefixes("host@gpr") == ("host@gpr", frozenset())
    assert split_prefixes("force@gpr") == ("gpr", {FORCE_PREFIX})
    assert split_prefixes("force@purge@gpr:1") == ("gpr:1", {PURGE_PREFIX, FORCE_PREFIX})
    assert split_prefixes("purge@force@gpr") == ("gpr", {PURGE_PREFIX, FORCE_PREFIX})
    assert cli_prefix("host@force@gpr") == FORCE_PREFIX
    assert cli_prefix("purge@gpr") == PURGE_PREFIX
    assert split_prefixes("keep@gpr/v") == ("gpr/v", {KEEP_PREFIX})
    assert cli_prefix("keep@gpr") == KEEP_PREFIX
    assert cli_prefix("gpr") is None


@pytest.mark.parametrize("ref, message", [
    ("gpr:keep", "gpr:keep: use keep@gpr (on the command line only)"),
    ("app=gpr/v:keep", "app=gpr/v:keep: use keep@gpr/v (on the command line only)"),
    ("gpr/v:force", "gpr/v:force: use gpr/v:unskip"),
    ("gpr", None), ("gpr:#keep", None), ("gpr:keep-v1", None), ("keep:v1", None), ("gpr:unskip", None),
])
def test_obsolete_keyword(ref, message):
    assert obsolete_keyword(ref) == message
