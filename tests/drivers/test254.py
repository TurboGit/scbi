def test(t):
    # Ctrl-C (SIGINT): one message, no traceback, the exit status 130; in
    # a parallel build the workers say nothing (the main process does)

    t.sh('''for m in sa sb; do
printf "plugin: $m\\nconfig: echo config $m\\nbuild: sleep 30\\n" > scripts.d/$m.yaml
done
printf "plugin: sall\\nmodules: [sa, sb]\\n" > scripts.d/sall.yaml''')

    # a sequential build
    t.runs('timeout --preserve-status -s INT 3 ./scbi -d sa > int.out 2>&1; echo "status $?"')
    t.clean_diff("""\
status 130
""")
    t.runs('cat int.out')
    t.grep('build has been interrupted')
    t.ngrep('Traceback')
    t.ngrep('KeyboardInterrupt')
    t.runs('tail -2 int.out')
    t.clean_diff("""\

xxxx/xx/xx xx:xx:xx : build has been interrupted
""")
    t.runs('grep -c "build has been interrupted" .root/builds/.logs/x86_64-linux-gnu-build-report.log')
    t.clean_diff("""\
1
""")

    # a parallel build: the message once (the workers interrupted too: as
    # by Ctrl-C, the signal sent to the whole process group)
    # (set -m: the job in its own process group, SIGINT not ignored)
    t.runs("set -m; ./scbi --parallel=2 -d sall > int.out 2>&1 & pid=$!; sleep 4;"
           " kill -INT -- -$pid; wait $pid; echo \"status $?\"")
    t.clean_diff("""\
status 130
""")
    t.runs('cat int.out')
    t.ngrep('Traceback')
    t.ngrep('KeyboardInterrupt')
    t.runs('grep -c "build has been interrupted" int.out')
    t.clean_diff("""\
1
""")
