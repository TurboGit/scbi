def test(t):
    # A hook inherited under a name (inherit with name:) is called as a
    # function from the hooks of the plug-in: a change rebuilds the
    # module, it is displayed by show --resolved.
    t.sh('''printf 'plugin: nbase\\n\\npost-install: echo @@@ ONE\\n' > scripts.d/nbase.yaml
printf 'plugin: nchild\\n\\ninherit:\\n  - from: nbase\\n    name: hd\\n\\npost-install: hd-post-install\\n' > scripts.d/nchild.yaml''')

    t.runs('./scbi nchild')
    t.runs('./scbi nchild')
    t.grep('no build needed: versions matching')

    t.runs('./scbi show --resolved nchild')
    t.diff("""\
#  Plug-in nchild resolved for nchild/default (scbi show --resolved)
#  target x86_64-linux-gnu, plan (none)

plugin: nchild

functions:
  hd-post-install:
    run: echo @@@ ONE

post-install: hd-post-install
""")

    # the inherited hook changed: rebuilt
    t.sh('''printf 'plugin: nbase\\n\\npost-install: echo @@@ TWO\\n' > scripts.d/nbase.yaml''')
    t.runs('./scbi nchild')
    t.grep('trigger: build not up-to-date')
    t.runs("grep -h '@@@' .root/builds/nchild/*/logs/post-install.log")
    t.grep('@@@ TWO')

    t.runs('./scbi nchild')
    t.grep('no build needed: versions matching')
