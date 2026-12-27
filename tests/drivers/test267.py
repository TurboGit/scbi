def test(t):
    # check the ini keys tar (--archive) and clear-cache (--clear-cache)

    t.sh("""\
cat > .scbi <<'END'
[git]
   tar = yes
[any]
   tar = no
[clear]
   clear-cache = yes
END
""")

    # =============== lib1 v1.2 is an archive only, found without --archive

    t.runs('./scbi --no-patch lib1:v1.2')
    t.grep('get sources from archive')

    # =============== with --archive it is a version of the repository

    for opt in ('--archive', '--ini=git'):
        t.nruns(f'./scbi --no-patch {opt} lib1:v1.2')
        t.grep('get sources from git')
        t.grep('error: cannot switch to branch v1.2')

    t.runs('./scbi --no-patch --ini=any lib1:v1.2')
    t.grep('Using cached module plan')

    # =============== the module plan is resolved again without its cache

    for opt in ('--clear-cache', '--ini=clear'):
        t.runs(f'./scbi --no-patch {opt} lib1:v1.2')
        t.ngrep('Using cached module plan')

    t.runs('./scbi --no-patch lib1:v1.2')
    t.grep('Using cached module plan')
