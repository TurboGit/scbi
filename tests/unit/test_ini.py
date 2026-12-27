
from scbi.bashenv import ShellVars
from scbi.ini import IniDB

INI_SAMPLES = {
    "sections": """
stat = yes

[sc]
   setup = yes
   config = yes
   build = no

[full]
   update = yes
   force = yes

[common]
   modules = test2
""",
    "multi": """
[lib1]
   modules = lib1
   tests = only
   modules = lib2 lib3
   enable = feat-a
   enable = feat-b
   options = --deps

[stest]
   tests-list = "opt1 opt2"

[common]
   quiet = yes
""",
    "quirks": """
# a comment
   # indented comment
key=value
spaced key = with space
a=b=c
plus = tail+ \n\
empty =
=novalue
[ws ]
x = $HOME/dir
y = ${SCBI_X:-dflt}
z = $(echo sub)
""",
    "no-final-newline": "a = 1\n[s]\nb = 2",
}


def load(tmp_path, text):
    p = tmp_path / "ini"
    p.write_text(text)
    db = IniDB()
    db.load_file(p)
    return db


def test_sections_and_multi_keys(tmp_path):
    db = load(tmp_path, INI_SAMPLES["multi"])
    assert db.db["lib1.modules"] == " lib1  lib2 lib3 "
    assert db.db["lib1.enable"] == " feat-a  feat-b "
    assert db.db["common.quiet"] == " yes"


def test_get_option_precedence(tmp_path):
    db = load(tmp_path, INI_SAMPLES["sections"])
    sv = ShellVars()
    assert db.get_option("sc", "setup", sv) == "yes"
    assert db.get_option("sc", "modules", sv) == "test2"  # from [common]
    assert db.get_option("", "modules", sv) == ""  # common only for a section
    assert db.get_option("sc", "stat", sv) == "yes"  # root value
    assert db.get_option("full", "nothing", sv) == ""


def test_get_option_expansion(tmp_path):
    db = load(tmp_path, INI_SAMPLES["quirks"])
    sv = ShellVars({"HOME": "/home/me"}, {"HOME"})
    assert db.get_option("ws ", "x", sv) == "/home/me/dir"
    assert db.get_option("ws ", "y", sv) == "dflt"
    assert db.get_option("ws ", "z", sv) == "sub"


def test_value_with_equal_sign(tmp_path):
    #  the first "=" ends the key
    db = load(tmp_path, INI_SAMPLES["quirks"] + "options = --jobs=4 --prefix=/x\noptions = -q\n")
    assert db.db["a"] == "b=c"
    assert db.db["ws .options"] == " --jobs=4 --prefix=/x  -q "
    assert "empty" not in db.db and "" not in db.db


def test_last_line_without_newline_ignored(tmp_path):
    db = load(tmp_path, INI_SAMPLES["no-final-newline"])
    assert db.db == {"a": " 1"}


DUMP = r"""
printf '%s' "$1" > ini-under-test
SCBI_INI_DB=()
ini-load-file ini-under-test
for k in "${!SCBI_INI_DB[@]}"; do printf '%s\x1f%s\n' "$k" "${SCBI_INI_DB[$k]}"; done
"""


EXPAND_VALUES = [
    "plain", "a  b   c", "$SCBI_X", "${SCBI_X}", "x${SCBI_X}y", "$SCBI_SP", "a${SCBI_SP}b",
    '"$SCBI_SP"', "'$SCBI_X'", '"a  b"', "~", "~/dir", "x~", "${SCBI_NONE:-dflt}",
    "${SCBI_X%env}", "${SCBI_X#from}", "$SCBI_NONE", '""', "a '' b", "$(echo  one   two)",
    "pre$(printf %s x)post", "\\$SCBI_X", "a\\ b", "*.nomatch", "ini-*", "$HOME/x",
    '"$(echo a  b)"', "a#b", "a #comment",
]


