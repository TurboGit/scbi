"""``scbi replay --script``: a replay file (scbi.steps.replay) as a Bash
script to run the step by hand.

The script sets the environment of the hook, its parameters, the plug-in
variables and the driver variables, defines the plug-in functions it
calls, goes to the directory of the hook, then runs the hook body
translated from the command language (scbi.hooks.cmdlang) to Bash, with
its control flow. What is known when the script is generated (variant,
target, cross, enabled(), build-type(), version(), the value built-ins
with known arguments...) is resolved to its value; what depends on the
state when the script runs (file tests, command status, ok(), the
variables set by the hook) stays Bash.

This module only writes text: the driver runs no Bash.
"""

from __future__ import annotations

import re
import shlex
import sys

from scbi.hooks import cmdlang, sandbox
from scbi.hooks.builtins import TIMESTAMP_FORMAT
from scbi.hooks.cmdlang import FUNCTIONS, AndOr, Assign, For, If, Pipeline, Simple, State, Word, Write
from scbi.hooks.evaluate import GuardContext
from scbi.hooks.expand import ExpandError, _split_if, expand
from scbi.plugin import expr
from scbi.plugin.model import BUILTINS
from scbi.steps import replay

#  check-versions and the version comparisons of conditions
_VERSIONS_HELPER = """\
_scbi_check_versions()
{
    #  $1 OP $2 (= == != < <= > >=), versions compared as sort -V
    local a=$1 op=$2 b=$3 first
    first=$(printf '%s\\n%s\\n' "$a" "$b" | sort -V | head -n1)
    case $op in
        =|==) [[ $a == "$b" ]] ;;
        !=) [[ $a != "$b" ]] ;;
        '<') [[ $a != "$b" && $first == "$a" ]] ;;
        '<=') [[ $first == "$a" ]] ;;
        '>') [[ $a != "$b" && $first == "$b" ]] ;;
        '>=') [[ $first == "$b" ]] ;;
        *) return 2 ;;
    esac
}
"""

#  COMMAND ARG...: the command run with the argument following each
#  --scbi-g expanded as the interpreter does an unquoted variable: one
#  word (no word splitting, IFS empty), a glob pattern; after --scbi-G
#  the matches of a pattern between --scbi-glob and --scbi-end (delete
#  skips the directories they match)
_GLOB_HELPER = r"""_scbi_glob()
{
    local _scbi_a _scbi_c= _scbi_argv=() _scbi_m IFS=
    for _scbi_a in "$@"; do
        if [[ -z $_scbi_c && ( $_scbi_a == --scbi-g || $_scbi_a == --scbi-G ) ]]; then
            _scbi_c=$_scbi_a
            continue
        fi
        if [[ -z $_scbi_c ]]; then
            _scbi_argv+=("$_scbi_a")
        elif [[ $_scbi_c == --scbi-G && $_scbi_a == *[*?[]* ]]; then
            _scbi_m=($_scbi_a)
            _scbi_argv+=(--scbi-glob "${_scbi_m[@]}" --scbi-end)
        else
            _scbi_m=($_scbi_a)
            _scbi_argv+=("${_scbi_m[@]}")
        fi
        _scbi_c=
    done
    IFS=$' \t\n'
    "${_scbi_argv[@]}"
}
"""

#  log LEVEL MESSAGE: the message indented by 2 x LEVEL spaces (as the
#  interpreter does without the driver: no time-stamp)
_LOG_HELPER = r"""_scbi_log()
{
    local level=$1
    shift
    if ! [[ $level =~ ^[0-9]+$ ]] || (( level < 1 )); then
        echo "log: level must be an integer >= 1" >&2
        return 1
    fi
    printf '%*s%s\n' $(( 2 * level )) '' "$*"
}
"""

#  Windows: realpath -m of a path in the form of MSYS2 (cygpath -u: /d/x
#  for D:/x and D:\x; a relative path is kept), by its path as for PATH
_REALPATH_HELPER = """\
_scbi_realpath()
{
    realpath -m -- "$(/usr/bin/cygpath -u -- "$1")"
}
"""

#  delete: rm -fr only in the sandbox ($SCBI_BDIR), as the built-in (a
#  refusal stops the hook: exit)
_DELETE_HELPER = """\
_scbi_delete()
{
    #  [-r] PATH...: rm -f (rm -fr with -r), only when each path is in the
    #  sandbox, a directory only with -r (skipped when matched by a glob
    #  pattern: the paths between --scbi-glob and --scbi-end)
    local bdir=@SANDBOX@ prefix=@PREFIX@ sandbox p name real r ok opt=-f globbed=no
    local reals=() roots=()
    if [[ $1 == -r ]]; then
        opt=-fr
        shift
    fi
    [[ -n $bdir ]] || { echo "delete: no sandbox, nothing deleted" >&2; exit 1; }
    sandbox=$(realpath -m -- "$bdir") || return 1
    roots=("$sandbox")
    [[ -z $prefix ]] || roots+=("$(realpath -m -- "$prefix")")
    for p in "$@"; do
        case $p in
            --scbi-glob) globbed=yes; continue;;
            --scbi-end) globbed=no; continue;;
        esac
        name=$(basename -- "$p")
        if [[ $name == . || $name == .. ]]; then
            real=$(realpath -m -- "$p")
        else
            real=$(realpath -m -- "$(dirname -- "$p")")/$name
        fi
        ok=no
        for r in "${roots[@]}"; do [[ $real != "$r"/* ]] || ok=yes; done
        if [[ $ok == no ]]; then
            echo "delete: '$p' ($real) is not in the sandbox $sandbox, nothing deleted" >&2
            exit 1
        fi
        if [[ $opt == -f && -d $real && ! -L $real ]]; then
            [[ $globbed == no ]] || continue
            echo "delete: '$p' is a directory (use delete-tree), nothing deleted" >&2
            exit 1
        fi
        reals+=("$real")
    done
    [[ ${#reals[@]} -eq 0 ]] || rm $opt -- "${reals[@]}"
}
"""

#  make-dir: mkdir -p only when each directory (its real location) is in
#  the sandbox ($SCBI_BDIR, the install prefix), as the built-in (a refusal
#  stops the hook: exit)
_MAKE_DIR_HELPER = """\
_scbi_make_dir()
{
    local bdir=@SANDBOX@ prefix=@PREFIX@ sandbox p real r ok
    local roots=()
    [[ -n $bdir ]] || { echo "make-dir: no sandbox, nothing created" >&2; exit 1; }
    [[ $# -gt 0 ]] || { echo "make-dir: missing operand" >&2; return 1; }
    sandbox=$(realpath -m -- "$bdir") || return 1
    roots=("$sandbox")
    [[ -z $prefix ]] || roots+=("$(realpath -m -- "$prefix")")
    for p in "$@"; do
        [[ $p != -* ]] || { echo "make-dir: no option supported: $p" >&2; return 1; }
        real=$(realpath -m -- "$p") || return 1
        ok=no
        for r in "${roots[@]}"; do [[ $real != "$r"/* && $real != "$r" ]] || ok=yes; done
        if [[ $ok == no ]]; then
            echo "make-dir: '$p' ($real) is not in the sandbox $sandbox, nothing created" >&2
            exit 1
        fi
    done
    mkdir -p -- "$@"
}
"""

