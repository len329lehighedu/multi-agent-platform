"""Live preview of a project's module.

Generated code never runs inside the platform process. A module with a Flask page (the SINDy
layout) runs as two subprocesses bound to 127.0.0.1 on free ports, as `python3 flask_app.py` does:
`bokeh serve <Entry>.py`, then `flask_app.py` with BOKEH_URL and PORT pointing at it. The preview
shows the Flask page, so the developer sees what learners will see. A Bokeh-only module (an
earlier `main.py` directory app, or an entry script without a page) runs as `bokeh serve` alone.
The platform only supervises the processes (start, health check, log tail, stop); logs go to the
platform's records, never into the module folder.
"""

from __future__ import annotations

import atexit
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from threading import Lock, current_thread, main_thread

from . import gitinfo
from .environment import module_env
from .layout import LEGACY_ENTRY, OPEN_SECONDS, entry_stem, find_entry, python_for, servable
from .workspaces import module_files

LOG_TAIL = 3000

# `python flask_app.py`, without the lookup of this computer's own name that Python's web server does before it listens. Where
# the name service is slow (GitHub's Macs) the page did not answer for more than 30 seconds. Only the local address is served.
PAGE = """import runpy, socket, sys
socket.getfqdn = lambda name="": name or "localhost"
sys.argv = ["flask_app.py"]
runpy.run_path("flask_app.py", run_name="__main__")"""


