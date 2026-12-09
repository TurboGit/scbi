def test(t):
    # scbi package: the entry of the OS packages table of a package of the
    # running distribution, drafted from Repology (recorded answers)

    t.set('SCBI_OS_NAME', 'deb')
    t.set('SCBI_OS_VERSION', '13')
    t.set('SCBI_TEST_REPOLOGY', '$ROOTDIR/fixtures/repology')

    t.runs('./scbi package uuid-dev')

    t.clean_diff("""\
# Repology project util-linux (check the packages before use)

packages:
  os@-uuid-dev:
    dpkg: uuid-dev
    rpm: libuuid-devel

# not found: mingw
# os@-uuid-dev is in the table:
#   dpkg: uuid-dev
#   rpm: uuid-devel
#   rhl: libuuid-devel
""")

    # the alias given, a new one
    t.runs('./scbi package libarchive-dev os@-newarchive-dev')

    t.clean_diff("""\
# Repology project libarchive (check the packages before use)

packages:
  os@-newarchive-dev:
    dpkg: libarchive-dev
    rpm: libarchive-devel
    mingw: mingw-w64-ucrt-x86_64-libarchive
""")

    # the project given
    t.runs('./scbi package --project=boost libboost-all-dev os@-boost-dev')

    t.grep('rpm: boost-devel  # or: boost1.78-devel')

    # not found
    t.nruns('./scbi package no-such-package')

    t.clean_diff("""\
error: package no-such-package not found in debian_13 (Repology)
""")

    # a bad alias
    t.nruns('./scbi package uuid-dev uuid')

    t.grep('usage: .* package')

    t.unset('SCBI_TEST_REPOLOGY')
    t.unset('SCBI_OS_VERSION')
    t.unset('SCBI_OS_NAME')
