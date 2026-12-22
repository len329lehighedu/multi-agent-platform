"""Module previews must not outlive the platform (2026-12-22: previews from a week before were still running)."""

import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
PLATFORM = """
import subprocess, sys, time
from module_platform.preview import PreviewManager
manager = PreviewManager()
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
manager._items["p"] = {"processes": [child], "logs": [], "log_files": []}
print(child.pid, flush=True)
time.sleep(60)
"""


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


@unittest.skipUnless(hasattr(signal, "SIGHUP"), "POSIX signals")
class PreviewSignalTests(unittest.TestCase):
    def test_previews_stop_with_the_platform(self):
        for number in (signal.SIGTERM, signal.SIGHUP):
            platform = subprocess.Popen([sys.executable, "-c", PLATFORM], env={**os.environ, "PYTHONPATH": str(SRC)}, stdout=subprocess.PIPE, text=True)
            child = int(platform.stdout.readline())
            self.assertTrue(alive(child))
            platform.send_signal(number)
            platform.wait(timeout=15)
            platform.stdout.close()
            deadline = time.monotonic() + 5
            while alive(child) and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertFalse(alive(child), number)


if __name__ == "__main__":
    unittest.main()