#  move: mv only when each source and the destination (their directory
#  real, then their name) are in the sandbox ($SCBI_BDIR, the install
#  prefix), as the built-in (a refusal stops the hook: exit)
_MOVE_HELPER = """\
_scbi_move()
{
    local bdir=@SANDBOX@ prefix=@PREFIX@ sandbox p real r ok dest
    local roots=()
    [[ -n $bdir ]] || { echo "move: no sandbox, nothing moved" >&2; exit 1; }
    for p in "$@"; do [[ $p != -* ]] || { echo "move: no option supported: $p" >&2; return 1; }; done
    [[ $# -ge 2 ]] || { echo "move: SRC and DEST expected" >&2; return 1; }
    sandbox=$(realpath -m -- "$bdir") || return 1
    roots=("$sandbox")
    [[ -z $prefix ]] || roots+=("$(realpath -m -- "$prefix")")
    dest=${!#}
    if [[ $# -gt 2 && ! -d $dest ]]; then
        echo "move: target '$dest' is not a directory, nothing moved" >&2
        exit 1
    fi
    for p in "$@"; do
        p=${p%/}
        real=$(realpath -m -- "$(dirname -- "$p")")/$(basename -- "$p") || return 1
        ok=no
        for r in "${roots[@]}"; do [[ $real != "$r"/* ]] || ok=yes; done
        if [[ $ok == no ]]; then
            echo "move: '$p' ($real) is not in the sandbox $sandbox, nothing moved" >&2
            exit 1
        fi
    done
    mv -- "$@"
}
"""

#  format-line: the lines of the files with their words laid out by the
#  format (%s specs only, %% a literal %), as the built-in
_FORMAT_LINE_HELPER = r"""_scbi_format_line()
{
    local fmt=$1 lit= f line out s i k m n spec='^%-?[0-9]*([.][0-9]+)?s'
    local lits=() specs=() words=()
    for f in "$@"; do
        [[ $f != -* ]] || { echo "format-line: no option supported: $f" >&2; return 1; }
    done
    [[ $# -ge 2 ]] || { echo "format-line: FORMAT and FILE expected" >&2; return 1; }
    shift
    while [[ -n $fmt ]]; do
        if [[ $fmt == %%* ]]; then
            lit+=%
            fmt=${fmt:2}
        elif [[ $fmt =~ $spec ]]; then
            lits+=("$lit")
            lit=
            specs+=("${BASH_REMATCH[0]}")
            fmt=${fmt:${#BASH_REMATCH[0]}}
        elif [[ $fmt == %* ]]; then
            echo "format-line: unsupported conversion in the format" >&2
            return 1
        else
            lit+=${fmt:0:1}
            fmt=${fmt:1}
        fi
    done
    lits+=("$lit")
    for f in "$@"; do
        [[ -f $f && -r $f ]] || { echo "format-line: $f: cannot be read, nothing printed" >&2; return 1; }
    done
    n=${#specs[@]}
    for f in "$@"; do
        while IFS= read -r line || [[ -n $line ]]; do
            IFS=$' \t\n' read -ra words <<< "$line"
            m=${#words[@]}
            if [[ $m -eq 0 ]]; then
                echo
                continue
            fi
            k=$(( m < n ? m : n ))
            out=${lits[0]}
            for (( i = 0; i < k; i++ )); do
                printf -v s "${specs[i]}" "${words[i]}"
                out+=$s
                if (( i < k - 1 || m >= n )); then
                    out+=${lits[i + 1]}
                fi
            done
            if (( m > n )); then
                [[ -z $out ]] || out+=" "
                out+="${words[*]:n}"
            fi
            out=${out%"${out##*[!$' \t']}"}
            printf '%s\n' "$out"
        done < "$f"
    done
}
"""

#  link-dir: ln -sfn only when the target (its real location) is a
#  directory in the sandbox ($SCBI_BDIR, the install prefix) or the
#  module's sources (a developer's checkout, read only) and the link
#  (its directory real, then its name) in the sandbox, as the built-in (a
#  refusal stops the hook: exit); an existing file or directory is an error
_LINK_DIR_HELPER = """\
_scbi_link_dir()
{
    local bdir=@SANDBOX@ prefix=@PREFIX@ sources=@SOURCES@ sandbox target link name lreal treal r ok
    local roots=()
    [[ -n $bdir ]] || { echo "link-dir: no sandbox, nothing linked" >&2; exit 1; }
    for r in "$@"; do [[ $r != -* ]] || { echo "link-dir: no option supported" >&2; return 1; }; done
    [[ $# -ge 2 ]] || { echo "link-dir: TARGET and LINK expected" >&2; return 1; }
    sandbox=$(realpath -m -- "$bdir") || return 1
    roots=("$sandbox")
    [[ -z $prefix ]] || roots+=("$(realpath -m -- "$prefix")")
    link=${!#}
    if [[ $# -gt 2 || $link == */ || $link == . || $link == .. || $link == */. || $link == */.. ]]; then
        _scbi_link_into "$bdir" "$sources" "${roots[@]}" -- "$@"
        return
    fi
    target=$1 link=${2%/}
    name=${link##*/}
    if [[ -z $name || $name == . || $name == .. ]]; then
        echo "link-dir: '$2' is not a link name, nothing linked" >&2
        exit 1
    fi
    if [[ $link == */* ]]; then lreal=$(realpath -m -- "${link%/*}/")/$name; else lreal=$PWD/$name; fi
    ok=no
    for r in "${roots[@]}"; do [[ $lreal != "$r"/* ]] || ok=yes; done
    if [[ $ok == no ]]; then
        echo "link-dir: '$2' ($lreal) is not in the sandbox $sandbox, nothing linked" >&2
        exit 1
    fi
    if [[ $target == /* ]]; then treal=$(realpath -m -- "$target"); else treal=$(realpath -m -- "${lreal%/*}/$target"); fi
    [[ -z $sources ]] || roots+=("$sources")
    ok=no
    for r in "${roots[@]}"; do [[ $treal != "$r"/* && $treal != "$r" ]] || ok=yes; done
    if [[ $ok == no ]]; then
        echo "link-dir: '$target' ($treal) is not in the sandbox $sandbox, nothing linked" >&2
        exit 1
    fi
    [[ -d $treal ]] || { echo "link-dir: '$target' ($treal) is not a directory, nothing linked" >&2; return 1; }
    if [[ ! -L $lreal && -d $lreal ]]; then
        echo "link-dir: '$2' exists and is a directory, nothing linked" >&2
        return 1
    elif [[ ! -L $lreal && -e $lreal ]]; then
        echo "link-dir: '$2' exists and is a file, nothing linked" >&2
        return 1
    fi
    ln -sfn -- "$target" "$lreal"
}

#  link-dir TARGET... DIR: a link in DIR named as each target (a file or
#  a directory), as ln -sfn TARGET... DIR; all the paths checked first
_scbi_link_into()
{
    local bdir=$1 sources=$2 dest dreal target name treal lreal r ok status=0
    local roots=() todo=()
    shift 2
    while [[ $1 != -- ]]; do roots+=("$1"); shift; done
    shift
    dest=${!#}
    dreal=$(realpath -m -- "$dest")
    ok=no
    for r in "${roots[@]}"; do [[ $dreal != "$r"/* && $dreal != "$r" ]] || ok=yes; done
    if [[ $ok == no ]]; then
        echo "link-dir: '$dest' ($dreal) is not in the sandbox ${roots[0]}, nothing linked" >&2
        exit 1
    fi
    [[ -z $sources ]] || roots+=("$sources")
    while [[ $# -gt 1 ]]; do
        target=$1
        shift
        name=${target%/}
        name=${name##*/}
        if [[ -z $name || $name == . || $name == .. ]]; then
            echo "link-dir: '$target' does not give a link name, nothing linked" >&2
            exit 1
        fi
        if [[ $target == /* ]]; then treal=$(realpath -m -- "$target"); else treal=$(realpath -m -- "$dreal/$target"); fi
        ok=no
        for r in "${roots[@]}"; do [[ $treal != "$r"/* && $treal != "$r" ]] || ok=yes; done
        if [[ $ok == no ]]; then
            echo "link-dir: '$target' ($treal) is not in the sandbox ${roots[0]}, nothing linked" >&2
            exit 1
        fi
        todo+=("$target")
    done
    [[ -d $dreal ]] || { echo "link-dir: '$dest' ($dreal) is not a directory, nothing linked" >&2; return 1; }
    for target in "${todo[@]}"; do
        name=${target%/}
        name=${name##*/}
        lreal=$dreal/$name
        if [[ $target == /* ]]; then treal=$(realpath -m -- "$target"); else treal=$(realpath -m -- "$dreal/$target"); fi
        if [[ ! -e $treal ]]; then
            echo "link-dir: '$target' ($treal) does not exist, not linked" >&2
            status=1
        elif [[ ! -L $lreal && -d $lreal ]]; then
            echo "link-dir: '${dest%/}/$name' exists and is a directory, '$target' not linked" >&2
            status=1
        elif [[ ! -L $lreal && -e $lreal ]]; then
            echo "link-dir: '${dest%/}/$name' exists and is a file, '$target' not linked" >&2
            status=1
        else
            ln -sfn -- "$target" "$lreal" || status=1
        fi
    done
    return $status
}
"""

