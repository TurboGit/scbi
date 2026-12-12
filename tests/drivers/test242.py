def test(t):
    # Guarded items with elif and else in value and env lists: the branch
    # selected for a native and a cross build, scbi show --resolved

    t.sh('''cat > scripts.d/branches.yaml <<'XEOF'
plugin: branches
build-env:
  - if cross:
      - set-var BR_ENV cross
      - set-var BR_OS Windows_NT
    else: set-var BR_ENV native
config-options:
  - --common
  - if target =~ ^i686: --disable-lib64
    elif target =~ mingw32: --disable-lib32
    else:
      - --native
      - if variant == default: --default
        else: --other
install: |-
  echo "options=$(config-options) env=$BR_ENV os=${BR_OS:-none}"
XEOF''')

    t.runs('./scbi lint --error scripts.d/branches.yaml')

    t.runs('./scbi branches')
    t.runs('grep -h "^options=" .root/builds/branches/x86_64-linux-gnu-default/logs/install.log')
    t.diff("""\
options=--common --native --default env=native os=none
""")

    t.runs('./scbi --target=x86_64-w64-mingw32 branches')
    t.runs('grep -h "^options=" .root/builds/branches/x86_64-w64-mingw32-default/logs/install.log')
    t.diff("""\
options=--common --disable-lib32 env=cross os=Windows_NT
""")

    #  the resolved plug-in keeps the branch selected only
    t.runs('./scbi show --resolved branches')
    t.grep(r'^  - --native$')
    t.ngrep(r'elif|else|--disable-lib')
