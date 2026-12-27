def test(t):
    # the home directory is written ~ in the output

    t.set("HOME", "$PWD")

    for cmd in ("$PWD/scbi", "$PWD/scbi --help", "$PWD/scbi show --help", "$PWD/scbi shell --help"):
        t.runs(f'SCBI_ARGV0="$PWD/scbi" {cmd}')
        t.grep(r"^~/scbi ")
        t.sh('! grep -F "$PWD" $TEST_OUTPUT')
