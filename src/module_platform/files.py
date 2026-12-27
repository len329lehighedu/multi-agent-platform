"""Small file operations that must hold on Windows too: a lock between processes, and replacing a file others read."""

from __future__ import annotations

import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def locked(path: Path, timeout: float = 20.0):
    """Hold `path` as a lock between processes. The operating system owns the lock and drops it when the process ends, however
    it ends, so nothing stale is left; the file itself stays, empty. Without a lock after `timeout`, or on a disk that has no
    locks (some network folders), the work goes on: a late spending record is better than a stopped build."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as handle:
        held = _acquire(handle, timeout)
        try:
            yield held
        finally:
            if held:
                _release(handle)


def _try(handle) -> None:
    """Take the lock or raise OSError at once."""
    if sys.platform == "win32":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _acquire(handle, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        try:
            _try(handle)
            return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)


def _release(handle) -> None:
    if sys.platform == "win32":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def replace_file(path: Path, text: str) -> None:
    """Write a file whole or not at all. Windows refuses the swap while another program (a virus scanner, a second copy of
    the platform) has the file open, usually for milliseconds, so it is tried again for a second."""
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(text, encoding="utf-8")
    for attempt in range(20):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)
