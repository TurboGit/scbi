def test(t):
    # DEPENDS_KIND in the final step: a module reached first as a build or
    # tests dependency and also a default dependency of another module is a
    # default one, in a sequential and in a parallel build

    #  ka is built before kb: kt (a module) and km (a meta-module, its
    #  setup and wrapup) are reached first as build dependencies of ka, ku
    #  as a tests dependency of ka; ko and kv are never a default dependency
    t.sh('''w() { printf "plugin: $1\\n$2\\n" > scripts.d/$1.yaml; }
for m in kt ku ko kv kn; do w $m "build: echo $m"; done
w km "modules: [kn]"
w kb "depends: [kt, km, ku]\\nbuild: echo kb"
w ka "build-depends: [kt, km, ko]\\ntests-depends: [ku, kv]\\nbuild: echo ka\\ntests: echo ok"
w ktop "depends: [ka, kb]\\nbuild: echo ktop"
cat > scripts.d/.env-kind.yaml <<'XEOF'
functions:
  module-final-step:
    run: |-
      append $SCBI_BDIR/final.log:
          $MODULE $DEPENDS_KIND
XEOF''')

    t.runs('./scbi -e kind --build-dir=$ROOTDIR/.root/seq --tests -d ktop')
    t.runs('sort .root/seq/final.log')
    t.clean_diff("""\
ka default
kb default
km default
kn default
ko build
kt default
ktop default
ku default
kv tests
""")

    t.runs('./scbi -e kind --build-dir=$ROOTDIR/.root/par --parallel --tests -d ktop')
    t.ngrep('building sequentially')
    t.sh('sort .root/seq/final.log > seq.log')
    t.runs('sort .root/par/final.log | diff seq.log -')

    # without --tests ku is only a default dependency, kv is not built
    t.runs('./scbi -e kind --build-dir=$ROOTDIR/.root/not -d ktop')
    t.runs('sort .root/not/final.log')
    t.clean_diff("""\
ka default
kb default
km default
kn default
ko build
kt default
ktop default
ku default
""")

    # ka alone: kt and km are only build dependencies
    t.runs('./scbi -e kind --build-dir=$ROOTDIR/.root/ka -d ka')
    t.runs('sort .root/ka/final.log')
    t.clean_diff("""\
ka default
km build
kn default
ko build
kt build
""")
