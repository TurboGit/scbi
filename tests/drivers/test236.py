def test(t):
    # --parallel: the live module (its output printed as it comes) waiting
    # for the build slot of another module: the module holding the slot
    # goes live in its place, the rest of the output of the first one is
    # printed after it, its first line repeated (continued)

    # qt -> qa, qb: qa goes live first; its config waits for the build of
    # qb (holding the build slot), then its build waits for the slot; its
    # build waits for the end of qb (in the timeline), otherwise qa may end
    # before qb (not live, its output deferred) and never go live again
    t.sh('''cat > scripts.d/qa.yaml <<'XEOF'
plugin: qa
config: |-
  sh $SCBI_PLUGINS/wait.sh $SCBI_BDIR/qb.building
  echo config qa
build: |-
  sh $SCBI_PLUGINS/wait.sh $SCBI_BDIR/.logs/x86_64-linux-gnu-parallel.log ' qb +done$'
  echo build qa
XEOF
cat > scripts.d/qb.yaml <<'XEOF'
plugin: qb
config: echo config qb
build: |-
  touch $SCBI_BDIR/qb.building
  sleep 2
XEOF
cat > scripts.d/qt.yaml <<'XEOF'
plugin: qt
depends: [qa, qb]
config: echo config qt
build: echo build qt
XEOF
cat > scripts.d/wait.sh <<'XEOF'
n=0
while [ $n -lt 100 ]; do
  if [ -z "$2" ]; then
    [ -e "$1" ] && exit 0
  else
    grep -Eq "$2" "$1" 2>/dev/null && exit 0
  fi
  sleep 0.1
  n=$((n+1))
done
echo "$1 missing"
exit 1
XEOF''')

    t.runs('./scbi --parallel=3 -d qt')
    t.sh('cp $TEST_OUTPUT build.out')
    t.runs('grep -E "Building|config .*completed|build .*(starting|completed)|to be continued" build.out')
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Building qa [default] (n/a)
xxxx/xx/xx xx:xx:xx : config completed
xxxx/xx/xx xx:xx:xx : ... to be continued (waiting for a build slot)
xxxx/xx/xx xx:xx:xx : Building qb [default] (n/a)
xxxx/xx/xx xx:xx:xx : config completed
xxxx/xx/xx xx:xx:xx : build starting
xxxx/xx/xx xx:xx:xx : build completed
xxxx/xx/xx xx:xx:xx : End Building qb [default] (n/a)
xxxx/xx/xx xx:xx:xx : Building qa [default] (n/a) (continued)
xxxx/xx/xx xx:xx:xx : build starting
xxxx/xx/xx xx:xx:xx : build completed
xxxx/xx/xx xx:xx:xx : End Building qa [default] (n/a)
xxxx/xx/xx xx:xx:xx : Building qt [default] (n/a)
xxxx/xx/xx xx:xx:xx : config completed
xxxx/xx/xx xx:xx:xx : build starting
xxxx/xx/xx xx:xx:xx : build completed
xxxx/xx/xx xx:xx:xx : End Building qt [default] (n/a)
""")

    # the timeline: qa live, paused at its build, qb live, qa live again
    t.runs('grep -E "output (live|paused)" .root/builds/.logs/x86_64-linux-gnu-parallel.log'
           ' | awk \'{print $2, $4}\'')
    t.clean_diff("""\
qa live
qa paused
qb live
qa live
qt live
""")
