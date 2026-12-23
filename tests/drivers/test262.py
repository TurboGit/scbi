def test(t):
    # the functions giving the build records to the hooks: build-info and
    # source-refs, in a build, a replay and its script

    t.sh('''cat > scripts.d/recs.yaml <<'XEOF'
plugin: recs

vcs:
  proxy: default
  options: none
  protocol: git
  url: ${TESTREPOS}/lib1.bundle

depends:
  - lib1
  - metaagg

build: |-
  for F in source-id source-origin source-ref source-revision:
      echo $F $(build-info $F lib1)
  N = $(build-info source-id nope)
  if empty($N):
      echo nope: not built
  echo own $(build-info source-id)
  B = $(build-info build-id lib1)
  if empty($B):
      return 1

post-build: |-
  source-refs lib1 nope > refs.txt
  source-refs "%-10s %-8s %-8s %-6s" lib1 metaagg >> refs.txt

run: true
XEOF
cat > scripts.d/recsbad.yaml <<'XEOF'
plugin: recsbad

build: build-info
config: |-
  echo $(build-info nofield)
XEOF''')

    t.runs('./scbi --no-patch lib1')
    t.runs('./scbi --deps --no-patch metaagg')
    t.runs('./scbi recs')
    logs = '.root/builds/recs/x86_64-linux-gnu-default/logs'
    build = """\
source-id vcs-NONE
source-origin git
source-ref master
source-revision eb90bc4f3553280d80aef0250dc37ad2fd174636
nope: not built
own vcs-NONE
"""
    refs = """\
lib1 git master sha-1 eb90bc4f3553280d80aef0250dc37ad2fd174636
lib1       git      master   sha-1  eb90bc4f3553280d80aef0250dc37ad2fd174636
"""
    t.runs(f'grep -v TRACE {logs}/build.log')
    t.diff(build)
    t.runs('head -2 .root/builds/recs/x86_64-linux-gnu-default/build/refs.txt')
    t.diff(refs)
    #  the modules of the aggregate
    t.runs('grep -c "^lib1 \\|^libenv " .root/builds/recs/x86_64-linux-gnu-default/build/refs.txt')
    t.ngrep('^[01]$')

    # =================== replay
    t.runs(f'./scbi replay {logs}/build.cmd')
    t.diff(build)
    t.sh('rm .root/builds/recs/x86_64-linux-gnu-default/build/refs.txt')
    t.runs(f'./scbi replay --script {logs}/post-build.cmd > step.sh')
    t.runs('bash step.sh')
    t.runs('head -2 .root/builds/recs/x86_64-linux-gnu-default/build/refs.txt')
    t.diff(refs)

    # =================== a wrong field stops the hook
    t.nruns('./scbi recsbad')
    t.runs('cat .root/builds/recsbad/x86_64-linux-gnu-default/logs/config.log')
    t.grep('build-info: a field (source-id, build-id')
