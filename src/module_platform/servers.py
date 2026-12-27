"""Which platform process works on a run or a module, and whether it still lives.

A run record and a module's `build.lock` name the server that writes them. After a crash or a closed terminal that name
stays, so it must be told from a second live server on the same data. A process id cannot say so: ids are reused, and
on Windows `os.kill(pid, 0)` is no test at all (signal 0 is CTRL_C_EVENT there). So each server holds an operating-system
lock on its own file under `<data>/servers/` for as long as it runs; the system drops it however the process ends.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from uuid import uuid4

STALE_AFTER = 60  # seconds before the file of a server that is gone may be cleaned up (a new one locks its file at once)


def _lock(handle) -> bool:
    """Take the exclusive lock on an open file without waiting. False when someone else holds it."""
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def pid_alive(pid) -> bool:
    """A process with this id runs (perhaps not the one meant). Only for records that name no server."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        kernel, code = ctypes.windll.kernel32, ctypes.c_ulong()
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except PermissionError:  # it runs, as another user
        return True
    except OSError:
        return False
    return True


class LiveServer:
    """This process's lock file, and the test whether another server's is still held. Without a folder (a report, a test)
    there is no lock file and records carry the process id only."""

    def __init__(self, folder: Path | None):
        self._handle = None
        self.folder = Path(folder) if folder else None
        self.id: str | None = uuid4().hex if folder else None
        if self.folder is None:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self._handle = open(self._path(self.id), "a+b")
            locked = _lock(self._handle)
        except OSError:
            locked = False
        if not locked:  # a file system without locks: records then carry the process id only
            self.close()
            self.id = None
        self._clean()

    def _path(self, server: str) -> Path:
        return self.folder / f"{server}.lock"

    def stamp(self) -> dict:
        return {"pid": os.getpid(), "server": self.id}

    def ours(self, stamp: dict | None) -> bool:
        return bool(stamp) and (stamp["server"] == self.id if stamp.get("server") else stamp.get("pid") == os.getpid())

    def alive(self, stamp: dict | None) -> bool:
        """The server that wrote `stamp` still runs."""
        if not stamp:
            return False
        if self.ours(stamp):
            return True
        server = stamp.get("server")
        if not server:
            return pid_alive(stamp.get("pid"))
        if self.folder is None or not str(server).isalnum():
            return False
        try:
            with open(self._path(server), "r+b") as handle:
                return not _lock(handle)
        except OSError:
            return False

    def _clean(self) -> None:
        """Forget servers that are gone."""
        for path in self.folder.glob("*.lock") if self.folder.is_dir() else ():
            try:
                if path.stem != self.id and time.time() - path.stat().st_mtime > STALE_AFTER and not self.alive({"server": path.stem}):
                    path.unlink(missing_ok=True)
            except OSError:
                continue

    def close(self) -> None:
        if self._handle:
            self._handle.close()
            self._handle = None

    __del__ = close
