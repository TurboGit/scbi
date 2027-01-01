# Changelog

## 0.7.0

- Plug-ins: the new hook `targets` (the targets a module can be built
  for, `'*mingw*'`) is completed, described on hover and checked as you
  type, with an `scbi` which has it.

## 0.6.0

- Plug-ins: the function `build-info` and the built-in `source-refs` are
  highlighted.
- Build plans: the version `unskip` is completed and highlighted, it
  replaces `force`; `keep` is removed (now the prefix `keep@` of the
  command line).

## 0.5.0

- Build plans: the `@replace <module> use <plug-in>` directive is
  completed and highlighted.

## 0.4.0

- Plug-ins: with the Red Hat YAML extension, a block scalar (`|-`) is
  closed again: the hooks after it were highlighted as part of it.
- Plug-ins: the command language follows the driver: the new built-ins
  (`move`, `make-dir`, `link-dir`, `sync-tree`, `edit-file`,
  `format-line`, `store-set-key`) and functions (`calc`, `format`,
  `timestamp`, `module-dir`, `function-output`) are highlighted, the
  environment action `mkdir` is now `make-dir`, and the removed actions
  (`target-env`, `no-target-env`, `system-compiler`) are no longer
  highlighted.

## 0.3.0

- Plug-ins: the command language is highlighted in the YAML values
  (grammar injected in `source.yaml`): variables, built-ins and functions,
  environment actions, operators, and in the bodies the comments, the
  commands, `if`/`else`/`for` with the conditions and `write FILE:`.

## 0.2.1

- Build plans: the directives and the variants are highlighted with the
  themes coloring `keyword` and not `keyword.control` (scopes
  `keyword.other.directive`, `entity.name.tag.variant`).

## 0.2.0

- Build plans (`.plan-<name>`, `.scbi-plan-<name>`): a language with its
  highlighting (directives and their keywords, groups and barriers,
  comments, the variant and the version of the module references) and
  its completion (directives, modules, plans, keywords, special variants
  and versions, variables).

## 0.1.0

First version.

- Plug-ins: diagnostics of `scbi lint` while typing, on open and on save;
  formatting with `scbi format` (*Format Document*, *Format on Save*);
  completion and help of the hooks with the YAML extension (`scbi schema`).
- Builds: the sections of the `.scbi` ini files as tasks (`scbi --ini=<section>`),
  the selected section on the status bar with a button to start it, the
  *SCBI Shell* terminal profile.
