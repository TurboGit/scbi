B = '.root/builds/rst/x86_64-linux-gnu-default'


def plugin(t, **hooks):
    """The plug-in rst: each step writes its name in $ROOTDIR/ran; a step
    fails while the file fail-<hook> exists."""
    body = "plugin: rst\n\nprefix: $ROOTDIR/prefix\n\n"
    for hook in ('config', 'pre-build', 'build', 'pre-install', 'install', 'post-install', 'wrapup', 'tests'):
        lines = {'install': ['make-dir $PREFIX/share', 'copy built $PREFIX/share']}.get(hook, [])
        lines += {'build': ['echo built > built']}.get(hook, [])
        lines += [ln for ln in hooks.get(hook.replace('-', '_'), '').split('\n') if ln]
        lines += [f'echo {hook} >> $ROOTDIR/ran', f'test ! -e $ROOTDIR/fail-{hook}']
        body += f"{hook}: |-\n" + "".join(f"  {ln}\n" for ln in lines) + "\n"
    with open(f"{t.cwd}/scripts.d/rst.yaml", "w") as f:
        f.write(body)


def ran(t, expected):
    """The hooks run since the last call."""
    t.sh('cat ran 2> /dev/null | xargs > $TEST_OUTPUT; rm -f ran')
    t.diff(expected + "\n")


ALL = 'config pre-build build pre-install install post-install wrapup'


def test(t):
    # what a failed or changed module does again: only the install, or the
    # wrapup, when its build is still valid

    plugin(t)
    t.runs('./scbi rst')
    ran(t, ALL)
    t.runs('./scbi rst')
    t.grep('no build needed')
    ran(t, '')

    # =================== a failure from the install on: the build is kept,
    # and the module is not up to date
    for hook, again in (('pre-install', 'pre-install install post-install wrapup'),
                        ('install', 'pre-install install post-install wrapup'),
                        ('post-install', 'pre-install install post-install wrapup'),
                        ('wrapup', 'wrapup')):
        t.sh(f'touch fail-{hook}')
        t.nruns('./scbi --force rst')
        t.sh('rm -f ran')
        t.state(B, 'steps')
        t.grep(f"'{'wrapup' if hook == 'wrapup' else 'install'}': 'failed'")
        # still failing
        t.nruns('./scbi rst')
        t.ngrep('no build needed')
        hooks = again.split()
        ran(t, ' '.join(hooks[:hooks.index(hook) + 1]))
        t.sh(f'rm fail-{hook}')
        t.runs('./scbi rst')
        t.grep(f"trigger: {'wrapup' if hook == 'wrapup' else 'install'} not completed")
        ran(t, again)
        t.ok(f'-f {B}/install/share/built')
        t.ok('-f prefix/share/built')
        t.runs('./scbi rst')
        t.grep('no build needed')
        ran(t, '')

    # =================== a hook of the install fixed after a failure
    plugin(t, post_install='false')
    t.nruns('./scbi --force rst')
    t.sh('rm -f ran')
    plugin(t, post_install='echo fixed > $PREFIX/share/fixed')
    t.runs('./scbi rst')
    t.grep('trigger: install hooks changed')
    ran(t, 'pre-install install post-install wrapup')
    t.ok('-f prefix/share/fixed')

    # changed in a complete build: installed again, the old files removed
    plugin(t, install='echo old > $PREFIX/share/old')
    t.runs('./scbi rst')
    t.ok('-f prefix/share/old')
    t.sh('rm -f ran')
    plugin(t)
    t.runs('./scbi rst')
    t.grep('trigger: install hooks changed')
    ran(t, 'pre-install install post-install wrapup')
    t.nok('-e prefix/share/old')

    # =================== a hook of the build changed, or a build which
    # failed: all
    plugin(t, build='echo changed')
    t.runs('./scbi rst')
    t.grep('trigger: build not up-to-date')
    ran(t, ALL)
    t.sh('touch fail-build')
    t.nruns('./scbi --force rst')
    t.sh('rm -f ran fail-build')
    t.runs('./scbi rst')
    t.grep('trigger: not yet built')
    ran(t, ALL)

    # =================== the build directory removed: all
    t.sh('touch fail-install')
    t.nruns('./scbi --force rst')
    t.sh(f'rm -fr ran fail-install {B}/build')
    t.runs('./scbi rst')
    ran(t, ALL)

    # =================== --check-deps: all
    t.sh('touch fail-install')
    t.nruns('./scbi --force rst')
    t.sh('rm -f ran fail-install')
    t.runs('./scbi --check-deps rst')
    ran(t, ALL)


def test_prefix_in_build(t):
    # files put in the install directory before the install: they would be
    # lost by an install only
    plugin(t, pre_build='make-dir $PREFIX/early\necho x > $PREFIX/early/x')
    t.sh('touch fail-post-install')
    t.nruns('./scbi rst')
    t.sh('rm -f ran fail-post-install')
    t.runs('./scbi rst')
    t.grep('trigger: not yet built')
    ran(t, ALL)
    t.ok(f'-f {B}/install/early/x')


def test_tests(t):
    # a failing testsuite does not invalidate the build; the wrapup, run
    # after it, is still to be done
    plugin(t)
    t.sh('touch fail-tests')
    t.nruns('./scbi --tests rst')
    ran(t, ALL.replace('wrapup', 'tests'))
    t.runs('./scbi rst')
    t.grep('trigger: wrapup not completed')
    ran(t, 'wrapup')
    t.nruns('./scbi --tests rst')
    t.grep('no build needed')
    ran(t, 'tests')
    t.runs('./scbi rst')
    t.grep('no build needed')

    # without wrapup hook: nothing left to do
    t.sh("sed -i '/^wrapup/,/^$/d' scripts.d/rst.yaml")
    t.nruns('./scbi --tests --force rst')
    t.runs('./scbi rst')
    t.grep('no build needed')


def test_steps(t):
    # steps chosen on the command line
    plugin(t)
    t.runs('./scbi --no-wrapup rst')
    ran(t, ALL.replace(' wrapup', ''))
    t.runs('./scbi rst')
    t.grep('no build needed')
    ran(t, '')

    # --install after a failure completes the build (but the wrapup)
    t.sh('touch fail-post-install')
    t.nruns('./scbi --force rst')
    t.sh('rm -f ran fail-post-install')
    t.runs('./scbi --install rst')
    ran(t, 'pre-install install post-install')
    t.runs('./scbi rst')
    t.grep('no build needed')
    ran(t, '')

    # --build of another configuration: not a base for an install only
    plugin(t, config='echo other')
    t.runs('./scbi --build rst')
    ran(t, 'pre-build build')
    t.runs('./scbi rst')
    ran(t, ALL)
