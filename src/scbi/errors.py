"""Exceptions shared by the driver modules."""


class Exit(Exception):
    """Stop the driver with an exit status."""

    def __init__(self, status: int):
        super().__init__(status)
        self.status = status


class NotImplementedYet(Exception):
    """A feature of the Bash driver not ported yet."""


def strerror(e: OSError) -> str:
    """The message of an OS error as the C library gives it for its errno
    (``No such file or directory``...): the same on every OS (the message
    of a Windows error is ``The system cannot find the file specified``),
    else its text."""
    import os

    if e.errno:
        return os.strerror(e.errno)
    return e.strerror or str(e)
