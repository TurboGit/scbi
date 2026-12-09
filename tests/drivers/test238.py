def test(t):
    #  Variants added/removed by a group: the operations are applied in
    #  order and an explicit /default is kept.
    t.sh("""
cat > scripts.d/.plan-grpvar <<'EOP'
plg1/default:v10
plg2:v10
plg3/default:v10
plg4/one.two:v1

[
   plg1
   plg2
] /+core

[
   plg3
] /-default+default.core

[
   plg4
] /-two+three-three+two
EOP
""")

    t.runs('./scbi show --plan=grpvar --build-plan lib1')

    t.trim_output()

    t.diff("""\
There is 4 module(s) in the plan
plg1/default.core:v10
plg2/core:v10
plg3/default.core:v10
plg4/two.one:v1
""")

    #  An explicit /default set in a group without variant is kept
    t.sh("""
cat > scripts.d/.plan-grpdef <<'EOP'
[
        plg1/default:v10
]

plg2/default:v10

[
   plg1
   plg2
] /+abc
EOP
""")

    t.runs('./scbi show --plan=grpdef --build-plan lib1')

    t.trim_output()

    t.diff("""\
There is 2 module(s) in the plan
plg1/default.abc:v10
plg2/default.abc:v10
""")
