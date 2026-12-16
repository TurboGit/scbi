"""--parallel on Windows (a Windows Python): what POSIX gives the parallel
build (scbi.parallel) made with the Win32 API.

- the build slots: a named semaphore of N tokens (the FIFO of POSIX);
- the locks of the workers: LockFileEx on the lock file (flock), released
  when the file is closed or the process ends;
- the output of the workers: a thread per worker reading its pipe (select
  only handles the sockets on Windows);
- a worker killed with its processes (taskkill /T: make, ninja...).

Imported on Windows only.
"""

from __future__ import annotations

import contextlib
import ctypes
import msvcrt
import os
import queue
import subprocess
import threading
import uuid
from ctypes import wintypes
from typing import Any

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]

_k32.CreateSemaphoreW.argtypes = [wintypes.LPVOID, wintypes.LONG, wintypes.LONG, wintypes.LPCWSTR]
_k32.CreateSemaphoreW.restype = wintypes.HANDLE
_k32.OpenSemaphoreW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_k32.OpenSemaphoreW.restype = wintypes.HANDLE
_k32.ReleaseSemaphore.argtypes = [wintypes.HANDLE, wintypes.LONG, wintypes.LPVOID]
_k32.ReleaseSemaphore.restype = wintypes.BOOL
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k32.WaitForSingleObject.restype = wintypes.DWORD
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.restype = wintypes.BOOL

SYNCHRONIZE = 0x00100000
SEMAPHORE_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102
#  a wait in steps: Ctrl-C (KeyboardInterrupt) handled between them
_WAIT_STEP_MS = 200


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]


_k32.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                            ctypes.POINTER(_OVERLAPPED)]
_k32.LockFileEx.restype = wintypes.BOOL
_k32.UnlockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                              ctypes.POINTER(_OVERLAPPED)]
_k32.UnlockFileEx.restype = wintypes.BOOL
LOCKFILE_EXCLUSIVE_LOCK = 0x2


def _error(what: str) -> OSError:
    code = ctypes.get_last_error()
    return OSError(code, f"{what}: {ctypes.FormatError(code)}")  # type: ignore[attr-defined]


# ------------------------------------------------------------- the locks


@contextlib.contextmanager
def file_lock(path: str):
    """An exclusive lock on ``path`` (its first byte), waiting for it."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        handle = msvcrt.get_osfhandle(fd)
        ov = _OVERLAPPED()
        if not _k32.LockFileEx(handle, LOCKFILE_EXCLUSIVE_LOCK, 0, 1, 0, ctypes.byref(ov)):
            raise _error(f"lock {path}")
        try:
            yield
        finally:
            _k32.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(_OVERLAPPED()))
    finally:
        os.close(fd)


# ------------------------------------------------------- the build slots


class SemSlots:
    """The build slots of the main process: a named semaphore of ``n``
    tokens; ``value`` names it for the workers (acquire)."""

    def __init__(self, tmp: str, n: int):
        self.value = f"Local\\scbi-slots-{os.getpid()}-{uuid.uuid4().hex}"
        self.handle = _k32.CreateSemaphoreW(None, n, n, self.value)
        if not self.handle:
            raise _error("CreateSemaphore")

    def give_back(self) -> None:
        """The token of a worker ended holding it (killed)."""
        _k32.ReleaseSemaphore(self.handle, 1, None)

    def close(self) -> None:
        _k32.CloseHandle(self.handle)


def acquire(value: str) -> Any:
    """A token of the semaphore named ``value``, waiting for it; the
    handle to give to release."""
    handle = _k32.OpenSemaphoreW(SYNCHRONIZE | SEMAPHORE_MODIFY_STATE, False, value)
    if not handle:
        raise _error(f"OpenSemaphore {value}")
    try:
        while True:
            rc = _k32.WaitForSingleObject(handle, _WAIT_STEP_MS)
            if rc == WAIT_OBJECT_0:
                return handle
            if rc != WAIT_TIMEOUT:
                raise _error("WaitForSingleObject")
    except BaseException:
        _k32.CloseHandle(handle)
        raise


def release(handle: Any) -> None:
    try:
        _k32.ReleaseSemaphore(handle, 1, None)
    finally:
        _k32.CloseHandle(handle)


# --------------------------------------------- the output of the workers


class ThreadReader:
    """The output of the workers: a thread per worker reads its pipe, the
    chunks (empty at the end) are given in order by poll."""

    def __init__(self):
        self.queue: queue.Queue = queue.Queue()

    def register(self, w) -> None:
        fd = w.proc.stdout.fileno()

        def run() -> None:
            while True:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    data = b""
                self.queue.put((w, data))
                if not data:
                    return

        threading.Thread(target=run, daemon=True).start()

    def unregister(self, w) -> None:
        #  its thread has ended (it gave the end of the output)
        pass

    def poll(self, timeout: float) -> list:
        """The chunks read, waiting up to ``timeout`` seconds for one."""
        try:
            out = [self.queue.get(timeout=timeout)]
        except queue.Empty:
            return []
        while True:
            try:
                out.append(self.queue.get_nowait())
            except queue.Empty:
                return out


def kill(proc: subprocess.Popen) -> None:
    """A worker killed with its processes (make, the compilers...)."""
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=False)
    except OSError:
        pass
    with contextlib.suppress(OSError):
        proc.kill()
