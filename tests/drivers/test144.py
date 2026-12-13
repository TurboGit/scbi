def test(t):
    t.runs('./scbi --deps dyn-main')

    t.clean_diff(_LINUX := """\
xxxx/xx/xx xx:xx:xx : Building dyn-dep1 [default] (master)
xxxx/xx/xx xx:xx:xx : needed by:
xxxx/xx/xx xx:xx:xx :   ↳ dyn
xxxx/xx/xx xx:xx:xx :   ↳ dyn-main
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : get sources from git
xxxx/xx/xx xx:xx:xx : trigger: not yet built
xxxx/xx/xx xx:xx:xx : apply patch lib1-0-fix.patch
xxxx/xx/xx xx:xx:xx : build starting
xxxx/xx/xx xx:xx:xx : build completed
xxxx/xx/xx xx:xx:xx : install starting
xxxx/xx/xx xx:xx:xx : install completed
xxxx/xx/xx xx:xx:xx : copy install into <sandbox>/install
xxxx/xx/xx xx:xx:xx : End Building dyn-dep1 [default] (master)

xxxx/xx/xx xx:xx:xx : Building dyn-dep2 [default] (master)
xxxx/xx/xx xx:xx:xx : needed by:
xxxx/xx/xx xx:xx:xx :   ↳ dyn-dependency/dyndep2
xxxx/xx/xx xx:xx:xx :   ↳ dyn
xxxx/xx/xx xx:xx:xx :   ↳ dyn-main
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : get sources from git
xxxx/xx/xx xx:xx:xx : trigger: not yet built
xxxx/xx/xx xx:xx:xx : apply patch lib1-0-fix.patch
xxxx/xx/xx xx:xx:xx : build starting
xxxx/xx/xx xx:xx:xx : build completed
xxxx/xx/xx xx:xx:xx : install starting
xxxx/xx/xx xx:xx:xx : install completed
xxxx/xx/xx xx:xx:xx : copy install into <sandbox>/install
xxxx/xx/xx xx:xx:xx : warning: install conflict with dyn-dep1 (3 files): bin/main, include/lib1.h, lib/liblib1.so
xxxx/xx/xx xx:xx:xx : End Building dyn-dep2 [default] (master)

xxxx/xx/xx xx:xx:xx : Building dyn-dependency [dyndep2] (n/a)
xxxx/xx/xx xx:xx:xx : needed by:
xxxx/xx/xx xx:xx:xx :   ↳ dyn
xxxx/xx/xx xx:xx:xx :   ↳ dyn-main
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : trigger: not yet built
xxxx/xx/xx xx:xx:xx : End Building dyn-dependency [dyndep2] (n/a)

xxxx/xx/xx xx:xx:xx : Building dyn [default] (n/a)
xxxx/xx/xx xx:xx:xx : needed by:
xxxx/xx/xx xx:xx:xx :   ↳ dyn-main
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : trigger: not yet built
xxxx/xx/xx xx:xx:xx : End Building dyn [default] (n/a)

xxxx/xx/xx xx:xx:xx : Building dyn-main [default] (n/a)
xxxx/xx/xx xx:xx:xx : native x86_64-linux-gnu
xxxx/xx/xx xx:xx:xx : steps: setup config build install wrapup
xxxx/xx/xx xx:xx:xx : no sources (vcs or tar)
xxxx/xx/xx xx:xx:xx : trigger: not yet built
xxxx/xx/xx xx:xx:xx : config starting
xxxx/xx/xx xx:xx:xx : config completed
xxxx/xx/xx xx:xx:xx : End Building dyn-main [default] (n/a)
""", windows=_LINUX.replace('(3 files): bin/main, include/lib1.h, lib/liblib1.so', '(4 files): bin/main.exe, include/lib1.h, lib/liblib1.a (+1 more)'))

    t.runs('grep "@@@ " .root/builds/.logs/*dyn-main*config.log')

    t.clean_diff(_LINUX := """\
@@@ two:one
""", windows=_LINUX.replace('two:one', 'two;one'))
