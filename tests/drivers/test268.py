from harness import native


def test(t):
    # check the precedence of the ini files: a section replaces common,
    # which replaces the global settings, and the command line all of them

    def is_set(cmd, plan='', prefix='', jobs=''):
        t.runs(f'{cmd} --stat:short')
        if plan:
            t.grep(f'^plan  *: {plan}$')
        if prefix:
            t.grep(f'^install prefix  *: {prefix}$')
        if jobs:
            t.runs(f'{cmd} --log:yes --force showvars')
            t.grep(f'^jobs={jobs}$')

    t.sh("""\
cat > scripts.d/showvars.yaml <<'END'
plugin: showvars
build: |-
  echo "jobs=$SCBI_JOBS"
  echo "myvar=$MY_VAR"
END

cat > .scbi <<'END'
plan = p-global
prefix = /global
jobs = 11
MY_VAR = global

[common]
   plan = p-common
   prefix = /common
   jobs = 12
   MY_VAR = common

[none]
   deps = no

[scbi-show]
   plan = p-show
   prefix = /show
END

for s in aws lib1 test gnat; do
   printf '[%s]\\n plan = p-section\\n prefix = /%s\\n jobs = 13\\n MY_VAR = %s\\n' $s $s $s
done >> .scbi

for p in global common show section cmd; do
   cp scripts.d/.plan-v2 scripts.d/.plan-p-$p
done
""")

    # =============== global, common, section

    is_set('./scbi', 'p-global', '/global', '11')
    t.grep('^myvar=global$')

    for opt in ('--ini', '--ini=none'):
        is_set(f'./scbi {opt}', 'p-common', '/common', '12')
        t.grep('^myvar=common$')

    #  whatever the name of the section
    for s in ('aws', 'lib1', 'test', 'gnat'):
        is_set(f'./scbi --ini={s}', 'p-section', f'/{s}', '13')
        t.grep(f'^myvar={s}$')

    # =============== the section of a sub-command

    is_set('./scbi show', 'p-show', '/show')

    #  the one given by --ini first
    is_set('./scbi show --ini=aws', 'p-section', '/aws')

    # =============== the command line, before or after --ini

    is_set('./scbi --plan=p-cmd --ini=aws', 'p-cmd', '/aws')
    is_set('./scbi --ini=aws --plan=p-cmd', 'p-cmd', '/aws')
    #  (MSYS2 converts the path given to a Windows program)
    is_set('./scbi --prefix=/cmd --ini=aws', 'p-section', native('/cmd'))
    is_set('./scbi --jobs=14 --ini=aws', jobs='14')
    is_set('./scbi show --plan=p-cmd', 'p-cmd', '/show')

    # =============== a value with the character =

    t.sh("""\
cat > .scbi <<'END'
options = --jobs=15 --log:yes
MY_VAR = "a=b c==d"
[dry]
   options = --dry-run
END
""")

    t.runs('./scbi --force showvars')
    t.grep('^jobs=15$')
    t.grep('^myvar=a=b c==d$')

    t.runs('./scbi --force --ini=dry showvars')
    t.ngrep('^jobs=')
