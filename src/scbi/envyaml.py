"""Environment files of the driver: ``.env.yaml`` / ``.env-<name>.yaml``.

An environment file is a YAML file read once when the driver starts. It is
searched, in order, as (``<ename>``: ``env`` or ``env-<name>`` for
``--env=<name>``):

    $PWD/.scbi-<ename>.yaml
    $PWD/../.scbi-<ename>.yaml
    $HOME/.scbi-<ename>.yaml
    $SCBI_PLUGINS/.<ename>.yaml

All its keys are optional::

    inherit: [shared]            # other environment files, read first
    vars:                        # settings, in order
      SCBI_PLAN: ${SCBI_PLAN:-default}
    passthrough: [CC]            # user variables given to the hooks
    binary-stores:               # the binary stores (scbi.binstore)
      - file://$HOME/.cache/scbi/binaries
      - {url: https://ci.example.org/scbi, mode: ro}
      - {url: ssh://server/scbi, async: yes}
    binary-store-transports:     # the transports of the stores, by scheme
      s3: {get: {params: [URL, PATH, DEST], run: ...}, put: ...}
      https: {options: --cacert $SCBI_ENV_DIR/ca.pem}
    functions:                   # hooks and helpers, command language
      define-var: {params: [ACTION, NAME, VALUE], run: apply-var $ACTION $NAME $VALUE}
      rewrite-vcs: {params: [PROXY, OPTIONS, PROTOCOL, URL, DIR], run: ...}
      rewrite-archive: {params: [PROXY, OPTIONS, PROTOCOL, URL, FILE, DIR], run: ...}
      proxy: {params: [NAME], run: export http_proxy=...}
      module-final-step: {run: ...}

- ``inherit``: environment files of the same directory (``shared`` is
  ``.env-shared.yaml`` or ``.scbi-env-shared.yaml``), read first: their
  settings, passthrough variables and functions come before the ones of
  the file, which overrides them.
- ``vars``: the settings, expanded in order as values (``$VAR``,
  ``${VAR:-default}``, ``$(output ...)``...) with the driver variables and
  the previous settings; they become exported driver variables.
- ``binary-store-transports``: by URL scheme, the operations ``get``,
  ``put``, ``list``, ``delete`` of the binary stores (functions in the
  command language, as the ``binary-store-*`` ones below) and, for a
  built-in scheme, ``options`` (extra arguments of its command). For a
  built-in scheme (file, http, https, ssh, sftp) all are optional and
  replace the built-in operations; for another one get and put are
  required. ``inherit`` merges them by scheme.
- ``functions``: in the command language (scbi.hooks.cmdlang). The ones
  named as the hooks below are called by the driver through adapters
  (:meth:`EnvFile.hook` keeps the interface of the call sites):

  - ``define-var ACTION NAME VALUE``: each environment action of the
    plug-ins; ``apply-var ACTION NAME VALUE`` does the default action (not
    calling it skips the action);
  - ``rewrite-vcs`` / ``rewrite-archive``: the fields of a vcs / archive
    hook as parameters, the output (one field per line) gives the fields
    to use (no output: unchanged);
  - ``proxy NAME``: run with the environment of the VCS or download
    command; the variables it exports are set in it;
  - ``module-final-step``: after each module, with the variables PREFIX
    TARGET VARIANT MODULE FORMODULE MODREF DEPENDS_KIND IS_META
    IS_AGGREGATED IS_UP_TO_DATE and the functions ``env-actions [hook]
    [modref]``, ``module-ref <modref>``, ``module-name <modref>``,
    ``target-dir <module> <variant> [sub]`` (scbi.steps.final).

  - ``binary-store-get URL PATH DEST``, ``binary-store-put URL FILE PATH``,
    ``binary-store-list URL DIR``, ``binary-store-delete URL PATH``: the
    transport of the binary stores of a scheme which is neither built in
    nor in ``binary-store-transports``; ``binary-key MODULE VARIANT TARGET``: a value added to the
    binary keys; ``binary-store-sign FILE SIG`` and ``binary-store-verify
    FILE SIG``: the signature of the metadata of the entries
    (scbi.binstore).

``SCBI_ENV_DIR`` is the directory of the file.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from scbi.envfile import env_file_name, find_env_file

if TYPE_CHECKING:
    from scbi.plugin.model import Function

KEYS = ("inherit", "vars", "passthrough", "binary-stores", "binary-store-transports", "functions")
#  the operations of a transport of the binary stores
TRANSPORT_OPS = ("get", "put", "list", "delete")
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*$")
#  function name -> name of the hook of the driver
HOOKS = {"define-var": "define_var", "rewrite-vcs": "rewrite_vcs", "rewrite-archive": "rewrite_archive",
         "proxy": "proxy", "module-final-step": "module_final_step",
         "binary-store-get": "binary_store_get", "binary-store-put": "binary_store_put",
         "binary-store-list": "binary_store_list", "binary-key": "binary_key",
         "binary-store-delete": "binary_store_delete", "binary-store-sign": "binary_store_sign",
         "binary-store-verify": "binary_store_verify"}
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class EnvFileError(Exception):
    """An environment file which cannot be used (message for the user)."""


@dataclass
class EnvFile:
    path: Path | None = None
    settings: dict[str, str] = field(default_factory=dict)
    passthrough: tuple[str, ...] = ()
    #  the binary stores: (url, mode, async: yes, no or "" for the default)
    binary_stores: list[tuple[str, str, str]] | None = None
    #  scheme -> {operation: Function, "options": str}
    transports: dict[str, dict[str, object]] = field(default_factory=dict)
    #  name -> (params, Function)
    functions: dict[str, Function] = field(default_factory=dict)
    hooks: dict[str, Callable] = field(default_factory=dict)
    #  scheme -> {operation: callable, "options": str}
    transport_ops: dict[str, dict[str, object]] = field(default_factory=dict)
    #  the driver, given by bind() (contexts of the hooks)
    driver: Any = None

    def hook(self, name: str) -> Callable | None:
        return self.hooks.get(name)

    def transport(self, scheme: str) -> dict[str, object] | None:
        """The transport of the binary stores of ``scheme``: the callables
        of its operations (get, put, list, delete) and its ``options``."""
        return self.transport_ops.get(scheme)

    def bind(self, driver) -> None:
        """The driver running the hooks (after the settings are set)."""
        self.driver = driver


# ----------------------------------------------------------------- search


def find(name: str, cwd: Path, home: Path, plugins_dir: Path, suffix: str = ".yaml") -> Path | None:
    ename = env_file_name(name)
    for candidate in (
        cwd / f".scbi-{ename}{suffix}",
        cwd / ".." / f".scbi-{ename}{suffix}",
        home / f".scbi-{ename}{suffix}",
        plugins_dir / f".{ename}{suffix}",
    ):
        if candidate.is_file():
            return candidate
    return None


def load(name: str, cwd: Path, home: Path, plugins_dir: Path, variables: dict[str, str]) -> EnvFile:
    """Find and read the environment file ``name`` ("" for the default one).

    A missing default environment is not an error; a missing named one is.
    A Python or Bash environment file without a YAML version is an error.
    """
    path = find(name, cwd, home, plugins_dir)
    if path is None:
        python = find(name, cwd, home, plugins_dir, ".py")
        if python is not None:
            raise EnvFileError(f"build environment {python} is a Python file, environment files are YAML "
                               f"files now: write {python.with_suffix('.yaml').name}")
        bash = find_env_file(name, cwd, home, plugins_dir)
        if bash is not None:
            raise EnvFileError(f"build environment {bash} is a Bash file, convert it with: "
                               f"python3 -m scbi.envconvert {bash}")
        if name:
            raise EnvFileError(f"build environment .{env_file_name(name)} not found")
        return EnvFile()
    env = read(path, variables)
    _make_hooks(env)
    return env


# ------------------------------------------------------------------- read


def _yaml(path: Path) -> dict:
    from scbi.plugin.yamlfmt import _Loader

    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader) or {}
    except (OSError, yaml.YAMLError) as e:
        raise EnvFileError(f"{path}: {e}") from None
    if not isinstance(data, dict):
        raise EnvFileError(f"{path}: a mapping is expected")
    unknown = [k for k in data if k not in KEYS]
    if unknown:
        raise EnvFileError(f"{path}: unknown key {unknown[0]!r} (keys: {', '.join(KEYS)})")
    return data


def _inherited(path: Path, name: str) -> Path:
    for candidate in (path.parent / f".env-{name}.yaml", path.parent / f".scbi-env-{name}.yaml"):
        if candidate.is_file():
            return candidate
    raise EnvFileError(f"{path}: inherited environment {name!r} not found (.env-{name}.yaml)")


def read(path: Path, variables: dict[str, str], _stack: tuple[Path, ...] = ()) -> EnvFile:
    """The environment file ``path`` with the ones it inherits; the
    settings expanded with ``variables`` (the driver variables)."""
    from scbi.plugin import construct
    from scbi.plugin.construct import DefinitionError

    if path.resolve() in _stack:
        raise EnvFileError(f"{path}: inheritance cycle: {' -> '.join(p.name for p in (*_stack, path))}")
    data = _yaml(path)
    env = EnvFile(path)
    inherit = data.get("inherit") or []
    if isinstance(inherit, str):
        inherit = [inherit]
    for name in inherit:
        base = read(_inherited(path, str(name)), {**variables, **env.settings}, (*_stack, path.resolve()))
        env.settings.update(base.settings)
        env.passthrough += tuple(p for p in base.passthrough if p not in env.passthrough)
        env.functions.update(base.functions)
        if base.binary_stores is not None:
            env.binary_stores = base.binary_stores
        env.transports.update(base.transports)

    values = {**variables, **env.settings, "SCBI_ENV_DIR": str(path.parent)}
    for name, value in (data.get("vars") or {}).items():
        name = str(name)
        if not _NAME.match(name):
            raise EnvFileError(f"{path}: vars: {name!r} is not a variable name")
        value = _expand(path, "" if value is None else str(value), values)
        env.settings[name] = values[name] = value

    passthrough = data.get("passthrough") or []
    if not isinstance(passthrough, list) or not all(isinstance(p, str) for p in passthrough):
        raise EnvFileError(f"{path}: passthrough must be a list of variable names")
    env.passthrough += tuple(p for p in passthrough if p not in env.passthrough)

    if "binary-stores" in data:
        env.binary_stores = _binary_stores(path, data["binary-stores"], values)
    if "binary-store-transports" in data:
        env.transports.update(_transports(path, data["binary-store-transports"], values))

    for name, f in (data.get("functions") or {}).items():
        f = {"run": f} if isinstance(f, str) else f
        if not isinstance(f, dict) or not isinstance(f.get("run", ""), str):
            raise EnvFileError(f"{path}: functions: {name}: a mapping with params and run is expected")
        try:
            env.functions[str(name)] = construct.function([str(p) for p in f.get("params") or []],
                                                          f.get("run") or "")
        except DefinitionError as e:
            raise EnvFileError(f"{path}: functions: {name}: {e}") from None
    return env


def _binary_stores(path: Path, items, values: dict[str, str]) -> list[tuple[str, str, str]]:
    """binary-stores: a list of URLs or of {url, mode, async} (mode rw or
    ro; async yes or no, the default of the scheme when not given), the
    URLs expanded as the settings."""
    if items is None:
        return []
    if not isinstance(items, list):
        raise EnvFileError(f"{path}: binary-stores must be a list of URLs or of {{url, mode, async}}")
    out = []
    for item in items:
        asynchronous = ""
        if isinstance(item, str):
            url, mode = item, "rw"
        elif isinstance(item, dict) and isinstance(item.get("url"), str) and \
                set(item) <= {"url", "mode", "async"}:
            url, mode = item["url"], str(item.get("mode", "rw"))
            if "async" in item:
                value = item["async"]
                asynchronous = {True: "yes", False: "no"}.get(value, str(value)) \
                    if isinstance(value, bool) else str(value)
                if asynchronous not in ("yes", "no"):
                    raise EnvFileError(f"{path}: binary-stores: {url}: async {value!r} is not yes or no")
        else:
            raise EnvFileError(f"{path}: binary-stores: {item!r}: a URL or {{url, mode, async}} is expected")
        if mode not in ("rw", "ro"):
            raise EnvFileError(f"{path}: binary-stores: {url}: mode {mode!r} is not rw or ro")
        out.append((_expand(path, url, values), mode, asynchronous))
    return out


def _transports(path: Path, items, values: dict[str, str]) -> dict[str, dict[str, object]]:
    """binary-store-transports: scheme -> {get, put, list, delete: a
    function; options: a string, expanded as the settings}."""
    from scbi.binstore.stores import BUILTIN_SCHEMES
    from scbi.plugin import construct
    from scbi.plugin.construct import DefinitionError

    where = f"{path}: binary-store-transports"
    if items is None:
        return {}
    if not isinstance(items, dict):
        raise EnvFileError(f"{where} must be a mapping of URL schemes")
    out: dict[str, dict[str, object]] = {}
    for scheme, ops in items.items():
        scheme = str(scheme)
        if not _SCHEME.match(scheme):
            raise EnvFileError(f"{where}: {scheme!r} is not a URL scheme")
        if not isinstance(ops, dict):
            raise EnvFileError(f"{where}: {scheme}: a mapping of operations is expected")
        builtin = scheme in BUILTIN_SCHEMES
        allowed = (*TRANSPORT_OPS, "options") if builtin and scheme != "file" else TRANSPORT_OPS
        unknown = [str(k) for k in ops if k not in allowed]
        if unknown:
            raise EnvFileError(f"{where}: {scheme}: unknown {', '.join(unknown)} "
                               f"(expected: {', '.join(allowed)})")
        missing = [] if builtin else [op for op in ("get", "put") if op not in ops]
        if missing:
            raise EnvFileError(f"{where}: {scheme}: {' and '.join(missing)} expected")
        entry: dict[str, object] = {}
        for op, f in ops.items():
            if op == "options":
                entry["options"] = _expand(path, "" if f is None else str(f), values)
                continue
            f = {"run": f} if isinstance(f, str) else f
            if not isinstance(f, dict) or not isinstance(f.get("run", ""), str) or not set(f) <= {"params", "run"}:
                raise EnvFileError(f"{where}: {scheme}: {op}: a mapping with params and run is expected")
            try:
                entry[op] = construct.function([str(p) for p in f.get("params") or []], f.get("run") or "")
            except DefinitionError as e:
                raise EnvFileError(f"{where}: {scheme}: {op}: {e}") from None
        out[scheme] = entry
    return out


def _expand(path: Path, value: str, values: dict[str, str]) -> str:
    """A setting expanded as a value with ``values``."""
    from scbi.bashenv import ShellVars
    from scbi.env import Environment
    from scbi.hooks.context import HookContext
    from scbi.hooks.expand import ExpandError, expand

    ctx = HookContext(module="", variant="default", hook="env", env=Environment(ShellVars(dict(values), set())),
                      cwd=Path.cwd())
    try:
        return expand(value, ctx)
    except (ExpandError, Exception) as e:  # noqa: BLE001 - reported to the user
        raise EnvFileError(f"{path}: vars: {value}: {e}") from None


# ------------------------------------------------------------------ hooks


def _runner(env: EnvFile, where: str, **kw):
    """A runner of the functions of ``env`` with the context of the
    driver."""
    from scbi.env import Environment
    from scbi.hooks.cmdlang import Runner
    from scbi.hooks.context import HookContext

    d = env.driver
    ctx = HookContext(module="", variant="default", hook="env", env=Environment(d.sv), plan=d.plan,
                      host=d.get("SCBI_HOST"), target=d.get("SCBI_TARGET"), cwd=Path.cwd(),
                      modules_list=[], scbi_bdir=d.get("SCBI_BDIR"))
    for k, v in kw.pop("ctx", {}).items():
        setattr(ctx, k, v)
    functions = {n: (f.params, f.ast) for n, f in env.functions.items()}
    assert env.path is not None
    return Runner(ctx, f"{env.path.name}: {where}", functions=functions, **kw)


def _call(env: EnvFile, name: str, args: list[str], out, err=None, environ: dict | None = None,
          variables: dict | None = None, function=None, **kw) -> tuple[int, dict]:
    """Run the function ``name`` of the environment file (or ``function``,
    ``name`` naming it in the messages); returns its status and its
    environment (exports)."""
    from scbi.hooks.cmdlang import State

    f = function if function is not None else env.functions[name]
    runner = _runner(env, name, **kw)
    state = State(dict(variables or {}), dict(environ if environ is not None else env.driver.sv.environ()),
                  os.getcwd(), out, err or (lambda t: sys.stderr.write(t)))
    for p, v in zip(f.params, args + [""] * len(f.params)):
        state.vars[p] = v
    status = runner.run(f.ast, state)
    return status, state.env


def _make_hooks(env: EnvFile) -> None:
    if "define-var" in env.functions:
        def define_var(uenv, action, name, value):
            _call(env, "define-var", [action, name, value], out=lambda t: None,
                  apply_var=lambda a, n, v: uenv.apply(a, n, v))
        env.hooks["define_var"] = define_var

    for fname in ("rewrite-vcs", "rewrite-archive"):
        if fname in env.functions:
            def rewrite(record, fname=fname):
                chunks: list[str] = []
                _call(env, fname, list(record), out=chunks.append)
                lines = "".join(chunks).split("\n")
                if lines and lines[-1] == "":
                    lines.pop()
                return lines or list(record)
            env.hooks[HOOKS[fname]] = rewrite

    if "proxy" in env.functions:
        def proxy(name, environ):
            _, new = _call(env, "proxy", [name], out=lambda t: sys.stdout.write(t), environ=environ)
            for k in [k for k in environ if k not in new]:
                del environ[k]
            environ.update(new)
        env.hooks["proxy"] = proxy

    #  the transports of the binary stores (scbi.binstore.stores): status 0
    #  done/found, 1 not found, other an error; binary-store-list prints
    #  the names, binary-key the value added to the keys
    for fname in ("binary-store-get", "binary-store-put", "binary-store-delete", "binary-store-sign",
                  "binary-store-verify"):
        if fname in env.functions:
            def transport(*args, fname=fname):
                status, _ = _call(env, fname, [str(a) for a in args], out=lambda t: None)
                return status
            env.hooks[HOOKS[fname]] = transport
    for fname in ("binary-store-list", "binary-key"):
        if fname in env.functions:
            def output(*args, fname=fname):
                chunks: list[str] = []
                status, _ = _call(env, fname, [str(a) for a in args], out=chunks.append)
                return status, "".join(chunks)
            env.hooks[HOOKS[fname]] = output

    #  binary-store-transports: the same interface, by scheme
    for scheme, entry in env.transports.items():
        ops: dict[str, object] = {}
        for op, f in entry.items():
            if op == "options":
                ops[op] = f
            elif op == "list":
                def output(*args, f=f, where=f"{scheme}: {op}"):
                    chunks: list[str] = []
                    status, _ = _call(env, where, [str(a) for a in args], out=chunks.append, function=f)
                    return status, "".join(chunks)
                ops[op] = output
            else:
                def transport(*args, f=f, where=f"{scheme}: {op}"):
                    status, _ = _call(env, where, [str(a) for a in args], out=lambda t: None, function=f)
                    return status
                ops[op] = transport
        env.transport_ops[scheme] = ops

    if "module-final-step" in env.functions:
        def module_final_step(ctx):
            extra = {
                "env-actions": lambda a: [x for t in ctx.env_actions(*(a[:1] or ["env"]), *(a[1:2] or []))
                                          for x in t],
                "module-ref": lambda a: list(ctx.module_ref(*(a[:1] or [""]), *(a[1:2] or []))),
                "module-name": lambda a: ctx.module_name(a[0] if a else ""),
                "target-dir": lambda a: ctx.target_dir(*(a + ["", "", ""])[:3]),
            }
            variables = {"PREFIX": ctx.prefix, "TARGET": ctx.target, "VARIANT": ctx.variant,
                         "MODULE": ctx.module, "FORMODULE": ctx.formodule, "MODREF": ctx.modref,
                         "DEPENDS_KIND": ctx.depends_kind, "IS_META": ctx.is_meta,
                         "IS_AGGREGATED": ctx.is_aggregated, "IS_UP_TO_DATE": ctx.is_up_to_date}
            status, _ = _call(env, "module-final-step", [], out=lambda t: sys.stdout.write(t),
                              variables=variables, extra=extra,
                              ctx={"module": ctx.module, "variant": ctx.variant},
                              #  log LEVEL MESSAGE: a driver message for the module
                              log=lambda level, msg: env.driver.log.ilog_raw(ctx.module, "  " * level + msg))
            if status != 0:
                raise RuntimeError(f"module-final-step failed with status {status}")
        env.hooks["module_final_step"] = module_final_step
