def test(t):
    # --dry-run of an aggregate meta-module: its modules are listed, its
    # hooks not run, its installation and its records not changed

    t.runs('./scbi --no-patch --deps metaagg')
    t.sh('''snap() { (cd .root/builds/metaagg; find . -printf "%p %T@ %C@\\n" | sort); }
snap > before.out; grep -c "/install/" before.out > nb.out''')
    t.nok('"$(cat nb.out)" = 0')

    t.runs('./scbi --no-patch --deps --dry-run metaagg')
    t.clean_diff("""\
lib1
libenv
metaagg
""")
    t.sh('snap > after.out')
    t.runs('cmp before.out after.out')

    # nothing created for a meta-module not built yet
    t.runs('./scbi --no-patch --deps --dry-run metaagg2')
    t.nok('-e .root/builds/metaagg2')
