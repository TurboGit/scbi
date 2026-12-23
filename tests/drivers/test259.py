def test(t):
    #  a cross build with several host@ dependencies: each is built by a run
    #  of the driver for the host (with its dependencies). A module already
    #  handled by one of these runs is not handled again by the next ones
    #  (it was checked again by each of them), and a host@ dependency
    #  already handled that way needs no run for the host at all.

    t.sh("""\
cat > scripts.d/hdep.yaml <<'EOF2'
plugin: hdep
install: |-
  mkdir -p $PREFIX/share
  echo $TARGET > $PREFIX/share/hdep-target
EOF2
cat > scripts.d/htool.yaml <<'EOF2'
plugin: htool
env:
  - add-to-var PATH $PREFIX/bin
build: echo $TARGET > htool-target
install: |-
  mkdir -p $PREFIX/bin
  copy htool-target $PREFIX/bin
EOF2
cat > scripts.d/hgen.yaml <<'EOF2'
plugin: hgen
depends:
  - hdep
build-depends:
  - host@htool
build: echo built
EOF2
cat > scripts.d/ha.yaml <<'EOF2'
plugin: ha
build-depends:
  - host@htool
build: echo built
EOF2
cat > scripts.d/hb.yaml <<'EOF2'
plugin: hb
build-depends:
  - host@htool
  - host@hgen
build: echo built
EOF2
cat > scripts.d/hc.yaml <<'EOF2'
plugin: hc
build-depends:
  - host@hdep
build: echo built
EOF2
cat > scripts.d/hall.yaml <<'EOF2'
plugin: hall
depends:
  - ha
  - hb
  - hc
build: echo built
EOF2
""")

    def order(text):
        """The modules in the order of their Building lines (a run for the
        host as host@<module>), the continued ones not repeated."""
        out = []
        for line in text.splitlines():
            if " : Building " in line and "(continued)" not in line:
                w = line.split(" : Building ", 1)[1].split()
                out.append(f"host@{w[0]}" if w[1:4] == ["for", "the", "host"] else w[0])
        return out

    T = '--target=x86_64-w64-mingw32'

    # =================== sequential
    t.runs(f'./scbi --deps -W {T} hall')
    #  htool once (the run for hgen does not handle it again), no run for
    #  the host of hdep (handled by the one of hgen)
    t.is_(",".join(order(t.output)), "==",
          "host@htool,htool,ha,host@hgen,hdep,hgen,hb,hc,hall")
    #  the build ids of the builds for the host recorded for the dependents
    t.state('.root/builds/hb/x86_64-w64-mingw32-default', 'build-deps')
    t.grep("^htool ")
    t.grep("^hgen ")
    t.state('.root/builds/hc/x86_64-w64-mingw32-default', 'build-deps')
    t.grep("^hdep ")
    t.runs('cat .root/builds/hdep/x86_64-linux-gnu-default/install/share/hdep-target')
    t.diff("""\
x86_64-linux-gnu
""")
    #  the file of the modules handled for the host removed at the end
    t.runs('ls -a .root/builds')
    t.ngrep("host-handled")

    # =================== parallel: the same, the runs for the host being
    # jobs of their own
    t.runs(f'./scbi --deps -W --parallel=3 {T} hall')
    built = order(t.output)
    t.is_(built.count("htool"), "==", 1)
    t.is_(built.count("host@hdep"), "==", 0)
    t.is_(built.count("hdep"), "==", 1)
    t.runs('ls -a .root/builds')
    t.ngrep("host-handled")
