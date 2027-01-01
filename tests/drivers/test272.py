#  a module built by "make" nowhere: steps which only print
MOD = """
vcs: {proxy: none, options: none, protocol: none, url: none}
config: echo config
build: echo build
install: echo install
"""

MINGW = "--target=x86_64-w64-mingw32"


def test(t):
    # the targets hook: the targets a module can be built for

    def plugin(name, text):
        t.sh(f"cat > scripts.d/{name}.yaml <<'EOF'\n{text}\nEOF")

    plugin('win', "targets: '*mingw*'" + MOD)
    plugin('any', MOD)
    plugin('usewin', "depends: [any, win]" + MOD)
    plugin('guarded', "depends: [any, {'if target =~ mingw': win}]" + MOD)
    plugin('metawin', "modules: [any, win]")

    # native: an error, nothing built
    t.nruns('./scbi win 2>&1')
    t.grep('win (FAILED) cannot be built for x86_64-linux-gnu (supported targets: [*]mingw[*])$')
    t.ngrep('Building')
    t.nruns('./scbi --dry-run win')
    # the other modules of the command line are not built
    t.nruns('./scbi any win 2>&1')
    t.ngrep('Building')
    # a supported target
    t.runs(f'./scbi --dry-run {MINGW} win')

    # a dependency, a module of a meta-module: before any build
    for opt in ('', '--parallel '):
        t.nruns(f'./scbi {opt}--deps usewin 2>&1')
        t.grep('win (FAILED) cannot be built for .*, needed by usewin$')
        t.ngrep('Building')
        t.nruns(f'./scbi {opt}--deps metawin 2>&1')
        t.grep('win (FAILED) cannot be built for .*, needed by metawin$')
        t.ngrep('Building')
    t.nruns('./scbi metawin 2>&1')
    t.grep('needed by metawin$')
    t.runs(f'./scbi --dry-run {MINGW} --deps usewin metawin')

    # not built: no error
    t.runs('./scbi --dry-run --deps guarded')
    t.ngrep('^win$')
    t.runs('./scbi --dry-run usewin')
    t.runs('./scbi --dry-run --deps usewin win:skip')
    t.runs('./scbi --purge:only win')
    t.runs('./scbi --clean-install win')
    plugin('winexp', "targets: '*mingw*'\nonly-explicit-build: true" + MOD)
    plugin('useexp', "depends: [winexp]" + MOD)
    t.runs('./scbi --dry-run --deps useexp')
    t.nruns('./scbi --dry-run --deps winexp')

    # a meta-module with its own build plan: seen when its module is reached
    t.sh("echo '#' > scripts.d/.plan-metawin")
    plugin('metaplan', "modules: [win]\nplan: metawin")
    t.nruns('./scbi --deps metaplan 2>&1')
    t.grep('win (FAILED) cannot be built for .*, needed by metaplan$')
    t.ngrep('Building')

    # several patterns, the architecture, no pattern
    for targets, ok in (("['*mingw*', '*linux*']", True), ("'x86_64-*'", True), ("'aarch64-*'", False),
                        ("'aarch64-*linux*'", False), ("[{'if target =~ arm': 'arm*'}]", True)):
        plugin('pat', f"targets: {targets}" + MOD)
        (t.runs if ok else t.nruns)('./scbi --dry-run pat')

    # not part of the build id
    plugin('pat', MOD)
    t.runs('./scbi pat')
    t.grep('End Building pat')
    plugin('pat', "targets: '*linux*'" + MOD)
    t.runs('./scbi pat')
    t.grep('no build needed')