#  copy: cp -r only when the sources (symbolic links resolved) are in the
#  sandbox ($SCBI_BDIR, the install prefix), the module's sources or the
#  plug-ins directory ($SCBI_PLUGINS) and the destination in the sandbox, as the built-in (a
#  refusal stops the hook: exit)
_COPY_HELPER = """\
_scbi_copy()
{
    local bdir=@SANDBOX@ prefix=@PREFIX@ plugins=@PLUGINS@ sources=@SOURCES@ sandbox p real r ok n=0
    local roots=() src_roots=()
    [[ -n $bdir ]] || { echo "copy: no sandbox, nothing copied" >&2; exit 1; }
    sandbox=$(realpath -m -- "$bdir") || return 1
    roots=("$sandbox")
    [[ -z $prefix ]] || roots+=("$(realpath -m -- "$prefix")")
    src_roots=("${roots[@]}")
    [[ -z $sources ]] || src_roots+=("$sources")
    [[ -z $plugins ]] || src_roots+=("$(realpath -m -- "$plugins")")
    for p in "$@"; do
        n=$((n + 1))
        real=$(realpath -m -- "$p") || return 1
        ok=no
        if [[ $n -lt $# ]]; then
            for r in "${src_roots[@]}"; do [[ $real != "$r"/* && $real != "$r" ]] || ok=yes; done
        else
            for r in "${roots[@]}"; do [[ $real != "$r"/* && $real != "$r" ]] || ok=yes; done
        fi
        if [[ $ok == no ]]; then
            if [[ $n -lt $# && -n $plugins ]]; then
                echo "copy: '$p' ($real) is not in the sandbox $sandbox or the plug-ins directory ${src_roots[-1]}, nothing copied" >&2
            else
                echo "copy: '$p' ($real) is not in the sandbox $sandbox, nothing copied" >&2
            fi
            exit 1
        fi
    done
    cp -r -- "$@"
}
"""

#  sync-tree: rsync -a only when the sources and the destination (symbolic
#  links resolved) are in the sandbox ($SCBI_BDIR, the install prefix), the
#  sources also in the module's sources, not
#  --delete on one of them, as the built-in (a refusal stops the hook: exit)
_SYNC_HELPER = """\
_scbi_sync_tree()
{
    local bdir=@SANDBOX@ prefix=@PREFIX@ sources=@SOURCES@ sandbox p real r ok n=0 delete=no
    local roots=() src_roots=() opts=() paths=()
    [[ -n $bdir ]] || { echo "sync-tree: no sandbox, nothing synchronized" >&2; exit 1; }
    sandbox=$(realpath -m -- "$bdir") || return 1
    roots=("$sandbox")
    [[ -z $prefix ]] || roots+=("$(realpath -m -- "$prefix")")
    src_roots=("${roots[@]}")
    [[ -z $sources ]] || src_roots+=("$sources")
    for p in "$@"; do
        case $p in
            --delete) delete=yes; opts+=("$p");;
            --exclude=*) opts+=("$p");;
            -?*) echo "sync-tree: unknown option: $p (--delete, --exclude=PATTERN)" >&2; return 1;;
            *) paths+=("$p");;
        esac
    done
    if [[ ${#paths[@]} -lt 2 ]]; then
        echo "sync-tree: missing destination" >&2
        return 1
    fi
    if [[ $delete == yes && ${#paths[@]} -gt 2 ]]; then
        echo "sync-tree: --delete with one source only" >&2
        return 1
    fi
    for p in "${paths[@]}"; do
        n=$((n + 1))
        real=$(realpath -m -- "$p") || return 1
        ok=no
        if [[ $n -lt ${#paths[@]} ]]; then
            for r in "${src_roots[@]}"; do [[ $real != "$r"/* && $real != "$r" ]] || ok=yes; done
        else
            for r in "${roots[@]}"; do [[ $real != "$r"/* && $real != "$r" ]] || ok=yes; done
        fi
        if [[ $ok == no ]]; then
            echo "sync-tree: '$p' ($real) is not in the sandbox $sandbox, nothing synchronized" >&2
            exit 1
        fi
        if [[ $n -eq ${#paths[@]} && $delete == yes ]]; then
            for r in "${roots[@]}"; do
                if [[ $real == "$r" ]]; then
                    echo "sync-tree: --delete on '$p' ($real), the sandbox or the install prefix itself, nothing synchronized" >&2
                    exit 1
                fi
            done
        fi
    done
    rsync -a "${opts[@]}" -- "${paths[@]}"
}
"""

