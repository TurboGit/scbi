"""scbi replay: rerun a step of a module from its replay file
(``$TVDIR/logs/<step>.cmd``, written when the step runs an interpreted
command hook), see scbi.steps.replay."""

from __future__ import annotations

import sys

from scbi.bashcompat import words
from scbi.steps import replay

USAGE = """
SCBI-REPLAY {version}

{argv0} replay [options] <step>.cmd

Reruns a step of a module (config, build, install...) from its replay
file, without the driver going through the whole build again: to find why
a step fails, or to try a change.

The replay file is written by each step in the logs directory of the
module: <step>.cmd. It holds the directory, the environment and the
commands of the step, and can be edited. When a step fails the build
displays the replay command to use.

Options:

   -h | --help             this help message
   -v | --version          display driver & plug-ins versions
      | --trace            display each command before running it
      | --script[:inline]  display a Bash script running the step by hand
                           (environment, commands), run nothing; inline:
                           on a single line, in a sub-shell

Examples:

   {argv0} replay --trace <logs>/build.cmd
   {argv0} replay --script <logs>/build.cmd > step.sh"""


def main(driver, args: list[str]) -> int:
    argv = words(" ".join(args))
    if driver.get("DO_HELP") == "yes" or "-h" in argv or "--help" in argv:
        print(USAGE.format(version=driver.get("SCBI_VERSION"), argv0=driver.prog))
        return 0
    trace = "--trace" in argv
    files = [a for a in argv if not a.startswith("-")]
    if len(files) != 1:
        sys.stderr.write("scbi replay: one replay file expected\n")
        return 1
    try:
        if "--script" in argv or "--script:inline" in argv:
            from scbi.steps.replayscript import ScriptError, script

            try:
                sys.stdout.write(script(replay.load(files[0]), inline="--script:inline" in argv))
            except ScriptError as e:
                sys.stderr.write(driver.home_text(f"scbi replay: {e}\n"))
                return 1
            return 0
        return replay.replay(files[0], trace=trace)
    except (OSError, ValueError, KeyError) as e:
        sys.stderr.write(driver.home_text(f"scbi replay: {e}\n"))
        return 1
