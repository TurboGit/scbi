def test(t):
    #  the hooks of the testsuite (tests, pre-/post-tests, tests-env,
    #  tests-depends) and run are not part of the build id: changing them
    #  does not rebuild the module (--tests runs the new testsuite of the
    #  module up to date); changing a step of the build does

    t.sh("""\
cat > scripts.d/tdep.yaml <<'EOF2'
plugin: tdep
build: echo built
EOF2
cat > scripts.d/tmod.yaml <<'EOF2'
plugin: tmod
config: echo config
build: echo built
tests-depends:
  - tdep
tests-env:
  - set-var TMOD_TEST one
pre-tests: echo pre-tests
tests: echo tests $TMOD_TEST
post-tests: echo post-tests
run: echo run
EOF2
""")

    t.runs("./scbi tmod")
    t.grep("trigger: not yet built")

    #  the hooks of the testsuite and run changed: up to date
    t.sh("""\
cat > scripts.d/tmod.yaml <<'EOF2'
plugin: tmod
config: echo config
build: echo built
tests-depends:
  - tdep
  - tdep2
tests-env:
  - set-var TMOD_TEST two
pre-tests: echo pre-tests2
tests: echo tests2 $TMOD_TEST
post-tests: echo post-tests2
run: echo run2
EOF2
cat > scripts.d/tdep2.yaml <<'EOF2'
plugin: tdep2
build: echo built
EOF2
""")

    t.runs("./scbi tmod")
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Building tmod [default] (n/a)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : no build needed: versions matching
xxxx/xx/xx xx:xx:xx : End Building tmod [default] (n/a)
""")

    #  --tests: the new testsuite of the module up to date
    t.runs("./scbi --tests tmod")
    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Building tmod [default] (n/a)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install tests wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : no build needed: versions matching
xxxx/xx/xx xx:xx:xx : pre-tests starting
pre-tests2
xxxx/xx/xx xx:xx:xx : pre-tests completed
xxxx/xx/xx xx:xx:xx : tests starting
tests2 two
xxxx/xx/xx xx:xx:xx : tests completed
xxxx/xx/xx xx:xx:xx : post-tests starting
post-tests2
xxxx/xx/xx xx:xx:xx : post-tests completed
xxxx/xx/xx xx:xx:xx : End Building tmod [default] (n/a)
""")

    #  a step of the build changed: rebuilt
    t.sh("sed -i 's/echo built/echo built2/' scripts.d/tmod.yaml")
    t.runs("./scbi tmod")
    t.grep("trigger: build not up-to-date")
