"""--parallel: the output of the run for the host of a host@ dependency,
the modules it builds printed as blocks of their own."""

from scbi.parallel import Job, Scheduler, Worker, host_boundary

T = "2026/12/19 21:00:00 : "


class _Driver:
    def __init__(self, bdir):
        self.environ = {}
        self.bdir = str(bdir)

    def get(self, name):
        return self.bdir if name == "SCBI_BDIR" else ""


def _scheduler(tmp_path):
    host = Job("host@htool", "htool", "default", "host@htool", host=True)
    other = Job("ha+default+NONE", "ha", "default", "ha")
    s = Scheduler(_Driver(tmp_path), [host, other], 2, 1)
    h, o = Worker(host, None), Worker(other, None)
    s.running = {1: h, 2: o}
    return s, h, o


def _feed(s, w, *lines):
    for line in lines:
        s._line(w, line)


HDEP = (f"{T}Building htool for the host x86_64-linux-gnu",
        f"{T}Building hdep [default] (n/a)",
        f"{T}install completed",
        f"{T}End Building hdep [default] (n/a)",
        "")
HTOOL = (f"{T}Building htool [default] (n/a)",
         f"{T}build starting")


def test_boundaries():
    assert host_boundary(f"{T}Building hdep [default] (n/a)") == "start"
    assert host_boundary(f"{T}Metamodule hall [default] setup") == "start"
    assert host_boundary(f"{T}End Building hdep [default] (n/a)") == "end"
    assert host_boundary(f"{T}End metamodule hall [default] setup") == "end"
    #  the first line of the job stays with the first block
    assert host_boundary(f"{T}Building htool for the host x86_64-linux-gnu") == ""
    assert host_boundary(f"{T}build starting") == ""
    #  --color
    assert host_boundary(f"{T}\x1b[1mBuilding\x1b[0m \x1b[36mhdep\x1b[0m [\x1b[32mdefault\x1b[0m] (n/a)") == "start"


def test_not_live_blocks_after_the_live_one(tmp_path, capsys):
    s, h, o = _scheduler(tmp_path)
    s.live = o
    _feed(s, h, *HDEP, *HTOOL)
    #  the module ended is a block, kept until the live module ends; the
    #  module in progress not yet
    assert s.deferred == [list(HDEP[:4])]
    #  (the empty line between them dropped when it is printed)
    assert h.output == ["", *HTOOL]
    s.end_live(o)
    assert capsys.readouterr().out == "\n" + "\n".join(HDEP[:4]) + "\n\n"


def test_not_live_no_live_module(tmp_path, capsys):
    s, h, _ = _scheduler(tmp_path)
    _feed(s, h, *HDEP)
    #  printed when the module ends, not at the end of the run
    assert capsys.readouterr().out == "\n".join(HDEP[:4]) + "\n\n"
    assert h.output == [""]


def test_continued_header_of_the_module_in_progress(tmp_path, capsys):
    s, h, o = _scheduler(tmp_path)
    s.go_live(h)
    _feed(s, h, *HDEP, *HTOOL)
    #  waiting for a build slot held by another module: paused
    h.waiting = 1.0
    o.slot = True
    s.hand_over()
    assert s.live is o and h.paused
    capsys.readouterr()
    _feed(s, h, f"{T}build completed", f"{T}End Building htool [default] (n/a)")
    [block] = s.deferred
    #  the header repeated is the one of htool, not the first line of the job
    assert block[0].endswith(" : Building htool [default] (n/a) (continued)")
    assert block[1:] == [f"{T}build completed", f"{T}End Building htool [default] (n/a)"]
    assert not h.paused
