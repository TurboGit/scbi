def test(t):
    # SCBI_VERSION, SCBI_MAJOR_VERSION and SCBI_MINOR_VERSION in the plug-ins
    # (empty parts for a driver not installed), the function timestamp

    t.sh('''cat > scripts.d/vers.yaml <<'XEOF'
plugin: vers
build-env:
  - set-var VERS_ENV $SCBI_MAJOR_VERSION.$SCBI_MINOR_VERSION
install: |-
  echo "cmd=$SCBI_VERSION [$SCBI_MAJOR_VERSION] [$SCBI_MINOR_VERSION]"
  bash -c 'echo "proc=$SCBI_VERSION [$SCBI_MAJOR_VERSION] [$SCBI_MINOR_VERSION] [$VERS_ENV]"'
  Y = timestamp %Y
  echo "time=${Y//[0-9]/N} $(timestamp)"
  echo "time=$(timestamp '+%H h')"
XEOF''')

    t.runs('./scbi vers')
    t.runs('grep -h "^[a-z]*=" .root/builds/vers/x86_64-linux-gnu-default/logs/install.log | sed "s/[0-9]/N/g"')
    t.diff("""\
cmd=@VERSION@ [] []
proc=@VERSION@ [] [] [.]
time=NNNN NNNN/NN/NN NN:NN:NN
time=NN h
""")
