def test(t):
    # scbi shell: the modes build, tests and use, the directory of the shell
    # (the shell is a script printing its directory and $SCBI_SHELL)

    t.sh("""\
cat > fake-shell <<'EOF'
#!/bin/bash
echo "dir=$PWD"
echo "shell=$SCBI_SHELL"
EOF
chmod +x fake-shell
mkdir -p elsewhere
(
    mkdir -p .root/git
    cd .root/git
    rm -fr lib1.bundle
    git clone ../repos/lib1.bundle lib1.bundle &> /dev/null
)
""")
    t.set("SHELL", "$PWD/fake-shell")

    t.runs('./scbi lib1 oot')

    # ====== no mode: use, the current directory
    t.runs('./scbi shell lib1')

    t.clean_diff("""\
dir=<pwd>
shell=u:lib1
""")

    # ====== use
    t.runs('./scbi shell --mode:use lib1')

    t.clean_diff("""\
dir=<pwd>
shell=u:lib1
""")

    # ====== build: the build directory in the sandbox
    t.runs('./scbi shell --mode:build oot')

    t.clean_diff("""\
dir=<pwd>/.root/builds/oot/x86_64-linux-gnu-default/build
shell=b:oot
""")

    # ====== tests: the build directory in the sandbox
    t.runs('./scbi shell --mode:tests oot')

    t.clean_diff("""\
dir=<pwd>/.root/builds/oot/x86_64-linux-gnu-default/build
shell=t:oot
""")

    # ====== build, in-tree module: the build directory is the sources
    t.runs('./scbi shell --mode:build lib1')

    t.clean_diff("""\
dir=<pwd>/.root/builds/lib1/x86_64-linux-gnu-default/src
shell=b:lib1
""")

    # ====== build of a dev module: the user's checkout
    t.runs('./scbi shell --mode:build lib1:dev')

    t.clean_diff("""\
dir=<pwd>/.root/git/lib1.bundle
shell=b:lib1
""")

    # ====== use of a dev module: the current directory
    t.runs('./scbi shell lib1:dev')

    t.clean_diff("""\
dir=<pwd>
shell=u:lib1
""")

    # ====== removed modes
    t.nruns('./scbi shell --mode:sandbox lib1')
    t.grep("unrecognized option")
    t.nruns('./scbi shell --mode:dev lib1')
    t.grep("unrecognized option")
