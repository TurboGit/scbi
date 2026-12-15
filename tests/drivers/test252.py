def test(t):
    #  Functions are not hooks: function-output, inherit functions:

    #  plgc inherits the function rtn of plga (functions:), plgb has its
    #  own, plgm none

    t.runs('./scbi plgm')

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : Metamodule plgm [default] setup
xxxx/xx/xx xx:xx:xx : End metamodule plgm [default] setup

xxxx/xx/xx xx:xx:xx : Metamodule plgm [default] wrapup
xxxx/xx/xx xx:xx:xx : wrapup starting
xxxx/xx/xx xx:xx:xx :   wrapup...
xxxx/xx/xx xx:xx:xx :     iterate modules
xxxx/xx/xx xx:xx:xx :     then plga - subdir/plga
xxxx/xx/xx xx:xx:xx :     then plgb - subdir/plgb
xxxx/xx/xx xx:xx:xx :     then plgc - subdir/plga
xxxx/xx/xx xx:xx:xx :     then plgm -
xxxx/xx/xx xx:xx:xx : wrapup completed
xxxx/xx/xx xx:xx:xx : End metamodule plgm [default] wrapup
""")

    #  the config hook of plgc, inherited from plga, calls the function
    #  helper of plga (not inherited by plgc)

    t.runs('./scbi plgc')

    t.runs('grep -h "^@@@" .root/builds/plgc/build/logs/config.log')

    t.diff("""\
@@@ helper of plga
""")

    #  without functions: no function inherited, a hook of the plug-in
    #  cannot call them

    t.sh("""\
cat > scripts.d/plgd.yaml <<'END'
plugin: plgd

inherit:
  - from: plga

build: helper
END
""")

    t.nruns('./scbi plgd')

    t.grep('helper: command not found')

    #  a function not defined by the parent

    t.sh("""\
cat > scripts.d/plge.yaml <<'END'
plugin: plge

inherit:
  - from: plga
    functions:
      - nosuch
END
""")

    t.nruns('./scbi plge')

    t.grep('plge: inherit from plga: no function nosuch')

    #  custom-hooks names hooks, not functions

    t.sh("""\
cat > scripts.d/plgf.yaml <<'END'
plugin: plgf

inherit:
  - from: plga
    custom-hooks:
      - rtn
END
""")

    t.nruns('./scbi plgf')

    t.grep('plgf: inherit from plga: custom hook rtn is a function, use functions:')
