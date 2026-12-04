def test(t):
    # Auto variant with an os@- dependency without alias, plug-ins
    # directory independent of the current directory, scbi show without
    # the plan cache

    t.set('SCBI_OS_NAME', 'test')
    t.sh(r"""\
cat > scripts.d/autounk.yaml <<'EOF'
plugin: autounk

with-variants:
  native:
    packages:
      - os@-nosuchalias:[v]

config: echo config autounk

build: echo build autounk

prefix: NONE
EOF
echo 'autounk/auto:#1.0' > scripts.d/.plan-autounk
""")

    # =============== unknown alias: the standard variant
    t.runs('./scbi show --plan=autounk --json autounk')

    t.grep('"variant": "default"')
    t.ngrep('"variant": "native"')

    t.runs('./scbi --plan=autounk --dry-run autounk')

    t.grep('autounk.* using standard variant')
    t.grep('unknown dependency os@-nosuchalias')

    # =============== scbi show neither reads nor writes the plan cache
    t.sh('rm -rf .root/builds/.cache')

    t.runs('./scbi show --plan=autounk --build-plan autounk')
    t.runs('./scbi show --plan=autounk --build-plan autounk')

    t.ngrep('Using cached module plan')
    t.nok('-n "$(ls .root/builds/.cache/plan-*.json 2>/dev/null)"')

    # =============== the scripts.d of the current directory is not used
    t.sh(r"""\
mkdir -p other/scripts.d
printf 'plugin: autounk\nbuild: echo other\n' > other/scripts.d/autounk.yaml
cd other
""")

    t.runs('../scbi show --resolved autounk')

    t.grep('build: echo build autounk')
    t.ngrep('echo other')
