def test(t):
    # A broken submodule commit on the default branch does not prevent
    # building (cloning, then updating) another branch

    t.set('GIT_ALLOW_PROTOCOL', 'file')
    t.set('LDIR', '.root/builds/withsubmok/x86_64-linux-gnu-default/logs')

    t.sh("""\
(
    mkdir -p .root/repos
    cd .root/repos
    rm -fr withsubmok-main withsubmok-sub

    git init withsubmok-sub &> /dev/null
    cd withsubmok-sub
    git config user.name test
    git config user.email test@example.com
    echo submodule-ok > sub.txt
    git add sub.txt
    git commit -m init &> /dev/null

    SUBM=$(pwd)

    cd ../
    git init withsubmok-main &> /dev/null
    cd withsubmok-main
    git config user.name test
    git config user.email test@example.com
    git checkout -q -b master
    echo main > main.txt
    git add main.txt
    git -c protocol.file.allow=always submodule add "$SUBM" subm &> /dev/null
    git commit -m init &> /dev/null
    git branch good

    # the default branch refers to a submodule commit that does not exist
    git update-index --cacheinfo 160000,1111111111111111111111111111111111111111,subm
    git commit -m broken &> /dev/null
)
""")

    t.runs('./scbi withsubmok:good')

    t.grep(*t.words('"^submodule-ok$" $LDIR/build.log'))

    # new commits on both branches, the default one still broken
    t.sh("""\
(
    cd .root/repos/withsubmok-main
    git update-index --cacheinfo 160000,2222222222222222222222222222222222222222,subm
    git commit -m broken2 &> /dev/null
    git checkout -q good
    echo main2 > main.txt
    git commit -am update &> /dev/null
    git checkout -q master
)
""")

    t.runs('./scbi --update withsubmok:good')

    t.grep(*t.words('"^submodule-ok$" $LDIR/build.log'))
    t.grep(*t.words('"updated" .root/builds/.logs/x86_64-linux-gnu-withsubmok-report.log'))

    t.unset('GIT_ALLOW_PROTOCOL')
