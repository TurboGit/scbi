def test(t):
    # a developer's checkout (:dev): the module's sources, outside the
    # sandbox, read by the safe built-ins (link-dir, copy), never written

    t.sh("""\
(
    mkdir -p .root/git
    cd .root/git
    rm -fr lib2.bundle
    git clone ../repos/lib2.bundle lib2.bundle &> /dev/null
)
cat > scripts.d/devlnk.yaml <<'XEOF'
plugin: devlnk

vcs:
  proxy: default
  options: none
  protocol: git
  url: ${TESTREPOS}/lib2.bundle

out-of-tree: true

config: |-
  if not (is-link(../src/.git)):
      link-dir ../../src/.git ../src/.git
  copy ../../src/lib2.c lib2.c

build: |-
  ls -d ../src/.git
  readlink ../src/.git

install: |-
  delete ../src/.git
  edit-file s/master/dev/ ../../src/lib2.c || echo never
  echo never
XEOF""")

    t.nruns('./scbi devlnk:dev')
    t.runs('cat .root/builds/devlnk/x86_64-linux-gnu-default/logs/build.log | grep -v "^#"')
    t.clean_diff("""\
../src/.git
../../src/.git
""")
    t.runs('cat .root/builds/devlnk/x86_64-linux-gnu-default/logs/install.log')
    t.grep("lib2.c) is not in the sandbox")
    t.ngrep('^never')
    t.runs('ls .root/builds/devlnk/x86_64-linux-gnu-default/build/lib2.c')
    t.nruns('ls -d .root/builds/devlnk/x86_64-linux-gnu-default/src/.git')
    t.runs('cd .root/git/lib2.bundle && git status --short && echo clean')
    t.clean_diff("""\
clean
""")
