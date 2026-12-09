def test(t):
    # @load <plan>/@: load a plan with the variants of the current plan

    t.sh(r"""\
cat > scripts.d/.plan-pvbase <<'END'
modA:v1
[ = toto
  modB:v2
]
[ = titi
  modC:v3
]
[ = me
  modD:v4
]
END
cat > scripts.d/.plan-pvtop <<'END'
@load pvbase/@
modE:v5
END
cat > scripts.d/.plan-pvplain <<'END'
@load pvbase
END
cat > scripts.d/.plan-pvmix <<'END'
@load pvbase/me.@
END
cat > scripts.d/.plan-pvchain <<'END'
@load pvtop/@
END
""")

    # =============== the variants of the plan are passed
    t.runs('./scbi --plan=pvtop/toto.titi show --build-plan')

    t.trim_output()

    t.diff("""\
There is 4 module(s) in the plan
modA:v1
modB:v2
modC:v3
modE:v5
""")

    # =============== no variant
    t.runs('./scbi --plan=pvtop show --build-plan')

    t.trim_output()

    t.diff("""\
There is 2 module(s) in the plan
modA:v1
modE:v5
""")

    # =============== a plain @load does not pass the variants
    t.runs('./scbi --plan=pvplain/toto show --build-plan')

    t.trim_output()

    t.diff("""\
There is 1 module(s) in the plan
modA:v1
""")

    # =============== @ mixed with an explicit variant
    t.runs('./scbi --plan=pvmix/titi show --build-plan')

    t.trim_output()

    t.diff("""\
There is 3 module(s) in the plan
modA:v1
modC:v3
modD:v4
""")

    t.runs('./scbi --plan=pvmix show --build-plan')

    t.trim_output()

    t.diff("""\
There is 2 module(s) in the plan
modA:v1
modD:v4
""")

    # =============== propagated through a chain of plans
    t.runs('./scbi --plan=pvchain/toto show --build-plan')

    t.trim_output()

    t.diff("""\
There is 3 module(s) in the plan
modA:v1
modB:v2
modE:v5
""")
