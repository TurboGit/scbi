def test(t):
    # the inline documentation: scbi, scbi --help, scbi <command> --help

    commands = ("show", "shell", "lint", "format", "schema", "ini", "store", "binary-store",
                "replay", "source-archive", "package", "sysroot")

    # =================== no argument: the commands, not the options
    t.runs("./scbi")
    t.grep(r"^./scbi \[options\] module1")
    t.grep("^./scbi <command> ")
    for name in commands:
        t.grep(f"^   {name} ")
    t.grep("^./scbi --help lists the options")
    t.ngrep("build-target=")

    # =================== --help: the commands and the options
    t.runs("./scbi --help")
    for name in commands:
        t.grep(f"^   {name} ")
    t.grep("build-target=")
    t.ngrep("^./scbi --help lists the options")

    # =================== the description of each command
    for name in commands:
        run = t.nruns if name in ("lint", "format", "schema", "ini", "package") else t.runs
        run(f"./scbi {name} --help")
        t.grep(f"^./scbi {name} ")
        t.grep("^Options:$")
        t.grep("^Examples:$")

    # =================== stat in an ini file: not used without module
    t.sh("printf 'stat = short\\n' > .scbi")
    t.runs("./scbi")
    t.grep("^   show ")
    t.ngrep("^host  ")
    t.runs("./scbi --stat:short")
    t.grep("^host  ")
    t.ngrep("^   show ")
    t.runs("./scbi --dry-run lib1")
    t.grep("^host  ")
