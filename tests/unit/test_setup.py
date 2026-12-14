"""Start-up settings (scbi/setup.py)."""

from pathlib import Path

from scbi import ostable, setup

PLUGINS = Path(__file__).resolve().parents[2] / "scripts.d"


def table_of(text):
    table = ostable.OsTable()
    table.merge(ostable.load_data(text))
    return table


def test_test_os_packages():
    table = table_of("packages:\n  os@-a:\n    dpkg: pa\n    test: ta\n")
    env = {"SCBI_TESTSUITE": "yes", "SCBI_TEST_PKGS": "rsync=1 gcc=12.2", "SCBI_OS_FAMILY": "test"}
    assert setup.os_family(table, "test", lambda v: env.get(v, "")) == "test"
    assert setup.os_packages(table, "test", lambda v: env.get(v, "")) == (
        {"rsync": "1", "gcc": "12.2"}, {"os@-a": "ta"})
    #  outside of the testsuite: an unknown distribution
    assert setup.os_family(table, "test", lambda v: "") == ""
    assert setup.os_packages(table, "test", lambda v: "") == ({}, {})


def test_load_os_table_layers(tmp_path):
    plugins, bdir, cwd = (tmp_path / d for d in ("plugins", "bdir", "cwd"))
    for d in (plugins, bdir, cwd):
        d.mkdir()
    (plugins / ".os-packages.yaml").write_text(
        "distributions:\n  xyz:\n    family: dpkg\n    id: [xyz]\n"
        "packages:\n  os@-a:\n    dpkg: pa pb\n  os@-b:\n    xyz: pc\n")
    (plugins / ".os-packages-extra.yaml").write_text("packages:\n  os@-a:\n    xyz: other\n")
    (bdir / ".scbi-os-packages.yaml").write_text("packages:\n  os@-c:\n    dpkg: pd\n")
    (cwd / ".scbi-os-packages-prj.yaml").write_text("packages:\n  os@-b:\n    xyz: ''\n")
    table, issues = setup.load_os_table(str(plugins), str(bdir), str(cwd))
    assert issues == []
    env = {"SCBI_OS_FAMILY": "dpkg"}
    assert setup.os_packages(table, "xyz", lambda v: env.get(v, ""))[1] == {
        "os@-a": "other", "os@-b": "", "os@-c": "pd"}


def test_every_distribution_resolves_every_alias():
    table, issues = ostable.load([PLUGINS / ostable.FILE])
    assert [i for i in issues if i.error] == []
    assert table.distributions and table.packages
    for name in table.distributions:
        aliases = table.aliases(name)
        assert set(aliases) == set(table.packages), name
