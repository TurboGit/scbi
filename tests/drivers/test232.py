def test(t):
    # scbi show --plan-diff: compare the builds of two build plans

    t.set('SCBI_OS_NAME', 'test')

    t.sh(r"""\
cat > scripts.d/pdapp.yaml <<'END'
plugin: pdapp
depends:
  _:
    - pdlib
  withold:
    - pdlib
    - pdold
build: echo build pdapp
prefix: NONE
END
cat > scripts.d/pdlib.yaml <<'END'
plugin: pdlib
depends:
  extra:
    - pdextra
build: echo build pdlib
prefix: NONE
END
for m in pdextra pdold pdnew; do
cat > scripts.d/$m.yaml <<END
plugin: $m
build: echo build $m
prefix: NONE
END
done
cat > scripts.d/.plan-pd1 <<'END'
pdapp/withold:1.0
pdlib:#2.0
autovarB/auto
END
cat > scripts.d/.plan-pd2 <<'END'
pdapp:1.1
pdlib/extra:#2.1
pdnew:1.0
autovarB/auto
END
cat > scripts.d/.plan-pd3 <<'END'
@load pd1
END
""")

    # =============== same builds
    t.runs('./scbi --plan=pd1 show --plan-diff=pd3')

    t.diff("")

    # =============== versions, variants, modules in one build only
    t.nruns('./scbi --plan=pd1 show --plan-diff=pd2')
    t.is_(str(t.status), "==", "1")

    t.diff("""\
--- plan pd1
+++ plan pd2
  pdapp  /withold:1.0  -> :1.1
  pdlib  :#2.0         -> /extra:#2.1
- pdold
+ pdextra
+ pdnew:1.0
""")

    # =============== the modules given and their dependencies only
    t.nruns('./scbi --plan=pd1 show --plan-diff=pd2 pdlib')

    t.diff("""\
--- plan pd1
+++ plan pd2
  pdlib  :#2.0  -> /extra:#2.1
+ pdextra
""")

    # =============== no plan
    t.nruns('./scbi show --plan-diff=pd1 pdapp')

    t.diff("""\
--- plan none
+++ plan pd1
  pdapp  default  -> /withold:1.0
  pdlib  default  -> :#2.0
+ pdold
""")

    # =============== auto variant resolved (native when installed)
    t.set('SCBI_TEST_PKGS', 'squid-cgi=2.7')
    t.nruns('./scbi --plan=pd1 show --plan-diff=none autovarB')

    t.diff("""\
--- plan pd1
+++ plan none
  autovarB  /native:2.7  -> default
- os:squid-cgi
+ lib1
""")

    t.unset('SCBI_TEST_PKGS')
    t.runs('./scbi --clear-cache --plan=pd1 show --plan-diff=none autovarB')

    t.diff("")

    # =============== unknown plan
    t.nruns('./scbi --plan=pd1 show --plan-diff=nosuchplan')
    t.is_(str(t.status), "==", "2")

    t.clean_diff("""\
xxxx/xx/xx xx:xx:xx : build (FAILED) build plan .plan-nosuchplan does not exists
""")
