from harness import WINDOWS

#  Windows: the lists of define-var are ; separated
SEP = ";" if WINDOWS else ":"


def test(t):
    #  Check env & build-env variants

    t.set('VDIR', '.root/builds/varenv/build/logs/build.log')
    t.set('MDIR', '.root/builds/varenvmain/build/logs/build.log')

    t.runs('./scbi --deps varenvmain')

    t.grep(*t.words(f'"^VENV NONE{SEP}default{SEP}common"  $MDIR'))
    t.ngrep(*t.words(f'"^VENV NONE{SEP}default{SEP}common"  $VDIR'))
    t.grep(*t.words(f'"^VBENV NONE{SEP}default{SEP}common" $VDIR'))

    t.runs('./scbi --deps varenv/another varenvmain')

    t.grep(*t.words(f'"^VENV another{SEP}common"  $MDIR'))
    t.grep(*t.words(f'"^VBENV another{SEP}common" $VDIR'))

    t.runs('./scbi --deps varenv/another.fast varenvmain')

    t.grep(*t.words(f'"^VENV another{SEP}common"  $MDIR'))
    t.grep(*t.words(f'"^VBENV fast{SEP}another{SEP}common" $VDIR'))
