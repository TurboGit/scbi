def test(t):
    #  --parallel, a cross build: a host@ dependency is a job of its own,
    #  built once for the host (with its dependencies) before the modules
    #  needing it, which only use it (it was built by each of their
    #  workers: rebuilt while another module was using it)

    t.sh("""\
cat > scripts.d/hdep.yaml <<'EOF2'
plugin: hdep
install: |-
  mkdir -p $PREFIX/share
  echo $TARGET > $PREFIX/share/hdep-target
EOF2
cat > scripts.d/htool.yaml <<'EOF2'
plugin: htool
depends:
  - hdep
env:
  - add-to-var PATH $PREFIX/bin
build: echo $TARGET > htool-target
install: |-
  mkdir -p $PREFIX/bin
  copy htool-target $PREFIX/bin
EOF2
for m in ha hb; do cat > scripts.d/$m.yaml <<EOF2
plugin: $m
build-depends:
  - host@htool
build: echo built
EOF2
done
cat > scripts.d/hall.yaml <<'EOF2'
plugin: hall
modules:
  - ha
  - hb
EOF2
""")
    def order(text):
        """The modules in the order of their Building lines (a build for
        the host as host@<module>), the continued ones not repeated."""
        out = []
        for line in text.splitlines():
            if " : Building " in line and "(continued)" not in line:
                w = line.split(" : Building ", 1)[1].split()
                out.append(f"host@{w[0]}" if w[1:4] == ["for", "the", "host"] else w[0])
        return out

    t.runs('./scbi --deps -W --parallel=3 --target=x86_64-w64-mingw32 hall')
    built = order(t.output)
    #  the build for the host first (hdep with it: a run of its own, with
    #  its dependencies), once, then the modules needing it
    t.is_(",".join(built[:3]), "==", "host@htool,hdep,htool")
    t.is_(",".join(sorted(built[3:])), "==", "ha,hb")
    t.grep("parallel build: 3 module(s)")
    t.runs('cat .root/builds/hdep/x86_64-linux-gnu-default/install/share/hdep-target')
    t.diff("""\
x86_64-linux-gnu
""")
    #  the build id of the build for the host recorded for its dependents
    for m in ('ha', 'hb'):
        t.state(f'.root/builds/{m}/x86_64-w64-mingw32-default', 'build-deps')
        t.grep('^htool ')

    #  again: up to date, the build for the host done once

    t.runs('./scbi --deps -W --parallel=3 --target=x86_64-w64-mingw32 hall')
    t.is_(str(t.output.count(" : Building htool [default]")), "==", "1")
    t.ngrep("trigger:.*built")

    #  the build for the host failing: the modules needing it not built

    t.sh("""\
sed -i 's/^build: .*/build: exit 3/' scripts.d/htool.yaml
rm -rf .root/builds/htool .root/builds/ha .root/builds/hb
""")
    t.nruns('./scbi --deps -W --parallel=3 --target=x86_64-w64-mingw32 hall')
    t.grep("htool.*build for the host failed")
    t.ngrep("Building ha ")
    t.ngrep("Building hb ")
