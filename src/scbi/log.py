"""Logging (port of scripts.d/2_log: c-log-message, ilog, dlog, elog, clog,
line-sep).

Messages go to the console and to the module report log
``$SCBI_LOGS/$TODAY/$SCBI_TARGET-<module>-report.log`` (one file per
module and day, all its variants; the colors on the console only). As in
Bash the
message is used as a printf format: ``%`` directives (without arguments)
and backslash escapes are interpreted. The "line separator" state is kept
in the file SCBI_LINE_SEP shared with the hook shells (they log with the
Bash runtime functions).
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, TextIO

from scbi.textio import home_text, write_text

COLOR_CODES = {"%B": "CBOLD", "%t": "CTEXT", "%r": "CRED", "%g": "CGREEN", "%b": "CBLUE", "%c": "CCLEAR"}

_ESCAPES = {
    "\\": "\\", "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f",
    "n": "\n", "r": "\r", "t": "\t", "v": "\v", '"': '"', "'": "'", "?": "?",
}


def printf_format(fmt: str, args: tuple[str, ...] = ()) -> str:
    """Bash ``printf FORMAT ARGS...`` (enough of it for log messages).

    Escapes are interpreted; ``%s`` ``%b`` ``%d``... consume the arguments
    (missing ones: empty string or 0); the format is reused while arguments
    remain.
    """
    out: list[str] = []
    args_l = list(args)
    i_arg = 0

    def once() -> None:
        nonlocal i_arg
        i, n = 0, len(fmt)
        while i < n:
            c = fmt[i]
            if c == "\\" and i + 1 < n:
                e = fmt[i + 1]
                if e in _ESCAPES:
                    out.append(_ESCAPES[e])
                    i += 2
                elif e in "01234567":
                    j = i + 1
                    while j < n and j < i + 4 and fmt[j] in "01234567":
                        j += 1
                    out.append(chr(int(fmt[i + 1 : j], 8)))
                    i = j
                elif e == "x":
                    j = i + 2
                    while j < n and j < i + 4 and fmt[j] in "0123456789abcdefABCDEF":
                        j += 1
                    out.append(chr(int(fmt[i + 2 : j], 16)) if j > i + 2 else "\\x")
                    i = j
                else:
                    out.append("\\" + e)
                    i += 2
            elif c == "%" and i + 1 < n:
                if fmt[i + 1] == "%":
                    out.append("%")
                    i += 2
                    continue
                j = i + 1
                while j < n and fmt[j] in "-+ #0123456789.*":
                    j += 1
                if j >= n:
                    out.append(fmt[i:])
                    break
                conv, spec = fmt[j], fmt[i + 1 : j]
                arg = args_l[i_arg] if i_arg < len(args_l) else None
                i_arg += 1
                if conv in "sbq":
                    text = arg or ""
                    if conv == "b":
                        text = printf_format(text.replace("%", "%%"))
                    width = spec.lstrip("-")
                    if width.isdigit():
                        text = text.ljust(int(width)) if spec.startswith("-") else text.rjust(int(width))
                    out.append(text)
                elif conv in "diouxXc":
                    try:
                        v = int(arg or "0")
                    except ValueError:
                        v = 0
                    out.append(("%" + spec + ("d" if conv in "iu" else conv)) % v if conv != "c" else (arg or "")[:1])
                elif conv in "feEgG":
                    try:
                        v = float(arg or "0")
                    except ValueError:
                        v = 0.0
                    out.append(("%" + spec + conv) % v)
                else:
                    out.append(fmt[i : j + 1])
                i = j + 1
            else:
                out.append(c)
                i += 1

    once()
    while i_arg < len(args_l):
        once()
    return "".join(out)


@dataclass
class Logger:
    logs: Path  # SCBI_LOGS
    today: str  # TODAY
    target: str  # SCBI_TARGET
    line_sep_file: Path  # SCBI_LINE_SEP
    quiet: bool = False  # DO_QUIET
    colors: dict[str, str] = field(default_factory=dict)  # CBOLD... -> escape
    #  the streams of the process when the logger is made (not when this
    #  module is imported)
    stdout: TextIO | StatusStream = field(default_factory=lambda: sys.stdout)
    stderr: TextIO | StatusStream = field(default_factory=lambda: sys.stderr)
    #  dlog: written to the terminal when there is one (/dev/tty)
    tty: Callable[[], TextIO | None] | None = None
    clock: Callable[[], float] = time.time
    #  the errors are not reported (a walk whose failures are ignored)
    muted: bool = False
    #  written ~ in the messages
    home: str = ""

    def report(self, module: str) -> Path:
        return self.logs / self.today / f"{self.target}-{module}-report.log"

    def _append(self, module: str, text: str) -> None:
        path = self.report(module)
        try:
            with open(path, "a", encoding="utf-8", newline="\n") as f:
                f.write(text)
        except OSError:
            #  Bash prints an error for a missing log directory and goes on
            print(f"scbi: {path}: No such file or directory", file=self.stderr)

    def _ts(self) -> str:
        return time.strftime("%Y/%m/%d %H:%M:%S", time.localtime(self.clock()))

    def _set_sep(self, value: str) -> None:
        try:
            write_text(self.line_sep_file, value)
        except OSError:
            pass

    def message(self, *words: str, colors: bool = True) -> str:
        """Port of ``c-log-message``: color codes replaced (by nothing
        without ``colors``, for the log files)."""
        msg = home_text(" ".join(words), self.home)
        for code, name in COLOR_CODES.items():
            msg = msg.replace(code, self.colors.get(name, "") if colors else "")
        return msg

    def interrupted(self) -> None:
        """The build interrupted (Ctrl-C): an empty line then the message in
        red, on the console even when quiet, and in the report log of
        build."""
        ts = self._ts()
        self.stdout.write(f"\n{ts} : {self.message('%rbuild has been interrupted%c')}\n")
        self.stdout.flush()
        self._append("build", f"{ts} : build has been interrupted\n")

    def ilog(self, module: str, *words: str, tee: str | None = None) -> None:
        """``tee``: ``ilog ... | tee -a FILE``, the line is also appended
        to FILE (not when FILE is the report log: written once)."""
        ts = self._ts()
        line = printf_format(f"{ts} : {self.message(*words)}\n")
        plain = printf_format(f"{ts} : {self.message(*words, colors=False)}\n")
        if not self.quiet:
            self.stdout.write(line)
            self.stdout.flush()
            if tee and Path(tee) != self.report(module):
                with open(tee, "a", encoding="utf-8", newline="\n") as f:
                    f.write(plain)
        self._append(module, plain)
        self._set_sep("0")

    def ilog_raw(self, module: str, text: str) -> str:
        """A message as given (no color codes, no printf escapes), to the
        console (unless quiet) and the report log; returns the line."""
        line = f"{self._ts()} : {home_text(text, self.home)}\n"
        if not self.quiet:
            self.stdout.write(line)
            self.stdout.flush()
        self._append(module, line)
        self._set_sep("0")
        return line

    def block(self, module: str, lines: list[str]) -> None:
        """Lines as given (no color codes, no printf escapes), to the
        console without time-stamp (a summary: the stamps would all be the
        same), unless quiet, and to the report log with it."""
        ts = self._ts()
        lines = [home_text(line, self.home) for line in lines]
        if not self.quiet:
            self.stdout.write("".join(f"{line}\n" for line in lines))
            self.stdout.flush()
        self._append(module, "".join(f"{ts} : {line}\n" for line in lines))
        self._set_sep("0")

    def dlog(self, module: str, *words: str) -> None:
        ts = self._ts()
        line = printf_format(f"{ts} :   {self.message(*words)}\n")
        out = self.tty() if self.tty else _open_tty()
        if out is not None:
            out.write(line)
            out.flush()
        self._append(module, printf_format(f"{ts} :   {self.message(*words, colors=False)}\n"))
        self._set_sep("0")

    def elog(self, module: str, *words: str) -> None:
        if self.muted:
            return
        ts, msg = self._ts(), self.message(*words)
        c = self.colors
        line = printf_format(
            f"{ts} : %s{module}%s %s(FAILED)%s {msg}\n",
            tuple(x for x in (c.get("CBOLD", "") + c.get("CTEXT", ""), c.get("CCLEAR", ""),
                              c.get("CRED", ""), c.get("CCLEAR", ""))),
        )
        self.stderr.write(line)
        self.stderr.flush()
        self._append(module, printf_format(f"{ts} : {self.message(*words, colors=False)}\n"))
        self._set_sep("0")

    def elog_raw(self, module: str, text: str) -> None:
        """An error message as given (no printf escapes): ``elog`` of a
        message holding paths (a ``%`` or ``\\`` kept as is)."""
        if self.muted:
            return
        c = self.colors
        ts, text = self._ts(), home_text(text, self.home)
        self.stderr.write(f"{ts} : {c.get('CBOLD', '')}{c.get('CTEXT', '')}{module}{c.get('CCLEAR', '')} "
                          f"{c.get('CRED', '')}(FAILED){c.get('CCLEAR', '')} {text}\n")
        self.stderr.flush()
        self._append(module, f"{ts} : {text}\n")
        self._set_sep("0")

    def clog(self, module: str) -> None:
        self._append(module, "\n")

    def line_sep(self) -> None:
        """Port of ``line-sep``: an empty line after some log messages."""
        try:
            sep = self.line_sep_file.read_text()
        except OSError:
            sep = ""
        if sep == "0" and not self.quiet:
            self.stdout.write("\n")
            self.stdout.flush()
        self._set_sep("1")


def _open_tty() -> TextIO | None:
    try:
        fd = os.open("/dev/tty", os.O_WRONLY | os.O_NOCTTY)
    except OSError:
        return None
    return os.fdopen(fd, "w")


# ---------------------------------------------------------------- statistics

def _epoch(date: str, clock: str) -> int | None:
    """``date +%s --date="DATE TIME"`` (local time)."""
    import time

    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return int(time.mktime(time.strptime(f"{date} {clock}", fmt)))
        except ValueError:
            pass
    return None


def log_stat_file(path: Path) -> list[tuple[str, int]]:
    """Port of ``compute-log-stat-file``: (module, duration) of each
    Building ... End Building pair of a report log."""
    result = []
    start = 0
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return result
    for line in lines:
        f = (line.split() + [""] * 6)[:6]
        date, clock, _x, action, _word, mod = f
        if "Building" in action:
            start = _epoch(date, clock) or 0
        elif action == "End" and start != 0:
            end = _epoch(date, clock) or 0
            result.append((mod, end - start))
            start = 0
    return result


def display_log_stat(logs: Path, module: str = "") -> str:
    """Port of ``display-log-stat``: min, average and max build time of
    each module from the report logs, sorted as ``sort`` does."""
    import time

    from scbi.bashcompat import sort_lines

    stats: dict[str, list[int]] = {}
    for path in sorted(Path(logs).rglob(f"*{module}-report.log")):
        for mod, duration in log_stat_file(path):
            stats.setdefault(mod, []).append(duration)

    def hmmss(seconds: int) -> str:
        return time.strftime("%H:%M:%S", time.localtime(seconds))[1:]

    rows = []
    for key, values in stats.items():
        avg = abs(sum(values)) // len(values) * (1 if sum(values) >= 0 else -1)
        rows.append(f"{key:<50} : {hmmss(min(min(values), 999999))}   {hmmss(avg)}   {hmmss(max(max(values), 0))}")
    text = "".join(f"{r}\n" for r in sort_lines(rows))
    return "\nbuild times (min, average, max):\n\n" + text + "\n"


def _hms(seconds: float) -> str:
    s = round(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def display_step_stat(logs: Path, target: str) -> str:
    """The time of the steps of the last run of the driver
    (``<target>-steps.log`` files, scbi.steptime): wall and CPU time per
    step, the share of the steps using many cores and the CPU used."""
    from scbi.steptime import HEAVY_STEPS

    files = sorted(Path(logs).glob(f"*/{target}-steps.log"))
    #  TODAY empty (testsuite): the logs are at the top
    if Path(logs, f"{target}-steps.log").is_file():
        files.append(Path(logs, f"{target}-steps.log"))
    rows: list[list[str]] = []
    for path in files[-2:]:
        try:
            rows += [line.split("\t") for line in path.read_text(errors="replace").splitlines()]
        except OSError:
            pass
    rows = [r for r in rows if len(r) >= 9]
    if not rows:
        return ""
    run = rows[-1][0]
    rows = [r for r in rows if r[0] == run]
    order = ["setup", "config", "build", "install", "tests", "wrapup"]
    wall: dict[str, float] = {}
    cpu: dict[str, float] = {}
    capacity = 0.0
    cpu_known = True
    for r in rows:
        step, w, c, jobs = r[4], float(r[5]), float(r[6]), r[7]
        wall[step] = wall.get(step, 0.0) + w
        cpu[step] = cpu.get(step, 0.0) + max(c, 0.0)
        cpu_known = cpu_known and c >= 0
        try:
            capacity += w * max(int(jobs), 1)
        except ValueError:
            capacity += w
        if step not in order:
            order.append(step)
    total_wall, total_cpu = sum(wall.values()), sum(cpu.values())
    modules = len({(r[2], r[3]) for r in rows})
    out = [f"\nsteps of the last build ({modules} module(s), run {run}):\n",
           f"{'step':<10} {'wall':>9} {'cpu':>9} {'cores used':>11}"]
    for step in [s for s in order if s in wall]:
        used = f"{cpu[step] / wall[step]:.1f}" if wall[step] > 0 and cpu_known else "-"
        out.append(f"{step:<10} {_hms(wall[step]):>9} {_hms(cpu[step]):>9} {used:>11}")
    out.append(f"{'total':<10} {_hms(total_wall):>9} {_hms(total_cpu):>9}")
    heavy = sum(w for s, w in wall.items() if s in HEAVY_STEPS)
    def pct(value: float, total: float) -> str:
        return f"{100 * value / total:.0f}%" if total > 0 else "-"

    out.append("")
    out.append(f"steps using many cores ({', '.join(HEAVY_STEPS)}): {_hms(heavy)}, "
               f"{pct(heavy, total_wall)} of the time")
    out.append(f"other steps: {_hms(total_wall - heavy)}, {pct(total_wall - heavy, total_wall)} of the time")
    if cpu_known:
        out.append(f"CPU used: {pct(total_cpu, capacity)} of SCBI_JOBS cores during the steps")
    return "\n".join(out) + "\n\n"


# ------------------------------------------------------------- progress


class StatusLine:
    """The ``line`` mode of the build progress: a transient last line of
    the terminal, after an empty line. Every write to the console first
    erases them, they are drawn again after a complete line. The text is
    followed by a carriage return so that the output of a sub-process
    writing to the terminal starts on it."""

    #  the progress line, then the empty line before it
    ERASE = "\r\x1b[K\x1b[1A\r\x1b[K"

    def __init__(self, stream: TextIO):
        self.stream = stream
        self.text = ""
        self.shown = False
        #  the cursor is at the start of a line (only then the empty line
        #  and the progress can be drawn and erased)
        self.at_line_start = True
        self.lock = threading.RLock()

    def width(self) -> int:
        return _width(self.stream)

    def erase(self) -> None:
        if self.shown:
            self.stream.write(self.ERASE)
            self.shown = False

    def draw(self) -> None:
        if self.text and not self.shown and self.at_line_start:
            self.stream.write("\n" + self.text[: max(self.width() - 1, 1)] + "\r")
            self.stream.flush()
            self.shown = True

    def set(self, text: str) -> None:
        with self.lock:
            self.erase()
            self.text = text
            self.draw()

    def clear(self) -> None:
        with self.lock:
            self.erase()
            self.text = ""
            self.stream.flush()


class StatusBar:
    """The ``bar`` mode of the build progress: a status bar on the last
    row of the terminal, the output scrolling above it (scroll region),
    with the time elapsed since the start of the build, refreshed by a
    thread (every ``interval`` seconds, the speed of the spinner of a
    parallel build). The terminal being resized (SIGWINCH) sets the
    region again.

    The text is a string, or a function of the frame number (incremented
    on each refresh) for an animated text."""

    #  8-dot braille (the full height of the cell): a gap turning clockwise
    SPINNER = "⣾⣷⣯⣟⡿⢿⣻⣽"
    SPINNER_ASCII = "|/-\\"

    def __init__(self, stream: TextIO, clock: Callable[[], float] = time.monotonic, interval: float = 0.25):
        self.stream = stream
        self.clock = clock
        self.start = clock()
        self.text: str | Callable[[int], str] = ""
        self.frame = 0
        self.at_line_start = True
        self.lock = threading.RLock()
        self.rows = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._old_winch = None
        self.interval = interval

    def width(self) -> int:
        return _width(self.stream)

    def _rows(self) -> int:
        try:
            rows = os.get_terminal_size(self.stream.fileno()).lines
        except (OSError, ValueError, AttributeError):
            rows = 0
        return rows if rows >= 3 else 24

    def spinner(self) -> str:
        """The frames of a spinner: braille ones, ASCII ones when the
        stream cannot write them."""
        try:
            self.SPINNER.encode(getattr(self.stream, "encoding", None) or "ascii")
        except (UnicodeEncodeError, LookupError):
            return self.SPINNER_ASCII
        return self.SPINNER

    def elapsed(self) -> str:
        s = int(self.clock() - self.start)
        h, rest = divmod(s, 3600)
        m, s = divmod(rest, 60)
        return f"{h}h{m:02d}m{s:02d}s" if h else f"{m}m{s:02d}s" if m else f"{s}s"

    def begin(self, timer: bool = True) -> None:
        """Set the scroll region, draw the bar, start the timer."""
        with self.lock:
            self._region()
            self._draw()
        if timer:
            self._thread = threading.Thread(target=self._tick, name="scbi-status-bar", daemon=True)
            self._thread.start()
            try:
                import signal

                self._old_winch = signal.signal(signal.SIGWINCH, lambda *_: self.resize())
            except (ValueError, AttributeError, OSError):
                #  not the main thread, or no SIGWINCH
                self._old_winch = None

    def _region(self) -> None:
        self.rows = self._rows()
        #  a new line keeps the last output line visible above the bar,
        #  the region excludes the last row, the cursor back above it
        self.stream.write(f"\n\x1b7\x1b[1;{self.rows - 1}r\x1b8\x1b[1A")
        self.stream.flush()

    def line(self) -> str:
        """The bar: the whole width of the terminal, the progress on the
        left (cut when too long), the elapsed time on the right (its place
        does not change with the progress text)."""
        width = self.width()
        right = self._right()
        text = self.text(self.frame) if callable(self.text) else self.text
        left = f" {text}" if text else ""
        room = width - len(right)
        if room < 0:
            return right[-width:]
        return left[:room].ljust(room) + right

    def _right(self) -> str:
        return f"  {self.elapsed()} "

    def room(self) -> int:
        """The room of the progress text (the elapsed time on the right,
        with room for one more digit, and the leading space)."""
        return self.width() - len(self._right()) - 2

    def _draw(self) -> None:
        #  the last column written too: the cursor saved and restored around
        #  it, no scrolling (the wrap is deferred)
        text = self.line()
        self.stream.write(f"\x1b7\x1b[{self.rows};1H\x1b[2K\x1b[7m{text}\x1b[0m\x1b8")
        self.stream.flush()

    def _tick(self) -> None:
        while not self._stop.wait(self.interval):
            with self.lock:
                self.frame += 1
                self._draw()

    def resize(self) -> None:
        with self.lock:
            self._region()
            self._draw()

    #  the output scrolls above the bar: nothing to erase or redraw
    def erase(self) -> None:
        pass

    def draw(self) -> None:
        pass

    def set(self, text: str | Callable[[int], str]) -> None:
        with self.lock:
            self.text = text
            self._draw()

    def clear(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        if self._old_winch is not None:
            import signal

            signal.signal(signal.SIGWINCH, self._old_winch)
            self._old_winch = None
        with self.lock:
            #  the region reset, the bar row cleared
            self.stream.write(f"\x1b7\x1b[r\x1b[{self.rows};1H\x1b[2K\x1b8")
            self.stream.flush()


def _width(stream: TextIO) -> int:
    try:
        columns = os.get_terminal_size(stream.fileno()).columns
    except (OSError, ValueError, AttributeError):
        columns = 0
    #  unknown size (some pseudo-terminals report 0)
    return columns if columns >= 20 else 80


class StatusStream:
    """A console stream writing through a StatusLine or a StatusBar."""

    def __init__(self, stream: TextIO, status):
        self._stream = stream
        self._status = status

    def write(self, text: str) -> int:
        if not text:
            return 0
        with self._status.lock:
            self._status.erase()
            n = self._stream.write(text)
            self._status.at_line_start = text.endswith("\n")
            if text.endswith("\n"):
                self._stream.flush()
                self._status.draw()
        return n

    def flush(self) -> None:
        self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


class Status(Protocol):
    """What Progress shows the progress on (StatusLine, StatusBar...)."""

    def set(self, text: str) -> None: ...

    def clear(self) -> None: ...


class Progress:
    """``[n/N] module`` on a StatusLine or a StatusBar while the driver
    builds; does nothing when disabled (not a terminal...)."""

    def __init__(self, status: Status | None = None, total: int = 0):
        self.status = status
        self.total = total
        self.count = 0

    def next(self, name: str) -> None:
        self.count += 1
        self.name = name
        if self.status is None:
            return
        self.total = max(self.total, self.count)
        self.status.set(f"[{self.count}/{self.total}] {name}")

    def step(self, step: str) -> None:
        """The step of the module in progress: ``[n/N] module: step``."""
        name = getattr(self, "name", "")
        #  not the progress lines of the testsuite (one per module)
        if self.status is None or not name or type(self.status).__name__ == "Lines":
            return
        self.status.set(f"[{self.count}/{self.total}] {name}: {step}")

    def close(self) -> None:
        if self.status is not None:
            self.status.clear()
