"""Plug-in file formats (scbi.plugin.formats): the driver only uses the
format-independent model; a new format is a reader built on
scbi.plugin.construct and an entry in formats.FORMATS."""

import json
from pathlib import Path

import pytest

from scbi.plugin import construct, formats
from scbi.plugin.model import Commands, EnvOps, HookKey, PluginDef, Values
from scbi.plugin.registry import Registry
from scbi.plugin.resolve import get_hook, variant_hooks


def test_find_and_names(tmp_path):
    (tmp_path / "a").write_text("")           # a legacy Bash plug-in
    (tmp_path / "b.yaml").write_text("plugin: b\n")
    assert formats.find(tmp_path, "a") is None
    assert formats.find(tmp_path, "b") == tmp_path / "b.yaml"
    fmt = formats.format_of("b.yaml")
    assert fmt is not None and fmt.name == "yaml"
    assert formats.format_of("a") is None and formats.format_of(".yaml") is None
    assert formats.module_name("dir/c-x.yaml") == "c-x"
    with pytest.raises(formats.PluginFormatError):
        formats.load(tmp_path / "a")


def _json_load(path: Path) -> PluginDef:
    """A minimal reader of another syntax: {"hooks": {"<hook>[:<qualifier>]": ...}}."""
    data = json.loads(path.read_text(encoding="utf-8"))
    pdef = PluginDef(path.name[: -len(".json")])
    for name, body in data["hooks"].items():
        hook, _, qualifier = name.partition(":")
        try:
            construct.check_qualifier(hook, qualifier)
            if hook in ("config", "build"):
                obj = construct.commands(body)
            elif hook == "env":
                obj = EnvOps(tuple(construct.env_action(a) for a in body))
            elif isinstance(body, dict):
                obj = construct.record(hook, body)
            else:
                obj = Values(tuple(construct.value(v) for v in body))
        except construct.DefinitionError as e:
            raise formats.PluginFormatError(f"{path}: {name}: {e}") from None
        pdef.hooks[HookKey(hook, qualifier)] = obj
    return pdef


def test_another_format(tmp_path, monkeypatch):
    monkeypatch.setattr(formats, "FORMATS", formats.FORMATS + (formats.Format("json", ".json", _json_load),))
    (tmp_path / "j.json").write_text(json.dumps({"hooks": {
        "vcs": {"proxy": "none", "options": "none", "protocol": "git", "url": "/r/j.git"},
        "depends:common": ["lib1"], "depends:fast": ["lib2"],
        "env": ["add-to-var PATH $PREFIX/bin"],
        "build": "make -j$SCBI_JOBS\nif cross:\n    make cross",
    }}))
    reg = Registry(tmp_path)
    assert reg.plugin_file("j") == tmp_path / "j.json"
    assert reg.load_module("j")
    assert reg.functions["j-vcs"] == Values(("none", "none", "git", "/r/j.git"))
    assert isinstance(reg.functions["j-build"], Commands) and reg.functions["j-build"].ast
    assert get_hook(reg, "j", "default", "build") == "j-build"
    assert variant_hooks(reg, "j", "depends", "fast") == ["j-common-depends", "j-fast-depends"]
    (tmp_path / "k.json").write_text(json.dumps({"hooks": {"build:common": "make"}}))
    with pytest.raises(formats.PluginFormatError, match="'common' is only allowed"):
        Registry(tmp_path).load_module("k")


def test_inherit_functions(tmp_path):
    """Functions are not hooks: only the ones an inheritance names
    (functions:) are inherited, the functions and custom hooks it names
    are checked; an inherited hook sees the functions of its plug-in."""
    from scbi.plugin import yamlfmt
    from scbi.plugin.registry import PluginError

    (tmp_path / "a.yaml").write_text(
        "plugin: a\nfunctions:\n  f: {run: echo f}\n  g: {run: echo g}\n  a-x: {run: echo x}\n"
        "config: f\n")
    (tmp_path / "b.yaml").write_text("plugin: b\ninherit:\n  - from: a\n    functions: [f]\n")
    (tmp_path / "c.yaml").write_text("plugin: c\ninherit:\n  - from: b\n    functions: [f]\n")
    (tmp_path / "d.yaml").write_text("plugin: d\ninherit: [a]\n")
    reg = Registry(tmp_path)
    for m in "abcd":
        assert reg.load_module(m)
    #  a function is never a hook, even named <plugin>-<name>
    assert "a-x" not in reg.functions and "f" not in reg.functions
    assert sorted(reg.plugin_functions("a")) == ["a-x", "f", "g"]
    assert sorted(reg.plugin_functions("b")) == ["f"]
    assert sorted(reg.plugin_functions("c")) == ["f"]
    assert sorted(reg.plugin_functions("d")) == []
    #  the config hook of d comes from a: it sees the functions of a
    assert reg.origin["d-config"] == "a"
    assert sorted(reg.plugin_functions("d", ("a",))) == ["a-x", "f", "g"]
    for text, message in (("functions: [nosuch]", "e: inherit from a: no function nosuch"),
                          ("custom-hooks: [f]", "e: inherit from a: custom hook f is a function, use functions:"),
                          ("custom-hooks: [x]", "e: inherit from a: custom hook x is not a hook")):
        (tmp_path / "e.yaml").write_text(f"plugin: e\ninherit:\n  - from: a\n    {text}\n")
        with pytest.raises(PluginError, match=message):
            Registry(tmp_path).load_module("e")
    #  the format: functions after custom-hooks
    text = "plugin: b\n\ninherit:\n  - from: a\n    custom-hooks:\n      - install\n    functions:\n      - f\n"
    (tmp_path / "b.yaml").write_text(text)
    pdef = yamlfmt.load(tmp_path / "b.yaml")
    assert pdef.inherits[0].functions == ("f",)
    assert yamlfmt.dump(pdef) == text