class PreviewManager:
    def __init__(self, python: str | None = None, startup_timeout: float = OPEN_SECONDS, max_running: int = 3):
        self.python = python or sys.executable
        self.startup_timeout = startup_timeout
        self.max_running = max_running
        self._lock = Lock()
        self._items: dict[str, dict] = {}
        self._starting: dict[str, Lock] = {}
        self._held: Counter = Counter()  # projects whose module is being looked at right now
        atexit.register(self.stop_all)
        if current_thread() is main_thread():
            for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):  # SIGHUP, and SIGBREAK on Windows: the terminal window was closed
                if hasattr(signal, name):
                    self._chain(getattr(signal, name))

    def _chain(self, number: int) -> None:
        """atexit does not run on these signals, which would orphan the module processes: stop them first."""
        previous = signal.getsignal(number)

        def handler(signum, frame):
            self.stop_all()
            if callable(previous):
                previous(signum, frame)
            else:
                signal.signal(number, signal.SIG_DFL)
                os.kill(os.getpid(), number)

        if previous != signal.SIG_IGN:  # started with nohup: closing the terminal must not stop it
            signal.signal(number, handler)

    # -- public --------------------------------------------------------------

    @staticmethod
    def _no_entry() -> dict:
        return {"state": "no_entry", "message": "The module has no Bokeh entry file yet (a script that calls curdoc()).",
                "url": None, "log": "", "mode": None}

    def status(self, project_id: str, module_dir: Path, log_dir: Path | None = None) -> dict:
        with self._lock:
            item = self._items.get(project_id)
            if item and all(p.poll() is None for p in item["processes"]):
                return self._view(item, "running")
            if item:  # a process exited on its own
                return self._view(item, "failed", "the module process stopped")
        if not find_entry(Path(module_dir)):
            return self._no_entry()
        return {"state": "stopped", "url": None, "message": "", "log": "", "mode": None}

    def start(self, project_id: str, module_dir: Path, log_dir: Path | None = None) -> dict:
        """Start (or restart, so changed code is picked up) the preview and wait until it answers.

        Starts of one project are serialized: two overlapping requests must not kill each other's process."""
        with self._lock:
            gate = self._starting.setdefault(project_id, Lock())
        with gate:
            return self._start(project_id, Path(module_dir).resolve(), Path(log_dir) if log_dir else None)

    def refresh(self, project_id: str, module_dir: Path, log_dir: Path | None = None) -> None:
        """Start a running preview again when the module moved to another commit with other files (a pull): the processes
        keep serving the code they loaded. A plain edit is left alone; the console restarts the preview after a save."""
        with self._lock:
            gate, running = self._starting.setdefault(project_id, Lock()), project_id in self._items
        if not running or not Path(module_dir).is_dir():
            return
        with gate:
            with self._lock:
                item = self._items.get(project_id)
            if item is None or item["commit"] is None:
                return
            commit = gitinfo.head(Path(module_dir))
            if commit == item["commit"]:
                return
            if _state(Path(module_dir)) == item["files"]:  # committed as it was: the preview already shows it
                item["commit"] = commit
                return
            self._start(project_id, Path(module_dir).resolve(), Path(log_dir) if log_dir else None)

    def _start(self, project_id: str, module_dir: Path, log_dir: Path | None) -> dict:
        entry = find_entry(module_dir)
        if not entry:
            return self._no_entry()
        self.stop(project_id)
        app_name = module_dir.name if entry == LEGACY_ENTRY else Path(entry).stem
        if not servable(app_name):
            what = "module folder" if entry == LEGACY_ENTRY else f"entry file {entry}"
            better = entry_stem(app_name) + ("" if entry == LEGACY_ENTRY else ".py")
            return {"state": "failed", "message": f"Bokeh cannot serve the {what}: its name may only have plain letters, digits, - and _. "
                                                  f"Rename it, for example to {better}.", "url": None, "log": "", "mode": None}
        log_dir = log_dir or module_dir.parent
        log_dir.mkdir(parents=True, exist_ok=True)
        page = entry != LEGACY_ENTRY and (module_dir / "flask_app.py").is_file()
        python = self.python if self.python != sys.executable else python_for(module_dir)
        env = module_env()
        with self._lock:
            while len(self._items) >= self.max_running and (free := [key for key in self._items if not self._held[key]]):
                oldest = min(free, key=lambda key: self._items[key]["started"])
                self._terminate(self._items.pop(oldest))
            bokeh_port, page_port = self._free_port(), (self._free_port() if page else None)
            target = str(module_dir) if entry == LEGACY_ENTRY else entry
            viewer = page_port or bokeh_port
            command = [python, "-m", "bokeh", "serve", target, "--address", "127.0.0.1", "--port", str(bokeh_port)]
            for origin in sorted({f"127.0.0.1:{viewer}", f"localhost:{viewer}", f"127.0.0.1:{bokeh_port}", f"localhost:{bokeh_port}"}):
                command += ["--allow-websocket-origin", origin]
            item = {"processes": [], "logs": [], "log_files": [], "started": time.time(), "commit": gitinfo.head(module_dir), "files": _state(module_dir), "mode": "page" if page else "bokeh",
                    "url": f"http://127.0.0.1:{page_port}/" if page else f"http://127.0.0.1:{bokeh_port}/{app_name}"}
            try:
                self._spawn(item, command, module_dir, env, log_dir / "preview-bokeh.log")
                if page:
                    page_env = {**env, "BOKEH_URL": f"http://127.0.0.1:{bokeh_port}/{app_name}", "PORT": str(page_port),
                                "HOST": "127.0.0.1", "FLASK_DEBUG": "false"}
                    self._spawn(item, [python, "-c", PAGE], module_dir, page_env, log_dir / "preview-page.log")
            except OSError as error:
                self._terminate(item)
                return {"state": "failed", "message": f"could not start the module: {error}", "url": None, "log": "", "mode": None}
            self._items[project_id] = item
        checks = [f"http://127.0.0.1:{bokeh_port}/{app_name}"] + ([item["url"]] if page else [])
        deadline = time.time() + self.startup_timeout
        while time.time() < deadline:
            if any(p.poll() is not None for p in item["processes"]):
                break
            # Bokeh runs the whole app for every request: one request gets all the time that is left, because each new one
            # would start the computation again (an app that needed 2.5 s to draw could never be opened).
            answers = []
            for url in checks:
                answers.append(self._answer(url, max(2.0, deadline - time.time())))
                if answers[-1] != 200:
                    break
            else:
                return self.status(project_id, module_dir)
            time.sleep(0.25)
        with self._lock:
            if self._items.get(project_id) is item:
                self._items.pop(project_id)
        reason = ("the module exited while starting" if any(p.poll() is not None for p in item["processes"]) else
                  f"the module's page answers with an error (HTTP {answers[-1]}); the log below says why" if answers and answers[-1] else
                  f"the module did not answer in time: it had not opened after {self.startup_timeout:.0f} seconds. Most likely it computes too much "
                  "while it opens. Ask for this change: compute the default result once, or only when a button is pressed")
        self._terminate(item)
        return {"state": "failed", "message": reason, "url": None, "log": self._tail(item["logs"]), "mode": item["mode"]}

    @contextmanager
    def hold(self, project_id: str):
        """Keep this module open while the browser check uses it. A fourth module opened meanwhile once closed the one under the
        check, and the Builder was sent to repair the lost connection (live, 2026-12-28)."""
        with self._lock:
            self._held[project_id] += 1
        try:
            yield
        finally:
            with self._lock:
                self._held[project_id] -= 1

    def stop(self, project_id: str) -> None:
        with self._lock:
            item = self._items.pop(project_id, None)
        if item:
            self._terminate(item)

    def stop_all(self) -> None:
        with self._lock:
            items, self._items = list(self._items.values()), {}
        for item in items:
            self._terminate(item)

    # -- internals -----------------------------------------------------------

    @staticmethod
    def _spawn(item: dict, command: list[str], cwd: Path, env: dict, log_path: Path) -> None:
        log = open(log_path, "wb")
        item["logs"].append(log_path)
        item["log_files"].append(log)
        item["processes"].append(subprocess.Popen(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True))

    def _view(self, item: dict, state: str, message: str = "") -> dict:
        return {"state": state, "url": item["url"] if state == "running" else None, "message": message, "mode": item["mode"],
                "log": self._tail(item["logs"]) if state != "running" else ""}

    @staticmethod
    def _tail(paths: list[Path]) -> str:
        parts = []
        for path in paths:
            try:
                text = Path(path).read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if text:
                parts.append(f"[{Path(path).stem}]\n{text[-LOG_TAIL:]}")
        return "\n\n".join(parts)[-LOG_TAIL * 2:]

    @staticmethod
    def _free_port() -> int:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    @staticmethod
    def _answer(url: str, timeout: float) -> int:
        """The HTTP status of the page, 0 while nothing answers (a server that does not listen yet refuses at once)."""
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                return response.status
        except urllib.error.HTTPError as error:
            return error.code
        except OSError:
            return 0

    @staticmethod
    def _terminate(item: dict) -> None:
        for process in item["processes"]:
            if process.poll() is None:
                process.terminate()
        for process in item["processes"]:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        for log in item["log_files"]:
            try:
                log.close()
            except OSError:
                pass


def _state(module_dir: Path) -> set[tuple]:
    """Cheap fingerprint of the module's files, to see that a preview shows older code."""
    return {(item["path"], item["bytes"], (module_dir / item["path"]).stat().st_mtime_ns) for item in module_files(module_dir)}
