def test(t):
    #  A failing step stops the hook: two lines are as a && b

    t.sh("""\
cat > scripts.d/stopa.yaml <<'XEOF'
plugin: stopa

build: |-
  echo @@@ one
  sh -c 'exit 3'
  echo @@@ never
XEOF
cat > scripts.d/stopb.yaml <<'XEOF'
plugin: stopb

build: |-
  echo @@@ one
  sh -c 'exit 3' || true
  echo @@@ after
XEOF
cat > scripts.d/stopc.yaml <<'XEOF'
plugin: stopc

build: |-
  for X in a b:
      echo @@@ $X
      false
  echo @@@ never
XEOF
""")

    #  the step fails with the status of the failing line, the next lines
    #  are not run
    t.nruns('./scbi stopa')

    t.grep(*t.words('"stopa (FAILED) build failed with error 3 (stopa.yaml, line 5)"'))
    t.grep('@@@ one')
    t.ngrep('@@@ never')

    #  a failure ignored with || true
    t.runs('./scbi stopb')

    t.runs("grep -h '^@@@' .root/builds/.logs/*stopb*")
    t.diff("@@@ one\n@@@ after\n")

    #  in a block: the whole hook stops
    t.nruns('./scbi stopc')

    t.grep(*t.words('"stopc (FAILED) build failed with error 1 (stopc.yaml, line 6)"'))
    t.grep('@@@ a')
    t.ngrep('@@@ b')
    t.ngrep('@@@ never')
