def test(t):
    # The functions calc (integer arithmetic) and format (printf formats),
    # no external tool: in a command hook and in an environment action

    t.sh('''cat > scripts.d/numbered.yaml <<'XEOF'
plugin: numbered
build-env:
  - set-var NUM_ENV $(format %03d $(calc (2 + 3) * 4))
install: |-
  ENVD = $PREFIX/env.d
  make-dir $ENVD
  write $ENVD/0000_setup.sh:
      setup
  write $ENVD/0007_lib.sh:
      lib
  LAST = 0
  for F in $ENVD/0[0-8]*:
      LAST = $(basename $F)
      LAST = ${LAST%%_*}
  NUM = format %04d $(calc $LAST + 1)
  echo "num=$NUM last=$LAST env=$NUM_ENV"
  echo "calc=$(calc $LAST * 2 - 1) $(calc -7 / 2) $(calc -7 % 2)"
XEOF''')

    t.runs('./scbi numbered')
    t.runs('grep -h "^[a-z]*=" .root/builds/numbered/x86_64-linux-gnu-default/logs/install.log')
    t.diff("""\
num=0008 last=0007 env=020
calc=13 -3 -1
""")

    #  an error: the step fails
    t.sh('''sed -i 's/calc \\$LAST + 1/calc $LAST + x/' scripts.d/numbered.yaml''')
    t.nruns('./scbi numbered')
    t.runs('grep -h "integer expected" .root/builds/numbered/x86_64-linux-gnu-default/logs/install.log')
    t.grep("calc: 'x': integer expected")
