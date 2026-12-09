def test(t):
    # Add a dummy OS dependency in a project OS packages table for testing purpose
    t.sh('printf "packages:\\n  os@-mynotfound:\\n    deb: libmynotfound\\n" > scripts.d/.os-packages-prj.yaml')

    t.nruns('./scbi --deps ondeps/2')

    t.clean_diff("""\
error: missing dependencies for building ondeps/2
error: libmynotfound not found
""")

    t.sh('rm -f scripts.d/.os-packages-prj.yaml')