#  edit-file SCRIPT FILE [DEST]: sed -i, or sed > DEST, only when FILE (also in
#  the module's sources or the plug-ins directory with DEST) and DEST are in the sandbox, as the
#  built-in (a refusal stops the hook: exit)
_EDIT_FILE_HELPER = """\
_scbi_edit_file()
{
    local bdir=@SANDBOX@ prefix=@PREFIX@ plugins=@PLUGINS@ sources=@SOURCES@ sandbox real r ok
    local roots=() src_roots=()
    if [[ $# -ne 2 && $# -ne 3 ]]; then
        echo "edit-file: SCRIPT FILE [DEST] expected" >&2
        return 1
    fi
    [[ -n $bdir ]] || { echo "edit-file: no sandbox, nothing edited" >&2; exit 1; }
    sandbox=$(realpath -m -- "$bdir") || return 1
    roots=("$sandbox")
    [[ -z $prefix ]] || roots+=("$(realpath -m -- "$prefix")")
    src_roots=("${roots[@]}")
    [[ $# -eq 2 || -z $sources ]] || src_roots+=("$sources")
    [[ $# -eq 2 || -z $plugins ]] || src_roots+=("$(realpath -m -- "$plugins")")
    real=$(realpath -m -- "$2") || return 1
    ok=no
    for r in "${src_roots[@]}"; do [[ $real != "$r"/* ]] || ok=yes; done
    [[ $ok == yes ]] || { echo "edit-file: '$2' ($real) is not in the sandbox $sandbox, nothing edited" >&2; exit 1; }
    if [[ $# -eq 3 ]]; then
        real=$(realpath -m -- "$3") || return 1
        ok=no
        for r in "${roots[@]}"; do [[ $real != "$r"/* ]] || ok=yes; done
        [[ $ok == yes ]] || { echo "edit-file: '$3' ($real) is not in the sandbox $sandbox, nothing edited" >&2; exit 1; }
        sed -e "$1" -- "$2" > "$3"
    else
        sed -i -e "$1" -- "$2"
    fi
}
"""

#  conditions on the state when the script runs
_FILE_TESTS = {"exists": "-e", "is-dir": "-d", "is-file": "-f", "is-link": "-L"}
_DYNAMIC_CALLS = set(_FILE_TESTS) | {"empty", "ok"}
_WALK_CALLS = {"depends-kind", "is-meta", "is-aggregate", "is-aggregated"}
_SPECIAL = set(";&()<>|`\\'\"{} \t")


class ScriptError(Exception):
    """A construct which cannot be written as a script."""


def _ref_name(ref: str) -> str:
    """The name of the variable of ``$NAME`` / ``${NAME...}``; ``${1}``,
    ``${#NAME}``... are refused (as by the interpreter)."""
    m = re.match(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)", ref)
    if m is None:
        raise ScriptError(f"unsupported expansion {ref}")
    return m.group(1)


def q(value: str) -> str:
    return shlex.quote(value)


