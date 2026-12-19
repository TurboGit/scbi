def test(t):
    #  A module built for the host and for the target in a cross build
    #  (hdep: a dependency of hlib for the target, of host@htool for the
    #  host): its dependents read the build id of their side (it was the
    #  one of the last build of the module, whatever the target, so a
    #  second run rebuilt them)

    t.sh("""\
cat > scripts.d/hdep.yaml <<'EOF2'
plugin: hdep
build: echo $TARGET > hdep-target
install: |-
  mkdir -p $PREFIX/share
  copy hdep-target $PREFIX/share
EOF2
cat > scripts.d/htool.yaml <<'EOF2'
plugin: htool
depends:
  - hdep
install: |-
  mkdir -p $PREFIX/bin
  echo tool > $PREFIX/bin/htool
EOF2
cat > scripts.d/hlib.yaml <<'EOF2'
plugin: hlib
depends:
  - hdep
build-depends:
  - host@htool
build: echo built
EOF2
""")

    t.runs('./scbi --deps -W --target=x86_64-w64-mingw32 hlib')
    #  again, sequential or parallel (the build for the host before or
    #  after the one for the target): nothing to build
    for par in ("", " --parallel=3", "", " --parallel=3"):
        t.runs(f'./scbi --deps -W{par} --target=x86_64-w64-mingw32 hlib')
        t.ngrep("trigger:")
        t.ngrep("changed")
        t.grep("End Building hlib")

    #  the build of hdep for the target never at the same time as the run
    #  for the host of htool, which builds hdep for the host (they share
    #  the directory of the module)
    t.runs('cat $(find .root -name x86_64-w64-mingw32-parallel.log)')
    events = {}
    for line in t.output.splitlines():
        w = line.split()
        if len(w) == 3 and w[2] in ("start", "done"):
            events[(w[1], w[2])] = float(w[0])
    hdep = (events[("hdep", "start")], events[("hdep", "done")])
    htool = (events[("htool", "start")], events[("htool", "done")])
    apart = hdep[0] >= htool[1] or htool[0] >= hdep[1]
    t.is_(str(apart), "==", "True")
