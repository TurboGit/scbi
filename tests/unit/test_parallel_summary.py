"""The summary of a parallel build: within 80 columns but the timeline."""

from scbi.parallel import summary_lines


def test_eight_at_a_time():
    total = 2537.0
    shares = {1: 4, 2: 6, 3: 5, 4: 7, 5: 9, 6: 12, 7: 21, 8: 36}
    running = {n: total * p / 100 for n, p in shares.items()}
    assert summary_lines(total, 212, 8, running, 312, 220, 4,
                         "/home/u/b/.logs/x86_64-linux-gnu-parallel.log", "/home/u") == [
        "parallel build: 212 modules in 0:42:17, 8 at a time",
        "  on average 6.1 modules running",
        "  modules running    1    2    3    4    5    6    7    8",
        "  share of time     4%   6%   5%   7%   9%  12%  21%  36%",
        "  free place, no module ready: 0:05:12 (12%)",
        "  build and tests waiting for a build slot (SCBI_BUILD_SLOTS=4): 0:03:40",
        "  timeline: $HOME/b/.logs/x86_64-linux-gnu-parallel.log",
    ]


def test_sixteen_at_a_time():
    #  12 counts per row; a count never reached: -
    running = {n: 100.0 for n in range(1, 16)}
    lines = summary_lines(1500.0, 212, 16, running, 0, 0, 4, None)
    assert lines[2:6] == [
        "  modules running    1    2    3    4    5    6    7    8    9   10   11   12",
        "  share of time     7%   7%   7%   7%   7%   7%   7%   7%   7%   7%   7%   7%",
        "  modules running   13   14   15   16",
        "  share of time     7%   7%   7%    -",
    ]
    assert not any("timeline" in line for line in lines)
    assert max(len(line) for line in lines) <= 80


def test_widths_and_timeline():
    #  every line but the timeline within 80 columns (with SCBI_BUILD_SLOTS
    #  and the times large); the timeline not under $HOME kept
    for width in (2, 3, 8, 12, 13, 24, 64):
        running = {n: 3600.0 * 99 for n in range(1, width + 1)}
        lines = summary_lines(3600.0 * 99 * width, 9999, width, running, 3600.0 * 99, 3600.0 * 99, 128,
                              "/var/b/x86_64-linux-gnu-parallel.log", "/home/u")
        assert max(len(line) for line in lines[:-1]) <= 80, width
        assert lines[-1] == "  timeline: /var/b/x86_64-linux-gnu-parallel.log"


def test_one_module_nothing_run():
    lines = summary_lines(0.0, 1, 2, {}, 0, 0, 1, None)
    assert lines == [
        "parallel build: 1 module in 0:00:00, 2 at a time",
        "  modules running    1    2",
        "  share of time      -    -",
        "  free place, no module ready: 0:00:00 (0%)",
        "  build and tests waiting for a build slot (SCBI_BUILD_SLOTS=1): 0:00:00",
    ]