class _Translator:
    def __init__(self, r: replay.Replay):
        self.r = r
        self.ctx = replay.context(r)
        self.ctx.locals = {k: (" ".join(v) if isinstance(v, list) else v) for k, v in r.variables.items()}
        #  variables set by the hook (or a function): their value is only
        #  known when the script runs
        self.dynamic: set[str] = set()
        #  variables holding a list (Bash arrays)
        self.lists: set[str] = {k for k, v in r.variables.items() if isinstance(v, list)}
        self.helpers: set[str] = set()
        self.called: set[str] = set()
        self.in_function = False
        #  --script:inline: the commands on one line
        self.inline = False

    # ------------------------------------------------------------ static

    def runner(self) -> cmdlang.Runner:
        return replay.runner(self.r, self.ctx)

    def state(self) -> State:
        return State(dict(self.r.variables), dict(self.r.environment), self.r.cwd, lambda t: None,
                     lambda t: None)

    def is_static_var(self, name: str) -> bool:
        """A variable whose value is known when the script is generated:
        a hook parameter, a plug-in variable, a driver variable (SCBI_*),
        not set by the hook. Its value is written in the script."""
        r = self.r
        if name in self.dynamic:
            return False
        return name in r.params or name in r.variables or name in r.driver or name.startswith("SCBI_")

    def static_value(self, ref: str) -> str:
        """The value of a reference to a static variable ($V, ${V%x}...)."""
        try:
            return expand(ref, self.ctx)
        except ExpandError as e:
            raise ScriptError(str(e)) from None

    def uses_dynamic(self, text: str) -> bool:
        for m in re.finditer(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)", text):
            if m.group(1) in self.dynamic:
                return True
        return "$?" in text

    # ------------------------------------------------------------- words

    def word(self, w: Word) -> str:
        """A word of a command: Bash text."""
        if len(w.parts) == 1 and w.parts[0][1] == "":
            text = w.parts[0][0]
            m = re.fullmatch(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", text)
            if m and self.is_static_var(m.group(1)) and isinstance(self.r.variables.get(m.group(1)), list):
                #  a plug-in variable holding a list: its elements
                return " ".join(q(v) for v in self.r.variables[m.group(1)])
            if m and m.group(1) in self.lists:
                return f'"${{{m.group(1)}[@]}}"'
            m = re.fullmatch(r"\$\((.*)\)", text, re.DOTALL)
            if m and _balanced(m.group(1)):
                return self.substitution(m.group(1), quoted=False)
        out = []
        for text, quote in w.parts:
            if quote == "'":
                out.append(q(text) if text else "''")
            elif quote == '"':
                out.append('"' + self.inner(text, quoted=True) + '"')
            else:
                out.append(self.inner(text, quoted=False))
        return "".join(out)

    def inner(self, text: str, quoted: bool) -> str:
        """Text of a word part: variables and $(...) translated, literal
        characters escaped."""
        out, i, n = [], 0, len(text)
        while i < n:
            c = text[i]
            if c == "$" and text.startswith("$(", i):
                j = _closing(text, i + 1)
                inner = text[i + 2 : j]
                #  in a larger word: one word (a list joined with spaces)
                out.append(self.dq(inner) if quoted else '"' + self.dq(inner) + '"')
                i = j + 1
                continue
            if c == "$":
                m = re.compile(r"\$(?:\{[^}]*\}|[A-Za-z_][A-Za-z0-9_]*)").match(text, i)
                if m:
                    ref = m.group(0)
                    name = _ref_name(ref)
                    if self.is_static_var(name):
                        value = self.static_value(ref)
                        out.append(re.sub(r'(["$`\\])', r"\\\1", value) if quoted else q(value) if value else "")
                        i = m.end()
                        continue
                    if ref.startswith("${") and "$" in ref[2:]:
                        #  a variable of the hook with a pattern using known
                        #  variables: their values, quoted (literal)
                        ref = "${" + re.sub(
                            r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?",
                            lambda v: ('"' + re.sub(r'(["$`\\])', r"\\\1", self.static_value(v.group(0))) + '"')
                            if self.is_static_var(v.group(1)) else v.group(0), ref[2:])
                    if name in self.lists and ref in (f"${name}", f"${{{name}}}"):
                        ref = f"${{{name}[*]}}"
                    out.append(ref if quoted else f'"{ref}"')
                    i = m.end()
                    continue
            if quoted:
                out.append("\\" + c if c in '"`\\' else c)
            else:
                out.append("\\" + c if c in _SPECIAL else c)
            i += 1
        return "".join(out)

    def dq(self, inner: str) -> str:
        """``$(f args)`` as text inside double quotes."""
        sub = self.substitution(inner, quoted=True)
        if len(sub) >= 2 and sub[0] == '"' and sub[-1] == '"':
            return sub[1:-1]
        #  a value quoted by shlex: its text escaped for double quotes
        value = shlex.split(sub)[0] if sub else ""
        return re.sub(r'(["$`\\])', r"\\\1", value)

    def substitution(self, inner: str, quoted: bool) -> str:
        """``$(f args)`` of a word: Bash text (a value, ``$(...)`` or an
        array expansion)."""
        words = inner.split(None, 1)
        name = words[0] if words else ""
        rest = words[1] if len(words) > 1 else ""
        if name == "config-options":
            opts = self.r.config_options
            return q(" ".join(opts)) if quoted else " ".join(q(o) for o in opts)
        if name not in FUNCTIONS and name not in BUILTINS:
            raise ScriptError(f"unknown function $({name} ...)")
        if name in ("all-modules", "hook-output", "function-output"):
            raise ScriptError(f"{name} is not available in a replay")
        if name == "timestamp":
            #  the time when the replay runs (not when it is written)
            if not rest.strip():
                return f'"$(date {q("+" + TIMESTAMP_FORMAT)})"'
            return ('"$(_f="$(echo ' + self.words_of(rest) + ')"; _f=${_f#+}; '
                    f'date "+${{_f:-{TIMESTAMP_FORMAT}}}")"')
        if not self.uses_dynamic(inner) and name not in ("output", "output-words", "status"):
            value = self.static_function(name, inner)
            if isinstance(value, list):
                return " ".join(q(v) for v in value) if not quoted else q(" ".join(value))
            return q(value)
        if name in ("output", "output-words"):
            cmd = self.command_line(rest)
            return f'"$({cmd})"' if name == "output" or quoted else f"$({cmd})"
        if name == "status":
            return '"$?"'
        if name == "command-path":
            return f'"$(command -v {self.words_of(rest)})"'
        if name in ("basename", "dirname"):
            return f'"$({name} {self.words_of(rest)})"'
        if name == "replace":
            ws = self.words_of(rest).split(" ")
            if len(ws) not in (2, 3):
                raise ScriptError(f"$({inner}): a value, the characters and their replacements expected")
            tr = f"-d {ws[1]}" if len(ws) == 2 or ws[2] in ("''", '""') else f"{ws[1]} {ws[2]}"
            return f'"$(printf %s {ws[0]} | tr {tr})"'
        if name in ("uppercase", "lowercase"):
            tr = "'[:lower:]' '[:upper:]'" if name == "uppercase" else "'[:upper:]' '[:lower:]'"
            return f'"$(echo {self.words_of(rest)} | tr {tr})"'
        if name == "calc":
            #  Bash arithmetic, the words not globbed (*), the leading zeros
            #  of the numbers removed (decimal, not octal)
            return ('"$(set -f; _e="$(echo ' + self.words_of(rest) + ')"; '
                    "_e=$(printf %s \"$_e\" | sed -E 's/(^|[^0-9])0+([0-9])/\\1\\2/g'); "
                    'echo $((_e)))"')
        if name == "format":
            return f'"$(printf {self.words_of(rest)})"'
        raise ScriptError(f"$({inner}): arguments only known when the hook runs")

    def static_function(self, name: str, inner: str):
        """The value of a function with known arguments (as the hook
        would compute it)."""
        try:
            if name in FUNCTIONS:
                words = tuple(w for w in cmdlang.tokenize(inner, 0) if isinstance(w, Word))
                return self.runner().function(name, Assign(0, "", False, words, inner), self.state())
            return expand(f"$({inner})", self.ctx)
        except (ExpandError, cmdlang.CmdSyntaxError) as e:
            raise ScriptError(f"$({inner}): {e}") from None

    def words_of(self, text: str) -> str:
        words = [w for w in cmdlang.tokenize(text, 0) if isinstance(w, Word)]
        return " ".join(self.word(w) for w in words)

    def command_line(self, text: str) -> str:
        body = cmdlang.parse(text, 0)
        if len(body) != 1 or not isinstance(body[0], AndOr):
            raise ScriptError(f"not a command line: {text!r}")
        return self.and_or(body[0])

    # ---------------------------------------------------------- commands

    def simple(self, cmd: Simple) -> str:
        words = [self.word(w) for w in cmd.words]
        #  the assignments before the command (NAME=value cmd ...)
        n_env = 0
        while n_env < len(cmd.words) and cmd.words[n_env].parts and cmd.words[n_env].parts[0][1] == "" \
                and cmdlang._ENV_WORD.match(cmd.words[n_env].parts[0][0]):
            n_env += 1
        first = cmdlang._word_text(cmd.words[0]) if cmd.words else ""
        if first in ("return", "exit"):
            words[0] = "return" if self.in_function and first == "return" else "exit"
        elif first == "copy":
            self.helpers.add("copy")
            words[0] = "_scbi_copy"
        elif first == "make-dir":
            self.helpers.add("make-dir")
            words[0] = "_scbi_make_dir"
        elif first == "link-dir":
            self.helpers.add("link-dir")
            words[0] = "_scbi_link_dir"
        elif first == "move":
            self.helpers.add("move")
            words[0] = "_scbi_move"
        elif first == "format-line":
            self.helpers.add("format-line")
            words[0] = "_scbi_format_line"
        elif first == "source-refs":
            #  the lines known now: the records are not read by a script
            text = " ".join(t for w in cmd.words[1:] for t, quote in w.parts if quote != "'")
            if self.uses_dynamic(text) or "$(" in text:
                raise ScriptError("source-refs of a module known only when the hook runs is not available")
            lines: list[str] = []
            state = self.state()
            state.out = lines.append
            if self.runner().simple(Simple(cmd.words, ()), state, 0) != 0:
                raise ScriptError("source-refs: error")
            words = ["printf", "%s", q("".join(lines))]
            return " ".join(words) + self.redirects(cmd)
        elif first == "sync-tree":
            self.helpers.add("sync")
            words[0] = "_scbi_sync_tree"
        elif first == "edit-file":
            self.helpers.add("edit-file")
            words[0] = "_scbi_edit_file"
        elif first in ("delete", "delete-tree"):
            self.helpers.add("delete")
            words[0] = "_scbi_delete" + (" -r" if first == "delete-tree" else "")
            #  the paths of a glob pattern between --scbi-glob and
            #  --scbi-end: delete skips the directories they match (an
            #  unquoted variable: by _scbi_glob, if its value is a pattern)
            for k, w in enumerate(cmd.words[1:], 1):
                if any(quote == "" and cmdlang._GLOB.search(text) for text, quote in w.parts) \
                        and not self.globbed_var(w):
                    words[k] = f"--scbi-glob {words[k]} --scbi-end"
        elif first == "log":
            self.helpers.add("log")
            words[0] = "_scbi_log"
        elif first == "check-versions":
            self.helpers.add("versions")
            words[0] = "_scbi_check_versions"
        elif first in self.r.functions:
            self.called.add(first)
        #  unquoted variables or $(...) in an argument: a glob pattern, not
        #  split (as the interpreter does), by _scbi_glob
        flagged = [k for k, w in enumerate(cmd.words) if k > n_env and self.globbed_var(w)]
        if first not in ("return", "exit") and flagged:
            self.helpers.add("glob")
            for k in flagged:
                words[k] = ("--scbi-G " if first == "delete" else "--scbi-g ") + (words[k] or "''")
            words[n_env] = "_scbi_glob " + words[n_env]
        return " ".join(words) + self.redirects(cmd)

    def redirects(self, cmd: Simple) -> str:
        return "".join(f" {r.op}" + (f" {self.word(r.target)}" if r.target is not None else "")
                       for r in cmd.redirects)

    def globbed_var(self, w: Word) -> bool:
        """A word with an unquoted variable or $(...) expanded by the
        interpreter as a glob pattern (not a whole-word list or function,
        given as several words)."""
        unquoted = [text for text, quote in w.parts if quote == ""]
        if not any(self.may_glob(text) for text in unquoted):
            return False
        if len(w.parts) == 1 and w.parts[0][1] == "":
            text = w.parts[0][0]
            m = re.fullmatch(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", text)
            if m and ((self.is_static_var(m.group(1)) and isinstance(self.r.variables.get(m.group(1)), list))
                      or m.group(1) in self.lists):
                return False
            m = re.fullmatch(r"\$\((.*)\)", text, re.DOTALL)
            if m and _balanced(m.group(1)):
                return False
        return True

    def may_glob(self, text: str) -> bool:
        """An unquoted word part whose value may hold a glob pattern: a
        variable set by the hook, a $(...) known when the hook runs, a
        known value with *, ? or [."""
        i = 0
        while (i := text.find("$", i)) >= 0:
            if text.startswith("$(", i):
                j = _closing(text, i + 1)
                inner = text[i + 2 : j]
                name = (inner.split(None, 1) or [""])[0]
                if self.uses_dynamic(inner) or name in ("output", "output-words", "status"):
                    return True
                try:
                    value = self.static_function(name, inner) if name != "config-options" else ""
                except ScriptError:
                    return True
                if cmdlang._GLOB.search(" ".join(value) if isinstance(value, list) else value):
                    return True
                i = j + 1
                continue
            m = re.compile(r"\$(?:\{[^}]*\}|[A-Za-z_][A-Za-z0-9_]*)").match(text, i)
            if m:
                name = _ref_name(m.group(0))
                if not self.is_static_var(name) or cmdlang._GLOB.search(self.static_value(m.group(0))):
                    return True
                i = m.end()
                continue
            i += 1
        return False

    def pipeline(self, p: Pipeline) -> str:
        return " | ".join(self.simple(c) for c in p.commands)

    def and_or(self, s: AndOr) -> str:
        out = self.pipeline(s.first)
        for op, p in s.rest:
            out += f" {op} {self.pipeline(p)}"
        return out

    def assign(self, s: Assign, ind: str) -> list[str]:
        if s.append:
            #  NAME += value: the value in a temporary array, appended
            import dataclasses

            tmp = "_SCBI_ADD"
            lines = self.assign(dataclasses.replace(s, name=tmp, export=False, append=False), ind)
            add = f'"${{{tmp}[@]}}"' if tmp in self.lists else f'${{{tmp}:+"${tmp}"}}'
            name = s.name
            cur = f'${{{name}[@]+"${{{name}[@]}}"}}' if name in self.lists else f'${{{name}:+"${name}"}}'
            lines.append(f"{ind}{name}=({cur} {add})")
            self.lists.add(name)
            self.dynamic.add(name)
            if s.export:
                lines += [ind + ln for ln in self.export_list(name)]
            return lines
        name, export = s.name, "export " if s.export else ""
        first = cmdlang._word_text(s.words[0]) if s.words else ""
        quoted = s.words and any(qt for _, qt in s.words[0].parts)
        lines: list[str] = []
        if (first in FUNCTIONS or first in BUILTINS) and not quoted:
            rest = s.text.strip()[len(first):].strip()
            if first == "config-options":
                lines.append(f"{name}=(" + " ".join(q(o) for o in self.r.config_options) + ")")
                self.lists.add(name)
            elif first == "output":
                lines.append(f"{name}=$({self.command_line(rest)})")
                self.lists.discard(name)
            elif first == "output-words":
                lines.append(f"{name}=($({self.command_line(rest)}))")
                self.lists.add(name)
            elif first == "status":
                lines.append(f"{name}=$?")
                self.lists.discard(name)
            elif first == "if":
                lines += self.assign_if(name, rest, ind)
            elif not self.uses_dynamic(rest) and first not in ("all-modules", "hook-output", "function-output", "timestamp"):
                value = self.static_function(first, s.text.strip())
                if isinstance(value, list):
                    lines.append(f"{name}=(" + " ".join(q(v) for v in value) + ")")
                    self.lists.add(name)
                else:
                    lines.append(f"{name}={q(value)}")
                    self.lists.discard(name)
            else:
                lines.append(f"{name}={self.substitution(s.text.strip(), quoted=True)}")
                self.lists.discard(name)
        else:
            words = [self.word(w) for w in s.words]
            whole_list = len(s.words) == 1 and re.fullmatch(r'"\$\{\w+\[@\]\}"', words[0] or "")
            if len(words) > 1 or whole_list:
                lines.append(f"{name}=(" + " ".join(words) + ")")
                self.lists.add(name)
            else:
                lines.append(f"{name}={words[0] if words else ''}")
                self.lists.discard(name)
        self.dynamic.add(name)
        if export:
            lines += self.export_list(name) if name in self.lists else [f"export {name}"]
        return [ind + ln for ln in lines]

    def export_list(self, name: str) -> list[str]:
        """``export NAME`` of a list: bash does not export arrays, the
        variable becomes its words separated by blanks (as the value the
        interpreter gives to the environment)."""
        self.lists.discard(name)
        return [f'_SCBI_EXP="${{{name}[*]}}"', f"unset {name}", f'export {name}="$_SCBI_EXP"']

    def assign_if(self, name: str, text: str, ind: str) -> list[str]:
        cond, then, other = _split_if("if " + text, text)
        self.lists.add(name)
        return [f"if {self.condition(cond)}; then",
                f"    {name}=({self.words_of(then)})",
                "else",
                f"    {name}=({self.words_of(other)})",
                "fi"]

    # -------------------------------------------------------- conditions

    def condition(self, text: str) -> str:
        try:
            node = expr.parse(text)
        except expr.ExprError as e:
            raise ScriptError(str(e)) from None
        return self.cond(node)

    def is_static(self, node) -> bool:
        if isinstance(node, expr.BoolOp):
            return all(self.is_static(i) for i in node.items)
        if isinstance(node, expr.Not):
            return self.is_static(node.expr)
        if isinstance(node, expr.Cmp):
            return self.is_static(node.left) and self.is_static(node.right)
        if isinstance(node, expr.Var):
            return node.name != "status"
        if isinstance(node, expr.Lit):
            return not self.uses_dynamic(node.value)
        if isinstance(node, expr.Call):
            if node.name in _WALK_CALLS:
                raise ScriptError(f"{node.name}() is not available in a replay")
            return node.name not in _DYNAMIC_CALLS and not self.uses_dynamic(node.arg)
        return True  # on <discriminants>

    def cond(self, node) -> str:
        if self.is_static(node):
            value = expr.evaluate_node(node, GuardContext(self.ctx))
            return "true" if value else "false"
        if isinstance(node, expr.BoolOp):
            sep = " && " if node.op == "and" else " || "
            return "{ " + sep.join(self.cond(i) for i in node.items) + "; }"
        if isinstance(node, expr.Not):
            return "! " + self.cond(node.expr)
        if isinstance(node, expr.Cmp):
            left, right = self.operand(node.left), self.operand(node.right)
            if node.op == "=~":
                return f"[[ {left} =~ $(printf '%s' {right}) ]]"
            if node.op in ("==", "!="):
                return f"[[ {left} {node.op} {right} ]]"
            self.helpers.add("versions")
            return f"_scbi_check_versions {left} {q(node.op)} {right}"
        if isinstance(node, expr.Var):  # status
            return '[[ "$?" != 0 ]]'
        if isinstance(node, expr.Lit):
            return f"[[ -n {self.operand(node)} ]]"
        if isinstance(node, expr.Call):
            arg = self.operand(expr.Lit(node.arg))
            if node.name in _FILE_TESTS:
                return f"[[ {_FILE_TESTS[node.name]} {arg} ]]"
            if node.name == "empty":
                return f"[[ -z {arg} ]]"
            if node.name == "ok":
                return "{ " + self.command_line(node.arg) + "; } > /dev/null"
        raise ScriptError(f"cannot translate the condition {node}")

    def operand(self, node) -> str:
        if isinstance(node, expr.Var):
            if node.name == "status":
                return '"$?"'
            return q(str(GuardContext(self.ctx).variable(node.name)))
        if isinstance(node, expr.Lit):
            if not self.uses_dynamic(node.value):
                return q(expand(node.value, self.ctx))
            return '"' + self.inner(node.value, quoted=True) + '"'
        if isinstance(node, expr.Call) and self.is_static(node):
            value = GuardContext(self.ctx).function(node.name, expand(node.arg, self.ctx))
            return q(("true" if value else "false") if isinstance(value, bool) else str(value))
        raise ScriptError(f"cannot translate the operand {node}")

    # -------------------------------------------------------------- body

    def body(self, steps: tuple, depth: int, whole: bool = False) -> list[str]:
        """The Bash lines of steps; whole: the body of the hook or of a
        plug-in function."""
        ind = "    " * depth
        out: list[str] = []
        #  a step ending with a non-zero status stops the hook (or the
        #  plug-in function), as in the interpreter; the status of the
        #  last step of the whole body is its status anyway
        guard = " || return $?" if self.in_function else " || exit $?"
        for k, s in enumerate(steps):
            stop = "" if whole and k == len(steps) - 1 else guard
            if isinstance(s, AndOr):
                out.append(ind + self.and_or(s) + stop)
            elif isinstance(s, Assign):
                lines = self.assign(s, ind)
                #  NAME=$(...): the status of the command
                if lines and "$(" in lines[0] and "\n" not in lines[0]:
                    lines[0] += stop
                out += lines
            elif isinstance(s, If):
                for k, (cond, body) in enumerate(s.branches):
                    c = self.condition(cond)
                    #  resolved when generated: the condition as a comment
                    note = f"  # {cond}" if c in ("true", "false") and not self.inline else ""
                    out.append(f"{ind}{'if' if k == 0 else 'elif'} {c}; then{note}")
                    out += self.body(body, depth + 1) or [ind + "    :"]
                if s.orelse is not None:
                    out.append(ind + "else")
                    out += self.body(s.orelse, depth + 1) or [ind + "    :"]
                out.append(ind + "fi")
            elif isinstance(s, For):
                words = " ".join(self.word(w) for w in s.words)
                for name in s.names:
                    self.dynamic.add(name)
                    self.lists.discard(name)
                if len(s.names) == 1:
                    out.append(f"{ind}for {s.name} in {words}; do")
                    out += self.body(s.body, depth + 1) or [ind + "    :"]
                    out.append(ind + "done")
                else:
                    #  for A B in ...: the words taken by groups
                    n = len(s.names)
                    out.append(f"{ind}set -- {words}")
                    out.append(f"{ind}while (( $# > 0 )); do")
                    out += [f"{ind}    {name}=${{{k + 1}-}}" for k, name in enumerate(s.names)]
                    out.append(f"{ind}    shift {n} 2> /dev/null || set --")
                    out += self.body(s.body, depth + 1)
                    out.append(ind + "done")
            elif isinstance(s, Write) and self.inline:
                #  on one line: printf of the lines (no here-document)
                op = ">>" if s.append else ">"
                lines = s.text.rstrip("\n").split("\n")
                if s.raw:
                    args = " ".join(q(ln) for ln in lines)
                else:
                    args = " ".join('"' + self.heredoc_text(ln).replace('"', '\\"') + '"' for ln in lines)
                out.append(f"{ind}printf '%s\\n' {args} {op} {self.word(s.path)}{stop}")
            elif isinstance(s, Write):
                op = ">>" if s.append else ">"
                text = s.text if s.raw else self.heredoc_text(s.text)
                delim = "SCBI_EOF"
                while delim in text:
                    delim += "_"
                quoted_delim = f"'{delim}'" if s.raw else delim
                out.append(
                    f"{ind}cat {op} {self.word(s.path)} <<{quoted_delim}{stop}"
                )
                out += text.rstrip("\n").split("\n") + [delim]
            else:
                raise ScriptError(f"unsupported step {s!r}")
        return out

    def heredoc_text(self, text: str) -> str:
        """An expanded write block: $VAR as in a here-document, $(f ...)
        translated, \\$ \\` \\\\ kept (here-document escapes)."""
        out, i = [], 0
        while i < len(text):
            if text.startswith("\\", i) and i + 1 < len(text):
                out.append(text[i : i + 2])
                i += 2
                continue
            if text.startswith("$(", i):
                j = _closing(text, i + 1)
                out.append(self.dq(text[i + 2 : j]))
                i = j + 1
                continue
            m = re.compile(r"\$(?:\{[^}]*\}|[A-Za-z_][A-Za-z0-9_]*)").match(text, i)
            if m and self.is_static_var(_ref_name(m.group(0))):
                out.append(re.sub(r"([$`\\])", r"\\\1", self.static_value(m.group(0))))
                i = m.end()
                continue
            out.append(text[i])
            i += 1
        return "".join(out)

    # -------------------------------------------------------------- main

    @staticmethod
    def _sandboxed(helper: str, r) -> list[str]:
        """The lines of a helper with the sandbox ($SCBI_BDIR), the
        install prefix ($SCBI_PREFIX), the plug-ins directory
        ($SCBI_PLUGINS) and the module's sources (sandbox.source_root) of
        the replayed step."""
        def get(name: str) -> str:
            return r.driver.get(name) or r.environment.get(name, "")

        text = helper.replace("@SANDBOX@", q(get("SCBI_BDIR"))).replace("@PREFIX@", q(get("SCBI_PREFIX")))
        text = text.replace("@PLUGINS@", q(get("SCBI_PLUGINS")))
        sources = sandbox.source_root({"SCBI_BDIR": get("SCBI_BDIR")}, r.module)
        if sys.platform == "win32" and sources:
            #  a root used as is (a real path): in the form of MSYS2
            text = text.replace("@SOURCES@", f'"$(_scbi_realpath {q(sources)})"')
        text = text.replace("@SOURCES@", q(sources))
        if sys.platform == "win32":
            #  the paths of the driver (D:/x, D:\\x) and the ones given
            #  to the built-ins in the form of MSYS2 (/d/x) before realpath
            #  -m, which keeps D:/x: the comparisons are on one form
            text = text.replace("realpath -m -- ", "_scbi_realpath ")
        return text.rstrip("\n").split("\n")

    def script(self) -> str:
        r = self.r
        body = self.body(cmdlang.parse(r.run, r.line), 0, whole=True)
        functions: list[str] = []
        done: set[str] = set()
        while self.called - done:
            fname = min(self.called - done)
            done.add(fname)
            f = r.functions[fname]
            params = list(f.get("params") or ())
            saved, self.in_function = self.in_function, True
            saved_dynamic = set(self.dynamic)
            self.dynamic |= set(params)
            fbody = self.body(cmdlang.parse(f.get("run") or "", int(f.get("line") or 1)), 1, whole=True)
            self.dynamic, self.in_function = saved_dynamic, saved
            functions += [f"{fname}()", "{"]
            functions += [f"    local {p}=${k + 1}" for k, p in enumerate(params)]
            functions += (fbody or ["    :"]) + ["}", ""]

        env = {k: v for k, v in sorted(r.environment.items()) if _exported(k)}
        helpers: list[str] = []
        if "glob" in self.helpers:
            helpers += _GLOB_HELPER.rstrip("\n").split("\n")
        if "versions" in self.helpers:
            helpers += _VERSIONS_HELPER.rstrip("\n").split("\n")
        if "log" in self.helpers:
            helpers += _LOG_HELPER.rstrip("\n").split("\n")
        if "copy" in self.helpers:
            helpers += self._sandboxed(_COPY_HELPER, r)
        if "make-dir" in self.helpers:
            helpers += self._sandboxed(_MAKE_DIR_HELPER, r)
        if "link-dir" in self.helpers:
            helpers += self._sandboxed(_LINK_DIR_HELPER, r)
        if "move" in self.helpers:
            helpers += self._sandboxed(_MOVE_HELPER, r)
        if "format-line" in self.helpers:
            helpers += _FORMAT_LINE_HELPER.rstrip("\n").split("\n")
        if "delete" in self.helpers:
            helpers += self._sandboxed(_DELETE_HELPER, r)
        if "sync" in self.helpers:
            helpers += self._sandboxed(_SYNC_HELPER, r)
        if "edit-file" in self.helpers:
            helpers += self._sandboxed(_EDIT_FILE_HELPER, r)
        if any("_scbi_realpath " in h for h in helpers):
            helpers = _REALPATH_HELPER.rstrip("\n").split("\n") + helpers
        if self.inline:
            parts = [f"cd {q(r.cwd)} || exit 1"]
            if env:
                parts.append("export " + " ".join(f"{k}={q(v)}" for k, v in env.items()))
                parts += _windows_path(env)
            return "( " + _one_line(parts + helpers + functions + body) + " )\n"

        head = ["#!/bin/bash", "",
                f"#  {r.module} [{r.variant}] {r.hook}: the {r.function} hook of",
                f"#  {r.plugin_file}, line {r.line}",
                "#  (generated by scbi replay --script)", "",
                "#  Environment of the hook"]
        head += [f"export {k}={q(v)}" for k, v in env.items()]
        head += _windows_path(env)
        head.append("")
        if helpers:
            head += helpers + [""]
        if functions:
            head += ["#  Plug-in functions", ""] + functions
        head += [f"cd {q(r.cwd)} || exit 1", ""]
        return "\n".join(head + body) + "\n"


#  not written in the script: the variables of the user's terminal and
#  of the driver (the driver variables used by the hook are replaced by
#  their values)
_TERMINAL = frozenset(("DISPLAY", "CDPATH", "LOGNAME", "LANG", "HOME", "SHELL", "TERM", "USER", "color", "root"))


def _windows_path(env: dict[str, str]) -> list[str]:
    """Windows (a Windows Python): the PATH of the hook (Windows form, ;
    separated) converted for bash of MSYS2."""
    if sys.platform != "win32" or "PATH" not in env:
        return []
    #  cygpath by its path: PATH cannot be searched before
    return ['PATH=$(/usr/bin/cygpath -u -p "$PATH")']


def _exported(name: str) -> bool:
    """A variable of the hook environment exported by the script."""
    return name not in _TERMINAL and not name.startswith(("SCBI_", "DO_"))


def _one_line(lines: list[str]) -> str:
    """Bash lines joined on one line: comments and blank lines dropped,
    ``;`` between the commands but after the keywords opening a block."""
    out = ""
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        if out:
            prev = out.rstrip()
            last = prev.rsplit("; ", 1)[-1]
            opening = (prev.endswith((" then", " do", " in", ";;", "{", ";", "&&", "||", "|", " else"))
                       or last in ("then", "do", "else")
                       or re.fullmatch(r"[A-Za-z_][\w-]*\(\)", last) is not None)
            out = prev + (" " if opening else "; ")
        out += s
    return out


def _closing(text: str, open_paren: int) -> int:
    depth, j = 0, open_paren
    while j < len(text):
        if text[j] == "(":
            depth += 1
        elif text[j] == ")":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    raise ScriptError(f"unterminated $( in {text!r}")


def _balanced(text: str) -> bool:
    depth = 0
    for c in text:
        depth += c == "("
        depth -= c == ")"
        if depth < 0:
            return False
    return depth == 0


def script(r: replay.Replay, inline: bool = False) -> str:
    """The Bash script of the replay file ``r``; ``inline``: a single
    line running the commands in a sub-shell."""
    tr = _Translator(r)
    tr.inline = inline
    return tr.script()
