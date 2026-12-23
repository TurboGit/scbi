def test(t):
    #  The sources extracted from an archive are used again only when they
    #  are complete (recorded last) and come from the
    #  same archive file, sub-directory and content.

    t.sh("""\
mkarchive() {
    (
        rm -fr .root/stamp-tmp
        mkdir -p .root/stamp-tmp/stamp-src/sub
        echo $1 > .root/stamp-tmp/stamp-src/a.txt
        echo sub-$1 > .root/stamp-tmp/stamp-src/sub/b.txt
        tar cjf .root/.archives/stamp-src.tar.bz2 -C .root/stamp-tmp stamp-src
        rm -fr .root/stamp-tmp
    )
}
mkplugin() {
    cat > scripts.d/stamp.yaml <<END
plugin: stamp

archive:
  proxy: default
  options: none
  protocol: none
  url: none
  file: stamp-src.tar.bz2
$1

out-of-tree: false

install: echo INSTALL
END
}
mkarchive v1
mkplugin
""")

    #  first build: extracted

    t.runs("./scbi stamp:#1")
    t.grep("extract archive stamp-src.tar.bz2")
    t.runs("cat .root/builds/stamp/src/a.txt")
    t.clean_diff("v1\n")
    t.state('.root/builds/stamp', 'sources', 'archive', 'file')
    t.grep("^stamp-src.tar.bz2$")

    #  a local archive, same content: not extracted again with --update

    t.runs("./scbi --update stamp:#1")
    t.ngrep("extract archive")

    #  the local archive replaced (same name, new content): extracted again
    #  with --update; a .sha1 which is not a SHA-1 is not used

    t.sh("""\
mkarchive v2
echo '<!DOCTYPE html>' > .root/.archives/stamp-src.tar.bz2.sha1
""")
    t.runs("./scbi --update stamp:#1")
    t.grep("extract archive stamp-src.tar.bz2")
    t.runs("cat .root/builds/stamp/src/a.txt")
    t.clean_diff("v2\n")
    t.state('.root/builds/stamp', 'sources', 'refs')
    t.clean_diff("stamp archive 1 sha-1 NONE\n")

    #  the sub-directory of the archive changed: extracted again, even
    #  without --update

    t.sh("mkplugin '  dir: sub'")
    t.runs("./scbi stamp:#1")
    t.grep("extract archive stamp-src.tar.bz2")
    t.runs("cat .root/builds/stamp/src/b.txt")
    t.clean_diff("sub-v2\n")

    t.runs("./scbi stamp:#1")
    t.ngrep("extract archive")

    #  not recorded (an interrupted extraction): extracted again, without and
    #  with --update

    t.sh("sed -i '/^  archive:/,/^[^ ]/{/^   *file:/d}' .root/builds/stamp/state.yaml")
    t.runs("./scbi stamp:#1")
    t.grep("extract archive stamp-src.tar.bz2")

    t.sh("sed -i '/^  archive:/,/^[^ ]/{/^   *file:/d}' .root/builds/stamp/state.yaml")
    t.runs("./scbi --update stamp:#1")
    t.grep("extract archive stamp-src.tar.bz2")
    t.runs("cat .root/builds/stamp/src/b.txt")
    t.clean_diff("sub-v2\n")
