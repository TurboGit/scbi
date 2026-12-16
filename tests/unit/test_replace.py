"""Module replacement (scbi.plugin.replace) and its use by the registry."""

from pathlib import Path

import pytest

from scbi.plugin.registry import Registry
from scbi.plugin.replace import ReplaceError, build_map, declared


def plugins(tmp_path: Path, **files: str) -> Path:
    for name, text in files.items():
        (tmp_path / f"{name.replace('_', '-')}.yaml").write_text(text)
    return tmp_path


def test_declared(tmp_path):
    d = plugins(tmp_path, e_lib="plugin: e-lib\nreplaces: s-lib\n",
                e_two="replaces: [s-a, s-b]\n", s_lib="plugin: s-lib\n# replaces: x\n",
                bad="replaces: [x\n")
    assert declared(d) == {"s-lib": ["e-lib"], "s-a": ["e-two"], "s-b": ["e-two"]}


def test_precedence(tmp_path):
    d = plugins(tmp_path, e_lib="replaces: s-lib\n", e_tool="plugin: e-tool\n", e_x="plugin: e-x\n",
                p_lib="plugin: p-lib\n")
    #  the replaces of the plug-ins, then the wildcard
    assert build_map({"s-*": "e-*"}, d) == {"s-lib": "e-lib", "s-tool": "e-tool", "s-x": "e-x"}
    #  @replace first; a module replaced by itself is not replaced
    assert build_map({"s-lib": "p-lib", "s-x": "s-x", "s-*": "e-*"}, d) == {"s-lib": "p-lib", "s-tool": "e-tool"}
    assert build_map({"s-lib": "s-lib"}, d) == {}


def test_chains_and_errors(tmp_path):
    d = plugins(tmp_path, e_lib="replaces: s-lib\n", f_lib="replaces: e-lib\n")
    assert build_map({}, d) == {"s-lib": "f-lib", "e-lib": "f-lib"}
    with pytest.raises(ReplaceError, match="replacement cycle: f-lib -> s-lib -> e-lib -> f-lib"):
        build_map({"f-lib": "s-lib"}, d)
    plugins(tmp_path, g_lib="replaces: e-lib\n")
    with pytest.raises(ReplaceError, match=r"e-lib is replaced by several plug-ins \(f-lib, g-lib\)"):
        build_map({}, d)
    assert build_map({"e-lib": "g-lib"}, d) == {"s-lib": "g-lib", "e-lib": "g-lib"}


def test_registry(tmp_path):
    d = plugins(tmp_path, e_lib="replaces: s-lib\n")
    reg = Registry(d, module_replace={"s-tool": "e-tool"})
    assert reg.replacement("s-lib") == "e-lib"
    assert reg.replacement("other") == "other"
    assert reg.replaced_from("e-lib") == ["s-lib"]
    assert reg.replace_ref("s-lib/mpi:1.2") == "e-lib/mpi:1.2"
    assert reg.replace_ref("host@s-tool:#3") == "host@e-tool:#3"
    assert reg.replace_ref("os@-s-lib") == "os@-s-lib"
    #  not in the hooks of the replacement itself
    assert reg.replace_ref("s-lib", "e-lib") == "s-lib"


def test_registry_disabled(tmp_path):
    reg = Registry(plugins(tmp_path, e_lib="replaces: s-lib\n"))
    reg.build_replacements()
    reg.disable_replacements()
    assert reg.replacements == {}
    assert reg.replacement("s-lib") == "s-lib"
    assert reg.replaced_from("e-lib") == []
    assert reg.replace_ref("s-lib/mpi") == "s-lib/mpi"
