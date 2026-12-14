def test(t):
    # the build directory of an out-of-tree module is removed when the
    # reference built (version, branch) changes: what a former
    # configuration left there (a CMake cache...) is for other sources
    t.sh('''cat > scripts.d/ybd.yaml <<'XEOF'
plugin: ybd

vcs:
  proxy: default
  options: none
  protocol: git
  url: ${TESTREPOS}/lib1.bundle

config: touch configured

build: echo build

install: echo install
XEOF''')
    B = '.root/builds/ybd/*-default'

    t.runs('./scbi ybd:v1')
    t.ok(f'-f {B}/build/configured')
    t.runs(f'cat {B}/build-ref')
    t.diff('v1\n')

    # rebuilt from the same reference: the build directory is kept
    # (incremental build)
    t.sh(f'touch $(echo {B})/build/left-by-v1')
    t.runs('./scbi --force ybd:v1')
    t.ngrep('build directory removed')
    t.ok(f'-f {B}/build/left-by-v1')

    # another reference: the build directory is a new one
    t.runs('./scbi ybd:v2')
    t.grep('build directory removed: built from v1, now v2')
    t.nok(f'-e {B}/build/left-by-v1')
    t.ok(f'-f {B}/build/configured')
    t.runs(f'cat {B}/build-ref')
    t.diff('v2\n')

    # the configuration not run (--build): the build directory is kept
    t.sh(f'touch $(echo {B})/build/left-by-v2')
    t.runs('./scbi --build ybd:v1')
    t.ngrep('build directory removed')
    t.ok(f'-f {B}/build/left-by-v2')

    # a sandbox without record (built by a former driver): kept, recorded
    t.sh(f'rm {B}/build-ref')
    t.runs('./scbi --force ybd:v2')
    t.ngrep('build directory removed')
    t.ok(f'-f {B}/build/left-by-v2')
    t.runs(f'cat {B}/build-ref')
    t.diff('v2\n')

    # an in-tree module: no build directory of its own, nothing removed
    t.sh("sed -i 's/^config:/out-of-tree: false\\n\\nconfig:/' scripts.d/ybd.yaml")
    t.runs('./scbi ybd:v1')
    t.ngrep('build directory removed')