def test_section_list(tmp_path):
    #  the sections in order, the last file defining one; scbi ini leaves
    #  out common and scbi-<sub-command>
    from scbi.tools.ini import sections

    home, local = tmp_path / "home.scbi", tmp_path / "local.scbi"
    home.write_text("jobs = 2\n[common]\njobs = 4\n[aws]\nmodules = c-aws\n[run-it]\nrun = app --x\n")
    local.write_text("[scbi-show]\nstat = no\n[aws]\nmodules = c-aws-tools\n[gnat]\nmodules = p-gnat\n")
    ini = IniDB()
    ini.load_file(home)
    ini.load_file(local)
    assert list(ini.sections) == ["common", "run-it", "scbi-show", "aws", "gnat"]
    assert [(s["name"], s["file"], s["modules"], s["run"]) for s in sections(ini)] == [
        ("run-it", home.as_posix(), "", "app --x"),
        ("aws", local.as_posix(), "c-aws c-aws-tools", ""),
        ("gnat", local.as_posix(), "p-gnat", "")]


#  every key with a value of its own, at the three levels
LEVELS = """
stat = full
update = prefetch
tests = yes
safe = yes
clear-cache = yes
check-deps = trace
jobs = 1
options = -a
enable = f-global
[common]
quiet = no
color = dark
stat = yes
deps = no
jobs = 2
options = -d
enable = f-common
[x.1]
quiet = yes
color = no
stat = no
update = yes
tests = no
safe = no
clear-cache = no
check-deps = error
deps = yes
jobs = 3
run = pwd
options = -n
enable = f-x
[scbi-show]
stat = short
quiet = no
jobs = 4
"""

VARS = ("DO_QUIET", "DO_COLOR", "DO_STAT", "DO_UPDATE", "DO_PREFETCH", "DO_TEST", "DO_CLEAR_CACHE",
        "DO_CHECK_DEPS", "DEPS", "SCBI_JOBS")


def test_levels(tmp_path):
    #  global settings, common, the section of a sub-command, the one of --ini
    from scbi.driver import Driver

    ini = tmp_path / "ini"
    ini.write_text(LEVELS)

    def values(*args, sub=""):
        d = Driver("scbi", {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "SCBI_TESTSUITE": "yes",
                            "SCBI_INI_FILE": str(ini)})
        d.prepare(list(args))
        if sub:
            d.ini_apply_values(f"scbi-{sub}")
        d.set_cmdline()
        features = [k[5:-4] for k in ("SCBI_f_global_SET", "SCBI_f_common_SET", "SCBI_f_x_SET") if d.get(k)]
        return " ".join(d.get(v) for v in VARS), d.ini_options, features

    section = "yes no no yes no no no error yes 3"
    assert values() == ("no no full yes yes yes yes trace no 1", ["--safe", "-a"], ["f_global"])
    assert values("--ini") == ("no dark yes yes yes yes yes trace no 2", ["-a", "--safe", "-d"],
                               ["f_global", "f_common"])
    assert values("--ini=x.1") == (section, ["-a", "-n"], ["f_global", "f_x"])
    assert values(sub="show")[0] == "no dark short yes yes yes yes trace no 4"
    #  the section of --ini first, also with a sub-command (run: scbi shell)
    assert values("--ini=x.1", sub="show")[0] == section
    assert values("--ini=x.1", sub="shell")[0] == section
    #  and the command line before all of them
    for args in (("--stat:short", "--ini=x.1"), ("--ini=x.1", "--stat:short")):
        assert values(*args, sub="show")[0] == section.replace("yes no no", "yes no short", 1)


def test_tests_only(tmp_path):
    #  tests = only runs no other step, unless a section replaces it
    from scbi.driver import Driver

    ini = tmp_path / "ini"
    ini.write_text("tests = only\n[all]\ntests = yes\n[none]\ntests = no\n[only]\ntests = only\n")

    def steps(*args):
        d = Driver("scbi", {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "SCBI_TESTSUITE": "yes",
                            "SCBI_INI_FILE": str(ini)})
        d.prepare(list(args))
        d.set_cmdline()
        return d.get("DO_BUILD"), d.get("DO_TEST")

    assert steps() == steps("--ini=only") == ("no", "yes-only")
    assert steps("--ini=all") == ("yes", "yes")
    assert steps("--ini=none") == ("yes", "no")
    assert steps("--ini=all", "--tests:only") == ("no", "yes-only")
